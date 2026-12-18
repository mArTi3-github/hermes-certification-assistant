#!/usr/bin/env python3
"""
lizard_scan.py — автоматизированный запуск Lizard.

Формирует только два отчёта:
  - report_<YYYYMMDD>.csv  — CSV с заголовками, первая колонка "file"
  - report_<YYYYMMDD>.html — сводка + таблица предупреждений по CCN и NLOC

Каталог отчётов задаётся аргументом --out (по умолчанию ~/lizard-reports).
Если файлы за текущую дату уже существуют, добавляется числовой суффикс.

Использование:
    python3 lizard_scan.py <путь_к_исходникам> [--ccn 15] [--nloc 50]
                           [--out <каталог_отчётов>]
"""

from __future__ import annotations

import argparse
import csv
import html
import subprocess
import sys
import venv
from datetime import datetime
from pathlib import Path

# ---------- Параметры по умолчанию ----------
DEFAULT_CCN = 15
DEFAULT_NLOC = 50
DEFAULT_OUT = Path.home() / "lizard-reports"

VENV_DIR = Path.home() / "lizard-env"
VENV_PYTHON = VENV_DIR / "bin" / "python"
VENV_LIZARD = VENV_DIR / "bin" / "lizard"

# ---------- Порядок колонок CSV ----------
CSV_COLUMNS = [
    "file", "function", "start", "end",
    "NLOC", "CCN", "token", "PARAM", "length",
]

RAW_INDEX = {
    "NLOC": 0, "CCN": 1, "token": 2, "PARAM": 3, "length": 4,
    "location": 5, "file": 6, "function": 7, "long_name": 8,
    "start": 9, "end": 10,
}


# ---------- Цветной вывод ----------
class C:
    GREEN = "\033[0;32m"
    YELLOW = "\033[1;33m"
    RED = "\033[0;31m"
    BLUE = "\033[0;34m"
    NC = "\033[0m"


def log(m): print(f"{C.BLUE}[*]{C.NC} {m}")
def ok(m):  print(f"{C.GREEN}[+]{C.NC} {m}")
def warn(m): print(f"{C.YELLOW}[!]{C.NC} {m}")
def err(m): print(f"{C.RED}[x]{C.NC} {m}", file=sys.stderr)


# ---------- Утилиты ----------
def run(cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, **kw)


def run_capture(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def safe_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def unique_path(base: Path, suffix: str) -> Path:
    """Если файл уже существует — добавляет _2, _3, ... перед суффиксом."""
    candidate = base.with_suffix(suffix)
    if not candidate.exists():
        return candidate
    i = 2
    while True:
        candidate = base.with_name(f"{base.name}_{i}{suffix}")
        if not candidate.exists():
            return candidate
        i += 1


# ---------- Чтение сырого CSV от Lizard ----------
def read_lizard_csv(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []

    raw_rows: list[list[str]] = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n\r")
            if not line:
                continue
            raw_rows.append(next(csv.reader([line])))

    if raw_rows and raw_rows[0] and raw_rows[0][0].strip().upper() == "NLOC":
        raw_rows = raw_rows[1:]

    result: list[dict] = []
    for row in raw_rows:
        if len(row) < 11:
            continue
        result.append({
            "file":     row[RAW_INDEX["file"]],
            "function": row[RAW_INDEX["function"]],
            "start":    safe_int(row[RAW_INDEX["start"]]),
            "end":      safe_int(row[RAW_INDEX["end"]]),
            "NLOC":     safe_int(row[RAW_INDEX["NLOC"]]),
            "CCN":      safe_int(row[RAW_INDEX["CCN"]]),
            "token":    safe_int(row[RAW_INDEX["token"]]),
            "PARAM":    safe_int(row[RAW_INDEX["PARAM"]]),
            "length":   safe_int(row[RAW_INDEX["length"]]),
        })
    return result


# ---------- Запись чистого CSV ----------
def write_clean_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in CSV_COLUMNS})


# ---------- Генерация HTML ----------
HTML_STYLE = """\
body{font:13px/1.4 system-ui,Arial,sans-serif;margin:16px;color:#222}
h1{font-size:17px;margin:0 0 10px}
h2{font-size:14px;margin:18px 0 8px;border-bottom:1px solid #ccc;padding-bottom:3px}
table{border-collapse:collapse;width:100%;font-size:12px}
th,td{border:1px solid #ccc;padding:2px 6px;text-align:left;white-space:nowrap}
th{background:#eee;position:sticky;top:0}
td.f{white-space:normal;word-break:break-all;max-width:340px}
td.n{text-align:right}
.warn{background:#fdd}
.hit{font-weight:bold;color:#a00}
.sum{padding:8px 10px;background:#f7f7f7;border:1px solid #ddd;margin:0 0 12px}
.sum b{display:inline-block;min-width:260px;font-weight:600}
.def{color:#555;font-size:11px;margin:-2px 0 8px 0}
.note{color:#666;font-size:11px;margin:6px 0 0}
"""


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def build_html(src: Path, version: str, ccn_th: int, nloc_th: int,
               rows: list[dict]) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    total = len(rows)
    files = len({r["file"] for r in rows}) if rows else 0

    warns = [r for r in rows if r["CCN"] > ccn_th or r["NLOC"] > nloc_th]
    warns.sort(key=lambda r: (r["CCN"], r["NLOC"]), reverse=True)
    ccn_hits = sum(1 for r in rows if r["CCN"] > ccn_th)
    nloc_hits = sum(1 for r in rows if r["NLOC"] > nloc_th)

    parts: list[str] = []
    parts.append("<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'>")
    parts.append("<title>Lizard report</title>")
    parts.append(f"<style>{HTML_STYLE}</style></head><body>")
    parts.append("<h1>Lizard — отчёт о сложности кода</h1>")

    parts.append("<div class='sum'>")
    parts.append(f"<b>Дата:</b>{esc(now_str)}<br>")
    parts.append(f"<b>Источник:</b>{esc(src)}<br>")
    parts.append(f"<b>Версия Lizard:</b>{esc(version)}<br>")
    parts.append(f"<b>Всего функций:</b>{total}<br>")
    parts.append(f"<b>Всего файлов:</b>{files}<br>")
    parts.append(
        f"<b>Предупреждений по CCN&nbsp;&gt;&nbsp;{ccn_th}:</b>{ccn_hits}"
    )
    parts.append(
        "<div class='def'>"
        "<b>CCN</b> (Cyclomatic Complexity Number) — цикломатическая "
        "сложность: число независимых путей выполнения функции. "
        "Растёт с каждым ветвлением (<code>if</code>, <code>switch</code>), "
        "циклом (<code>for</code>, <code>while</code>), логическим "
        "оператором (<code>&amp;&amp;</code>, <code>||</code>)."
        "</div>"
    )
    parts.append(
        f"<b>Предупреждений по NLOC&nbsp;&gt;&nbsp;{nloc_th}:</b>{nloc_hits}"
    )
    parts.append(
        "<div class='def'>"
        "<b>NLOC</b> (Non-comment Lines Of Code) — количество строк "
        "кода без комментариев и пустых строк."
        "</div>"
    )
    parts.append("</div>")

    parts.append(f"<h2>Предупреждения ({len(warns)})</h2>")

    if not warns:
        parts.append("<p>Функций, превышающих пороги, не найдено.</p>")
    else:
        parts.append("<table>")
        parts.append(
            "<tr>"
            "<th>Файл</th><th>Функция</th><th>Строка</th>"
            "<th>NLOC</th><th>CCN</th>"
            "<th>token</th><th>PARAM</th><th>length</th>"
            "<th>Превышено</th>"
            "</tr>"
        )
        for r in warns:
            over = []
            if r["CCN"] > ccn_th:
                over.append("CCN")
            if r["NLOC"] > nloc_th:
                over.append("NLOC")
            over_s = ", ".join(over)

            nloc_cls = "n warn" if r["NLOC"] > nloc_th else "n"
            ccn_cls = "n warn" if r["CCN"] > ccn_th else "n"

            parts.append(
                "<tr>"
                f"<td class='f'>{esc(r['file'])}</td>"
                f"<td>{esc(r['function'])}</td>"
                f"<td class='n'>{r['start']}</td>"
                f"<td class='{nloc_cls}'>{r['NLOC']}</td>"
                f"<td class='{ccn_cls}'>{r['CCN']}</td>"
                f"<td class='n'>{r['token']}</td>"
                f"<td class='n'>{r['PARAM']}</td>"
                f"<td class='n'>{r['length']}</td>"
                f"<td class='hit'>{esc(over_s)}</td>"
                "</tr>"
            )
        parts.append("</table>")

    parts.append(
        "<p class='note'>"
        "Lizard измеряет сложность кода."
        "</p>"
    )
    parts.append("</body></html>")
    return "".join(parts)


# ---------- Шаги ----------
def step_check_python():
    log("Шаг 1/6: проверка Python и pip")
    if sys.version_info < (3, 8):
        err(f"Требуется Python 3.8+. Текущая: {sys.version.split()[0]}")
        sys.exit(1)
    ok(f"Python: {sys.version.split()[0]}")

    code, out = run_capture([sys.executable, "-m", "pip", "--version"])
    if code != 0:
        err("pip не найден. Установите: sudo apt install python3-pip")
        sys.exit(1)
    ok(f"pip: {out}")


def step_create_venv():
    log("Шаг 2/6: подготовка виртуального окружения")
    if VENV_PYTHON.exists():
        ok(f"Окружение уже существует: {VENV_DIR}")
        return
    try:
        venv.create(VENV_DIR, with_pip=True)
    except Exception as e:
        warn(f"Не удалось создать venv: {e}")
        warn("Пробуем установить python3-venv через apt...")
        try:
            run(["sudo", "apt", "update"])
            run(["sudo", "apt", "install", "-y", "python3-venv"])
            venv.create(VENV_DIR, with_pip=True)
        except subprocess.CalledProcessError as e2:
            err(f"Не удалось установить python3-venv: {e2}")
            sys.exit(1)
    ok(f"Создано окружение: {VENV_DIR}")


def step_install_lizard():
    log("Шаг 3/6: установка Lizard")
    subprocess.run(
        [str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "pip"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    run(
        [str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "lizard"],
        stdout=subprocess.DEVNULL,
    )


def step_verify_install() -> str:
    log("Шаг 4/6: проверка установки")
    if not VENV_LIZARD.exists():
        err(f"Lizard не найден: {VENV_LIZARD}")
        sys.exit(1)
    code, out = run_capture([str(VENV_LIZARD), "--version"])
    version = out if code == 0 else "неизвестно"
    ok(f"Lizard: {version}")
    return version


def step_prepare_reports(out_dir: Path):
    log("Шаг 5/6: подготовка каталога отчётов")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        err(f"Не удалось создать каталог {out_dir}: {e}")
        sys.exit(1)

    # Проверка на запись
    probe = out_dir / ".write_test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        err(f"Нет прав на запись в {out_dir}")
        sys.exit(1)

    ok(f"Каталог отчётов: {out_dir}")

    date_str = datetime.now().strftime("%Y%m%d")
    base = out_dir / f"report_{date_str}"

    return {
        "csv_raw": out_dir / f"_raw_{date_str}.csv",
        "csv":     unique_path(base, ".csv"),
        "html":    unique_path(base, ".html"),
    }


def step_scan_and_report(src: Path, ccn: int, nloc: int,
                         version: str, reports: dict):
    log(f"Шаг 6/6: сканирование {src}")
    print(f"    Порог CCN:  {ccn}")
    print(f"    Порог NLOC: {nloc}")

    lizard = str(VENV_LIZARD)

    run([lizard, "--csv", "-o", str(reports["csv_raw"]), str(src)],
        stdout=subprocess.DEVNULL)

    rows = read_lizard_csv(reports["csv_raw"])
    ok(f"    Прочитано функций: {len(rows)}")

    write_clean_csv(reports["csv"], rows)
    ok(f"    CSV сохранён: {reports['csv']}")

    html_text = build_html(src, version, ccn, nloc, rows)
    reports["html"].write_text(html_text, encoding="utf-8")
    ok(f"    HTML сохранён: {reports['html']} "
       f"({len(html_text.encode('utf-8')) // 1024} КБ)")

    reports["csv_raw"].unlink(missing_ok=True)

    warns = [r for r in rows if r["CCN"] > ccn or r["NLOC"] > nloc]
    print()
    print("=" * 60)
    print(" Итог")
    print("=" * 60)
    print(f" Всего функций:                    {len(rows)}")
    print(f" Предупреждений по CCN > {ccn}:      "
          f"{sum(1 for r in rows if r['CCN'] > ccn)}")
    print(f" Предупреждений по NLOC > {nloc}:    "
          f"{sum(1 for r in rows if r['NLOC'] > nloc)}")
    print(f" Уникальных функций-нарушителей:   {len(warns)}")
    print("=" * 60)


# ---------- main ----------
def main():
    parser = argparse.ArgumentParser(
        description="Lizard: CSV + HTML с заголовками и сводкой."
    )
    parser.add_argument("src", help="Путь к исходникам")
    parser.add_argument("--ccn", type=int, default=DEFAULT_CCN,
                        help=f"Порог CCN (по умолчанию {DEFAULT_CCN})")
    parser.add_argument("--nloc", type=int, default=DEFAULT_NLOC,
                        help=f"Порог NLOC (по умолчанию {DEFAULT_NLOC})")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help=f"Каталог для отчётов (по умолчанию {DEFAULT_OUT})")
    args = parser.parse_args()

    src = Path(args.src).expanduser().resolve()
    if not src.is_dir():
        err(f"Каталог не существует: {src}")
        sys.exit(1)

    out_dir = args.out.expanduser().resolve()

    print()
    print("=" * 60)
    print(" Lizard — анализ сложности кода")
    print("=" * 60)
    print()

    step_check_python()
    step_create_venv()
    step_install_lizard()
    version = step_verify_install()
    reports = step_prepare_reports(out_dir)
    step_scan_and_report(src, args.ccn, args.nloc, version, reports)

    print()
    ok("Готово.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        err("Прервано пользователем.")
        sys.exit(130)
    except subprocess.CalledProcessError as e:
        err(f"Ошибка выполнения команды: {e}")
        sys.exit(1)
