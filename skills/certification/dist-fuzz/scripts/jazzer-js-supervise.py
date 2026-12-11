#!/usr/bin/env python3
"""Supervisor for a Jazzer.js wave: N slots, segments, restart on failure, plateau stop.

Зачем: у Jazzer.js нет `-keep_going` (это опция Jazzer для JVM), libFuzzer завершает процесс
на первом срабатывании и на OOM. Супервизор перезапускает цель после ненулевого кода
возврата (корпус остаётся на диске, прогон продолжается), снимает цель по плато и отдаёт
освободившийся слот следующей цели из очереди.

Контракт с обвязкой кампании (скрипт `run.sh`):
    run.sh <target> fuzz          — сегмент фаззинга, длительность в MAX_TOTAL_TIME (сек),
                                    журнал дописывается в targets/<t>/logs/seg-*.log,
                                    артефакты — в targets/<t>/crashes/
    run.sh <target> seeds         — срез покрытия по стартовому корпусу
    run.sh <target> coverfinal    — срез покрытия по финальному корпусу
Строка прогресса libFuzzer в журнале должна содержать `cov: <N>`.

Запуск:
    BASE=~/work/certification/<C>.FUZZ TARGETS="t1 t2 t3" SLOTS=2 python3 jazzer-js-supervise.py
"""
import json
import os
import pathlib
import queue
import re
import subprocess
import threading
import time

BASE = pathlib.Path(os.environ.get("BASE", ".")).resolve()
RUN = os.environ.get("RUN", str(BASE / "build" / "run.sh"))
TARGETS = os.environ.get("TARGETS", "").split()
SLOTS = int(os.environ.get("SLOTS", "1"))
SEGMENT = int(os.environ.get("SEGMENT", "1200"))
PER_TARGET_MAX = int(os.environ.get("PER_TARGET_MAX", "14400"))
PLATEAU = int(os.environ.get("PLATEAU", "7200"))
BUDGET = int(os.environ.get("BUDGET", "43200"))

COV_RE = re.compile(r"cov:\s*(\d+)")
LOCK = threading.Lock()
SPENT = {"seconds": 0.0}
STATE = {}


def log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {message}"
    with LOCK:
        print(line, flush=True)
        with open(BASE / "campaign-status.log", "a", encoding="utf-8") as handle:
            handle.write(f"{line}\n")


def budget_left() -> float:
    with LOCK:
        return BUDGET - SPENT["seconds"]


def spend(seconds: float) -> None:
    with LOCK:
        SPENT["seconds"] += seconds


def max_cov(target: str) -> int:
    """Глобальный максимум cov по всем сегментам цели: перезапуск обнуляет счётчики,
    значение последней строки даёт ложное «плато» и ложный «рост»."""
    best = 0
    logs = BASE / "targets" / target / "logs"
    for path in sorted(logs.glob("seg-*.log")) if logs.exists() else []:
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        for match in COV_RE.finditer(text):
            best = max(best, int(match.group(1)))
    return best


def env() -> dict:
    return dict(os.environ, BASE=str(BASE))


def session(target: str, event: str) -> None:
    """Отметка активной сессии цели (`targets/<T>/sessions.tsv`).

    По ней плато считается по активному времени: пауза между волнами не должна
    «доказывать» плато, иначе возобновлённая цель встаёт через минуту после старта.
    """
    path = BASE / "targets" / target / "sessions.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with LOCK:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{event}\t{int(time.time())}\n")


def run_mode(target: str, mode: str, seconds: int | None = None) -> int:
    logs = BASE / "targets" / target / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    name = f"seg-{int(time.time())}.log" if mode == "fuzz" else f"{mode}.log"
    extra = dict(env())
    if seconds is not None:
        extra["MAX_TOTAL_TIME"] = str(seconds)
    started = time.time()
    if mode == "fuzz":
        session(target, "start")
    try:
        with open(logs / name, "w", encoding="utf-8") as handle:
            code = subprocess.run([RUN, target, mode], env=extra, stdout=handle, stderr=subprocess.STDOUT).returncode
    finally:
        if mode == "fuzz":
            session(target, "stop")
    if mode == "fuzz":
        spend(time.time() - started)
    return code


def worker(name: str, tasks: "queue.Queue[str]") -> None:
    while True:
        try:
            target = tasks.get_nowait()
        except queue.Empty:
            return
        state = {"target": target, "cov": 0, "spent": 0, "last_growth": time.time(), "segments": 0}
        STATE[target] = state
        log(f"slot {name}: start {target} (cov={max_cov(target)})")
        while True:
            if budget_left() <= SEGMENT * 0.5:
                log(f"slot {name}: budget exhausted, {target} paused")
                break
            if state["spent"] >= PER_TARGET_MAX:
                log(f"slot {name}: {target} stopped by per-target cap {PER_TARGET_MAX}s")
                break
            if state["segments"] and time.time() - state["last_growth"] >= PLATEAU:
                log(f"slot {name}: {target} stopped by plateau {PLATEAU}s (cov={state['cov']})")
                break
            seconds = int(min(SEGMENT, PER_TARGET_MAX - state["spent"], budget_left()))
            code = run_mode(target, "fuzz", seconds)
            cov = max_cov(target)
            state["spent"] += seconds
            state["segments"] += 1
            if cov > state["cov"]:
                state["cov"] = cov
                state["last_growth"] = time.time()
            crashes = (BASE / "targets" / target / "crashes")
            findings = len(list(crashes.glob("*.input"))) if crashes.exists() else 0
            log(f"slot {name}: {target} seg#{state['segments']} rc={code} cov={cov} findings={findings}")
        log(f"slot {name}: finish {target} cov={state['cov']} spent={state['spent']}s")
        run_mode(target, "seeds")
        run_mode(target, "coverfinal")
        tasks.task_done()


def main() -> None:
    if not TARGETS:
        raise SystemExit("TARGETS is empty: pass the ordered target list (pre-auth first)")
    tasks: "queue.Queue[str]" = queue.Queue()
    for target in TARGETS:
        tasks.put(target)
    log(f"wave start: slots={SLOTS} segment={SEGMENT}s plateau={PLATEAU}s budget={BUDGET}s targets={TARGETS}")
    threads = [threading.Thread(target=worker, args=(str(i + 1), tasks), daemon=True) for i in range(SLOTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    (BASE / "campaign-summary.json").write_text(
        json.dumps({"spent_seconds": round(SPENT["seconds"]), "targets": STATE}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    log(f"wave finished: spent={round(SPENT['seconds'])}s")


if __name__ == "__main__":
    main()
