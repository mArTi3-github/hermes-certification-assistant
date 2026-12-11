#!/usr/bin/env python3
"""Снимок статуса JS/TS-кампании по файлам супервизора и фаззера.

Читает только append-only журналы и сводки, поэтому безопасен во время прогона.
Пишет <BASE>/status.md и <BASE>/status.json, печатает таблицу.

Ожидаемая раскладка (её создаёт супервизор):
  targets/<T>/logs/seg-*.log        журналы сегментов с строками '#N  pulse  cov: X ft: Y'
  targets/<T>/logs/seeds.log        срез seeds в -m regression ('INITED cov: N ft: M')
  targets/<T>/findings-summary.json счётчики hits по хэшам
  campaign-status*.log              строки 'slot N: <target> seg#k rc=.. cov=.. spent=Ns'
  campaign-summary.json             пишется один раз, в конце волны

BASE=… PLATEAU=7200 python3 jazzer-js-status.py
"""
import json
import os
import pathlib
import re
import time

BASE = pathlib.Path(os.environ.get("BASE", pathlib.Path.home() / "work/certification/O2-WEB.API.FUZZ"))
PLATEAU = int(os.environ.get("PLATEAU", "7200"))

COV = re.compile(r"cov:\s*(\d+)")
FT = re.compile(r"ft:\s*(\d+)")
EXEC = re.compile(r"exec/s:\s*(\d+)")
UNITS = re.compile(r"stat::number_of_executed_units:\s*(\d+)")
EVENT = re.compile(r"^\[(?P<ts>[^\]]+)\] slot \d+: (?P<target>\S+) seg#\d+ rc=(?P<rc>-?\d+) cov=(?P<cov>\d+) findings=\d+ spent=(?P<spent>\d+)s")


def parse_time(text: str) -> float:
    return time.mktime(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone


def read_segments(target_dir: pathlib.Path) -> dict:
    out = {"cov": 0, "ft": 0, "exec_s": 0, "units": 0}
    logs = target_dir / "logs"
    for path in sorted(logs.glob("seg-*.log")) if logs.exists() else []:
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        covs, fts = [int(m) for m in COV.findall(text)], [int(m) for m in FT.findall(text)]
        execs, units = [int(m) for m in EXEC.findall(text)], [int(m) for m in UNITS.findall(text)]
        out["cov"] = max(out["cov"], max(covs, default=0))  # глобальный максимум, не последняя строка
        out["ft"] = max(out["ft"], max(fts, default=0))
        out["exec_s"] = execs[-1] if execs else out["exec_s"]
        out["units"] += max(units, default=0)
    return out


def read_seeds(target_dir: pathlib.Path) -> dict:
    path = target_dir / "logs" / "seeds.log"
    if not path.exists():
        return {"cov": 0, "ft": 0}
    text = path.read_text(errors="ignore")
    return {"cov": max([int(m) for m in COV.findall(text)] or [0]), "ft": max([int(m) for m in FT.findall(text)] or [0])}


def active_seconds(target_dir: pathlib.Path, since: float, now: float) -> tuple[float, bool]:
    """Активное время цели после последнего прироста cov, по `sessions.tsv`.

    Плато по стенным часам завышается паузой между волнами: цель, простоявшая сутки,
    «доказывает» плато через минуту после старта. Считается пересечение сессий с
    интервалом [since, now]; открытая сессия (`start` без `stop`) закрывается текущим
    моментом. Файла нет — возвращаются стенные часы и признак «базы нет», чтобы это
    было видно в статусе, а не выдавалось за активное время.
    """
    path = target_dir / "sessions.tsv"
    if not path.exists():
        return now - since, False
    total, opened = 0.0, None
    for line in path.read_text(errors="ignore").splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        event, stamp = parts[0], float(parts[1])
        if event == "start":
            if opened is None:
                opened = stamp
        elif event == "stop" and opened is not None:
            total += max(0.0, min(stamp, now) - max(opened, since))
            opened = None
    if opened is not None:
        total += max(0.0, now - max(opened, since))
    return total, True


def main() -> None:
    events = []
    for status_log in sorted(BASE.glob("campaign-status*.log")):  # журналы ротируются при рестарте
        for line in status_log.read_text(errors="ignore").splitlines():
            match = EVENT.match(line)
            if match:
                event = match.groupdict()
                event["t"] = parse_time(event["ts"])
                events.append(event)

    summary = BASE / "campaign-summary.json"
    logs_mtime = max((p.stat().st_mtime for p in BASE.glob("campaign-status*.log")), default=0)
    finished = summary.exists() and summary.stat().st_mtime >= logs_mtime  # сводка от пробного прогона не считается

    now = time.time()
    rows = []
    for target_dir in sorted(p for p in (BASE / "targets").glob("*") if p.is_dir()):
        target = target_dir.name
        segments, seeds = read_segments(target_dir), read_seeds(target_dir)
        own = [e for e in events if e["target"] == target]
        last_growth, cov_seen = None, seeds["cov"]
        for event in own:
            cov = int(event["cov"])
            if cov > cov_seen:
                cov_seen, last_growth = cov, event["t"]
        try:
            findings = json.loads((target_dir / "findings-summary.json").read_text())
        except (OSError, ValueError):
            findings = []
        # плато — по активному времени (`sessions.tsv`), а не по стенным часам
        active, has_sessions = active_seconds(target_dir, last_growth, now) if last_growth else (0.0, False)
        rows.append(
            {
                "target": target,
                "cov": segments["cov"],
                "seeds_cov": seeds["cov"],
                "ratio": f"{segments['cov'] / seeds['cov']:.2f}×" if seeds["cov"] else "—",
                "ft": segments["ft"],
                "units": segments["units"],
                "exec_s": segments["exec_s"],
                "corpus": len(list((target_dir / "corpus").glob("*"))) if (target_dir / "corpus").exists() else 0,
                "findings": len(findings),
                "top_hits": max((f.get("hits", 0) for f in findings), default=0),
                "plateau_h": f"{round(active / 3600, 1)}{'' if has_sessions else '*'}",
                "spent": max((int(e["spent"]) for e in own), default=0),
                "plateau_wall": has_sessions is False,
            }
        )

    head = "| Цель | cov | seeds | × | ft | исполнений | exec/s | корпус | находок | top hits | плато, ч (активное) | бюджет, с |"
    sep = "|---" * 12 + "|"
    lines = [head, sep]
    for row in rows:
        lines.append(
            "| {target} | {cov} | {seeds_cov} | {ratio} | {ft} | {units} | {exec_s} | {corpus} | {findings} | {top_hits} | {plateau_h} | {spent} |".format(**row)
        )
    wall = [row["target"] for row in rows if row["plateau_wall"]]
    notes = ([f"`*` — у цели нет `sessions.tsv`, плато посчитано по стенным часам: "
              f"{', '.join(wall)} (пауза между волнами входит в отсчёт)"] if wall else [])
    text = "\n".join(
        [f"# Статус кампании — {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(now))}", "",
         f"Волна завершена: {'да' if finished else 'нет'}", *notes, ""] + lines
    ) + "\n"
    (BASE / "status.md").write_text(text, encoding="utf-8")
    (BASE / "status.json").write_text(json.dumps({"generated": now, "finished": finished, "targets": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
