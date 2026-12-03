#!/usr/bin/env python3
"""Съём контрольных сумм дистрибутива: SHA-256 + Стрибог-256 (ГОСТ 34.11-2012).

Один проход на файл (rhash --sha256 --gost12-256), формат и раскладка — как в crc_calc.sh:
    <OUT>/gostsum/<PRODUCT>_<VERSION>_gostsum.crc
    <OUT>/sha256sum/<PRODUCT>_<VERSION>_sha256sum.crc
Строка: <хеш><два пробела>./<имя файла>, порядок — sort по имени.

До съёма выполняется калибровка реализации: Стрибог-256 пустого файла обязан совпасть
с эталоном ГОСТ. Иначе скрипт останавливается — иначе снимет не Стрибог (типичный
случай: gostsum из репозитория Ubuntu/WSL).

Пример:
    python3 crc_distro_calc.py /mnt/hgfs/<шара>/DIST.CRC/Дистрибутив \
        --product MP_SIEM --version 27.6.40521 --out ~/work/dist-crc-check \
        --reference /mnt/hgfs/<шара>/DIST.CRC
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

GOST_EMPTY = "3f539a213e97c802cc229d474c6aa32a825a360b2a933a949fd925208d9ce1bb"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ROW = re.compile(r"^([0-9a-f]{64})  \./(.+)$")


def run(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    except FileNotFoundError:
        return subprocess.CompletedProcess(
            cmd, 127, "", f"{cmd[0]} не найден в PATH: sudo apt install rhash gostsum"
        )


def tool_env() -> str:
    lines = [f"Дата съёма: {datetime.now().isoformat(timespec='seconds')}"]
    for cmd, args in (("rhash", ["--version"]), ("sha256sum", ["--version"])):
        p = run([cmd, *args])
        if p.returncode == 0:
            lines.append(f"{cmd}: {p.stdout.splitlines()[0].strip()}")
    p = run(["dpkg-query", "-W", "-f", "${Version}", "gostsum"])
    if p.returncode == 0:
        lines.append(f"gostsum (для сравнения): {p.stdout.strip()}")
    return "\n".join(lines) + "\n"


def calibrate(log: list[str]) -> None:
    """Проверка, что реализация считает именно ГОСТ 34.11-2012 (256 бит)."""
    with tempfile.NamedTemporaryFile(delete=False) as f:
        empty = Path(f.name)
    try:
        p = run(["rhash", "--gost12-256", "--simple", str(empty)])
    finally:
        empty.unlink(missing_ok=True)
    if p.returncode != 0:
        sys.exit(f"rhash недоступен: {p.stderr.strip()}")
    digest = p.stdout.split()[0] if p.stdout.split() else ""
    log.append(f"калибровка: Стрибог-256 пустого файла = {digest}")
    if digest != GOST_EMPTY:
        log.append(f"калибровка ПРОВАЛЕНА, эталон = {GOST_EMPTY}")
        sys.exit(
            "Реализация не воспроизводит ГОСТ 34.11-2012: снимать суммы нельзя.\n"
            f"  получено: {digest}\n  эталон  : {GOST_EMPTY}"
        )
    log.append("калибровка: ОК")


def hashes_for(distro: Path, name: str) -> tuple[str, str]:
    """Один проход на файл: Стрибог-256 и SHA-256. Формат — сразу как в .crc."""
    fmt = "%{gost12-256}  ./%f\n%{sha-256}  ./%f\n"
    p = run(["rhash", "--sha256", "--gost12-256", "-p", fmt, name], cwd=str(distro))
    if p.returncode != 0:
        sys.exit(f"rhash: ошибка на {name}: {p.stderr.strip()}")
    rows = [ln for ln in p.stdout.splitlines() if ln.strip()]
    parsed = [ROW.match(ln) for ln in rows]
    if len(rows) != 2 or not all(parsed):
        sys.exit(f"rhash: неожиданный вывод на {name}: {p.stdout!r}")
    gost, sha = (m.group(1) for m in parsed)
    return gost, sha


def write_crc(path: Path, rows: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{h}  ./{name}\n" for h, name in rows), encoding="utf-8")


def compare_with_reference(out: Path, reference: Path, product: str, version: str,
                          algos: tuple[str, ...], log: list[str]) -> list[str]:
    result = []
    for algo in algos:
        ours = out / algo / f"{product}_{version}_{algo}.crc"
        ref = reference / algo / f"{product}_{version}_{algo}.crc"
        if not ref.is_file():
            result.append(f"{algo}: эталонный файл не найден ({ref}) — сверка не выполнена")
            continue
        a, b = ours.read_text(encoding="utf-8"), ref.read_text(encoding="utf-8")
        if a == b:
            result.append(f"{algo}: совпало полностью, файлы идентичны")
            continue
        sa, sb = a.splitlines(), b.splitlines()
        same = sum(1 for x in sa if x in sb)
        result.append(f"{algo}: различия — совпало строк {same} из {len(sb)}")
        for x, y in zip(sa, sb):
            if x != y:
                log.append(f"  - эталон: {y}\n  + снято : {x}")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="Съём КС дистрибутива (sha256 + ГОСТ 34.11-2012)")
    ap.add_argument("distro", type=Path, help="каталог с архивами дистрибутива")
    ap.add_argument("--product", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--out", type=Path, required=True, help="каталог для результатов")
    ap.add_argument("--reference", type=Path, default=None,
                    help="каталог с эталонными gostsum/ и sha256sum/ для сверки")
    ap.add_argument("--files", nargs="*", default=None,
                    help="ограничить перечень (по умолчанию все файлы каталога, sort)")
    args = ap.parse_args()

    if not args.distro.is_dir():
        sys.exit(f"нет каталога дистрибутива: {args.distro}")
    if args.files:
        names = sorted(args.files)
        missing = [n for n in names if not (args.distro / n).is_file()]
        if missing:
            sys.exit(f"нет файлов: {', '.join(missing)}")
    else:
        names = sorted(p.name for p in args.distro.iterdir() if p.is_file())
    if not names:
        sys.exit("в каталоге дистрибутива нет файлов")

    log: list[str] = [f"каталог: {args.distro}", f"файлов: {len(names)}", ""]
    calibrate(log)

    out = args.out
    for d in ("gostsum", "sha256sum", "evidence"):
        (out / d).mkdir(parents=True, exist_ok=True)

    rows_gost: list[tuple[str, str]] = []
    rows_sha: list[tuple[str, str]] = []
    for name in names:
        started = datetime.now()
        gost, sha = hashes_for(args.distro, name)
        took = (datetime.now() - started).total_seconds()
        size = (args.distro / name).stat().st_size
        rows_gost.append((gost, name))
        rows_sha.append((sha, name))
        log.append(f"{name}: {size} Б, {took:.1f} с")
        print(f"{name}: sha256={sha}  gost={gost}  ({took:.1f} с, {size} Б)", flush=True)

    write_crc(out / "gostsum" / f"{args.product}_{args.version}_gostsum.crc", rows_gost)
    write_crc(out / "sha256sum" / f"{args.product}_{args.version}_sha256sum.crc", rows_sha)

    verdicts = []
    if args.reference:
        verdicts = compare_with_reference(out, args.reference, args.product,
                                          args.version, ("gostsum", "sha256sum"), log)
    (out / "evidence" / "raw_rhash.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    (out / "evidence" / "tools_env.txt").write_text(tool_env(), encoding="utf-8")

    print("\nРезультаты:", (out / "gostsum"), (out / "sha256sum"))
    for v in verdicts:
        print("Сверка с эталоном:", v)


if __name__ == "__main__":
    main()
