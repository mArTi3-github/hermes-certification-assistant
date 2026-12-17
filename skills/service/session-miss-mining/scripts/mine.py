#!/usr/bin/env python3
"""mine.py — детерминированный сборщик дайджестов для месячного разбора промахов.

Читает state.db ТОЛЬКО на чтение, чистит сообщения, готовит три дайджеста:
  user.md       — все сообщения пользователя (обрезанные), читаются ЦЕЛИКОМ
  answers.md    — только ответы с маркерами отказа/сбоя
  refusals.json — отказы + сверка «отказ × доступные возможности» (скиллы профиля)

Курсор двигается только с --commit и только после успешной записи дайджестов.

Примеры:
  mine.py --dry-run                      # последний месяц, ничего не писать в курсор
  mine.py --commit                       # боевой прогон: пишет дайджесты и двигает курсор
  mine.py --since 2026-11-01 --commit    # явное окно
  mine.py --retro --dry-run              # вся история (только для ручного ретро-прогона)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------- константы

NOISE_PREFIXES = (
    "[important: the user has invoked the",
    "[important: you are running as a scheduled cron job",
    "[important: background process",
    "[important: 2 background processes",
    "[important: 3 background processes",
    "[context compaction",
    "[prior context",
    "[end of prior context",
    "[async delegation complete",
    "[still in progress",
    "[replying to an earlier scheduled cron delivery",
    "[out-of-band user message",
    "you've reached the maximum number of tool-calling iterations",
)
REFUSAL_MARKERS = [
    "нет доступа", "в памяти такого нет", "не могу", "не удалось", "не нашёл",
    "не нашел", "не поддержива", "не вижу", "не уверен", "не получилось",
    "не знаю", "не хватает", "не сработал", "проверить не могу",
    "не доступн", "нет возможности",
]
STOPWORDS = set("""
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только
ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни
быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут где
есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж
тогда кто этот того потому этого какой совсем ним здесь этом один почти мой тем чтобы нее
сейчас были куда зачем всех никогда можно при наконец два об другой хоть после над больше
тот через эти нас про всего них какая много разве три эту моя впрочем хорошо свою этой
перед иногда лучше чуть то есть также этом этом этом the and for you are with that this
""".split())


# ---------------------------------------------------------------- утилиты

def normalize_tokens(text: str) -> set[str]:
    text = re.sub(r"[^a-zа-яё0-9 ]+", " ", text.lower())
    return {t for t in text.split() if len(t) >= 4 and t not in STOPWORDS}


def clean(text: str | None) -> str:
    t = text or ""
    t = re.split(r"--- Attached Context ---", t)[0]
    t = re.split(r"--- Context Warnings ---", t)[0]
    t = re.sub(r"@url:`[^`]*`", " ", t)
    t = re.sub(r"@file:`[^`]*`", " ", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def is_noise(text: str) -> bool:
    low = text.strip().lower()
    if not low:
        return True
    return any(low.startswith(p) for p in NOISE_PREFIXES)


def unix_to_date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%Y-%m-%d")


# ---------------------------------------------------------------- индекс скиллов

def load_skill_index(home: Path) -> list[dict]:
    """Имя, описание, подсказки и путь каждого скилла профиля (для сверки отказов)."""
    hints_path = Path(__file__).resolve().parent / "capability_hints.json"
    hints, generic = {}, set()
    if hints_path.is_file():
        raw = json.loads(hints_path.read_text(encoding="utf-8"))
        hints = {k: v for k, v in raw.items() if not k.startswith("_")}
        generic = set(raw.get("_generic", []))

    out = []
    roots = [home / "skills"]
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("SKILL.md"):
            try:
                head = path.read_text(encoding="utf-8", errors="replace")[:1200]
            except OSError:
                continue
            name_m = re.search(r"^name:\s*(.+)$", head, re.M)
            desc_m = re.search(r"^description:\s*(.+)$", head, re.M)
            name = (name_m.group(1).strip().strip('"\'') if name_m else path.parent.name)
            desc = (desc_m.group(1).strip().strip('"\'') if desc_m else "")
            extra = " ".join(hints.get(name, []))
            out.append({
                "name": name,
                "desc": desc,
                "path": str(path),
                "tokens": normalize_tokens(name + " " + desc + " " + extra),
                "mtime": path.stat().st_mtime,
                "generic": name in generic,
            })
    return out


def tok_hit(a: str, b: str) -> bool:
    """Грубое сравнение с учётом окончаний: «фильма» ~ «фильм», «оценил» ~ «оценк»."""
    n = min(len(a), len(b))
    if n < 4:
        return False
    return a[:5] == b[:5] or a[:4] == b[:4]


def match_capabilities(text: str, index: list[dict], session_ts: float, min_score: int = 3) -> list[dict]:
    toks = normalize_tokens(text)
    hits = []
    for sk in index:
        if sk.get("generic"):
            continue
        vocab = sk["tokens"]
        score = sum(1 for t in toks if any(tok_hit(t, s) for s in vocab))
        if score >= min_score:
            hits.append({
                "skill": sk["name"],
                "path": sk["path"],
                "score": score,
                "changed_after_session": sk["mtime"] > session_ts,
                "changed_on": datetime.fromtimestamp(sk["mtime"]).strftime("%Y-%m-%d %H:%M"),
            })
    hits.sort(key=lambda h: (-h["score"], h["skill"]))
    return hits[:2]


# ---------------------------------------------------------------- сбор данных

def fetch(since_ts: float, db: Path):
    """Сообщения после курсора + метаданные сессий.

    Окно считается по timestamp СООБЩЕНИЙ, а не по started_at сессии: длинная
    telegram-сессия живёт неделями, и по started_at её новые сообщения выпадали бы.
    """
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.execute("pragma query_only = 1")
    rows = conn.execute(
        "select session_id, role, timestamp, content from messages "
        "where timestamp > ? and role in ('user','assistant') order by timestamp", (since_ts,)
    ).fetchall()
    meta = {sid: {"source": src, "started_at": st, "message_count": mc}
            for sid, src, st, mc in conn.execute(
                "select id, source, started_at, message_count from sessions")}
    conn.close()
    return rows, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default=os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    ap.add_argument("--db")
    ap.add_argument("--since")
    ap.add_argument("--months", type=int, default=1)
    ap.add_argument("--retro", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--cap", type=int, default=500, help="обрезка сообщения пользователя, символов")
    ap.add_argument("--commit", action="store_true", help="двигать курсор после успешной записи")
    ap.add_argument("--dry-run", action="store_true", help="ничего не писать в состояние")
    ap.add_argument("--force", action="store_true", help="разрешить писать в уже существующий каталог дайджеста")
    ap.add_argument("--verify-rule", nargs=2, metavar=("FILE", "PATTERN"),
                    help="проверить, есть ли правило уже в файле (антиустаревание правки)")
    args = ap.parse_args()

    # ---- режим проверки актуальности правки: правка уже применена или нет
    if args.verify_rule:
        target, pattern = args.verify_rule
        p = Path(target).expanduser()
        if not p.is_file():
            print(json.dumps({"file": str(p), "error": "файл не найден"}, ensure_ascii=False))
            return 3
        text = p.read_text(encoding="utf-8", errors="replace")
        rx = re.compile(pattern, re.I)
        lines = [i for i, ln in enumerate(text.splitlines(), 1) if rx.search(ln)]
        body = text.splitlines()
        print(json.dumps({
            "file": str(p),
            "pattern": pattern,
            "found": bool(lines),
            "lines": lines[:8],
            "snippet": body[lines[0] - 1][:240] if lines else None,
            "file_mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        }, ensure_ascii=False, indent=1))
        return 0

    home = Path(args.home).expanduser()
    db = Path(args.db).expanduser() if args.db else home / "state.db"
    state_dir = home / "corrections"
    cursor_path = state_dir / "cursor.json"

    cursor = {}
    if cursor_path.is_file():
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))

    if args.retro:
        since_ts = 0.0
    elif args.since:
        since_ts = datetime.fromisoformat(args.since).timestamp()
    elif cursor.get("last_message_ts") or cursor.get("last_started_at"):
        since_ts = float(cursor.get("last_message_ts") or cursor["last_started_at"])
    else:
        since_ts = time.time() - args.months * 30 * 86400

    stamp = datetime.now().strftime("%Y-%m-%d")
    if args.out:
        out_dir = Path(args.out).expanduser()
    else:
        # dry-run никогда не пишет поверх боевого дайджеста за ту же дату
        base = f"{stamp}-dry" if (args.dry_run or not args.commit) else stamp
        out_dir = state_dir / "inbox" / base
    if not args.force:
        n, candidate = 2, out_dir
        while (candidate / "manifest.json").exists():
            candidate = out_dir.with_name(f"{out_dir.name}-r{n}")
            n += 1
        out_dir = candidate
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, session_meta = fetch(since_ts, db)
    skill_index = load_skill_index(home)
    session_ids = sorted({r[0] for r in rows})

    # ---- разбор сообщений
    user_msgs, answers_raw, prev_user = [], [], {}
    for sid, role, ts, content in rows:
        text = clean(content)
        if is_noise(text):
            continue
        if role == "user":
            if len(text) < 12:
                continue
            prev_user[sid] = text
            user_msgs.append({"session": sid, "ts": ts, "source": session_meta.get(sid, {}).get("source", "?"),
                              "chars": len(text), "text": text})
        else:
            if len(text) < 80:
                continue
            answers_raw.append({"session": sid, "ts": ts, "text": text, "ask": prev_user.get(sid, "")})

    # дедупликация (повторные отправки, зеркальные сессии)
    def dedupe(items):
        seen, out = set(), []
        for it in items:
            key = it["text"][:200].lower().strip()
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
        return out

    user_msgs = dedupe(user_msgs)
    answers = dedupe(answers_raw)

    # ---- проход 2: маркеры отказа
    refusals = []
    for a in answers:
        low = a["text"].lower()
        hit = [m for m in REFUSAL_MARKERS if m in low]
        if not hit:
            continue
        ctx = (a["ask"] + " " + a["text"])[:1500]
        refusals.append({
            "session": a["session"], "date": unix_to_date(a["ts"]), "ts": a["ts"],
            "markers": hit,
            "user_ask": a["ask"][:300],
            "answer_excerpt": a["text"][:600],
            "capability_matches": match_capabilities(ctx, skill_index, a["ts"]),
        })

    # ---- запись дайджестов
    with open(out_dir / "user.md", "w", encoding="utf-8") as f:
        f.write(f"# Сообщения пользователя за окно (с {unix_to_date(since_ts)}), {len(user_msgs)} шт.\n\n")
        for i, m in enumerate(user_msgs, 1):
            f.write(f"### [{i}] {m['session']} · {m['source']} · {unix_to_date(m['ts'])}\n")
            f.write(m["text"][: args.cap] + "\n\n")

    with open(out_dir / "answers.md", "w", encoding="utf-8") as f:
        f.write(f"# Ответы с маркерами отказа/сбоя: {len(refusals)} из {len(answers)} содержательных\n\n")
        for i, r in enumerate(refusals, 1):
            caps = ", ".join(f"{c['skill']}(score={c['score']}, изменён_после_сессии={c['changed_after_session']})"
                             for c in r["capability_matches"]) or "—"
            f.write(f"### [R{i}] {r['session']} · {r['date']} · маркеры: {', '.join(r['markers'])}\n")
            f.write(f"вопрос: {r['user_ask'][:200]}\n")
            f.write(f"ответ: {r['answer_excerpt']}\n")
            f.write(f"возможности: {caps}\n\n")

    (out_dir / "refusals.json").write_text(json.dumps(refusals, ensure_ascii=False, indent=1), encoding="utf-8")

    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window_since": unix_to_date(since_ts),
        "sessions": len(session_ids),
        "sessions_ids": session_ids,
        "user_messages": len(user_msgs),
        "answers_substantive": len(answers),
        "refusals": len(refusals),
        "refusals_with_capability": sum(1 for r in refusals if r["capability_matches"]),
        "tokens_estimate": {
            "user_side": round(sum(min(m["chars"], args.cap) for m in user_msgs) / 4),
            "answers_side": round(sum(len(r["answer_excerpt"]) for r in refusals) / 4),
        },
        "skills_indexed": len(skill_index),
        "committed": False,
    }

    if args.commit and not args.dry_run and rows:
        last_sid, last_ts = max(((r[0], r[2]) for r in rows), key=lambda x: x[1])
        cursor = {
            "last_message_ts": last_ts,
            "last_session": last_sid,
            "last_run": datetime.now().isoformat(timespec="seconds"),
            "window_since": unix_to_date(since_ts),
        }
        cursor_path.write_text(json.dumps(cursor, ensure_ascii=False, indent=1), encoding="utf-8")
        manifest["committed"] = True

    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"\nдайджесты: {out_dir}")
    if not rows:
        print("новых сообщений нет — разбирать нечего")
    return 0


if __name__ == "__main__":
    sys.exit(main())
