#!/usr/bin/env python3
"""check_norm_refusal.py — проверка отказа «такого документа нет» по каталогу корпуса.

Зачем: главный промах этого профиля — отказ «в базе нет документа», когда документ лежит в
`docs/<скоуп>/<id>/<версия>.txt` и внесён в `catalog.md`/`manifest.yaml`. Маркером на стороне
пользователя такой промах не ловится, а нечёткая сверка «отказ × возможности» даёт ложные
совпадения. Здесь проверка детерминированная: из текста отказа вытаскиваются реквизиты
(ГОСТ, «приказ № N», «постановление № N»), и каждое сверяется с каталогом.

    check_norm_refusal.py --text "в базе нет ГОСТ Р 56939-2024"
    check_norm_refusal.py --refusals corrections/inbox/2026-12-05/refusals.json
    check_norm_refusal.py --refusals <каталог дайджеста>     # возьмёт refusals.json внутри

Код возврата: 0 — упоминаний норм нет или все найдены; 2 — есть реквизит, которого нет в каталоге
(кандидат в промах, требует чтения ответа); 3 — вход не найден.

Реквизиты берутся из каталога (`$HERMES_HOME/catalog.md`), статус — оттуда же: запись со статусом
«нужен текст» означает, что документ зарегистрирован, но текста в корпусе нет, и отказ про
отсутствие текста может быть верным.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

KIND_STEMS = (
    "приказ", "порядок", "положен", "требован", "постановлен", "указ",
    "регламент", "методическ", "стандарт", "правил",
)
ORG = r"(?:ФСТЭК|ФСБ|Правительства|Президента|Росстандарта|Ростехнадзора)?"


def load_catalog(home: Path) -> list[dict]:
    path = home / "catalog.md"
    if not path.is_file():
        sys.exit(f"каталог не найден: {path}")
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or set(line.strip()) <= {"|", "-", " ", ":"}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6 or cells[0] in {"id", ""}:
            continue
        doc_id, kind, date, org, scope, status = cells[:6]
        num = re.search(r"(\d+)$", kind)
        rows.append({
            "id": doc_id,
            "kind": kind,
            "number": num.group(1) if num else None,
            "date": date,
            "org": org,
            "scope": scope,
            "status": status,
        })
    return rows


def kind_stem(word: str) -> str:
    low = word.lower()
    for stem in KIND_STEMS:
        if low.startswith(stem):
            return stem
    return ""


def extract_refs(text: str) -> list[dict]:
    """Реквизиты нормативных документов, упомянутых в тексте отказа."""
    refs: list[dict] = []

    for m in re.finditer(r"ГОСТ\s*(?:Р\s*)?(\d{3,5})(?:[.\-–](\d{4}))?", text, re.I):
        refs.append({"kind": "гост", "number": m.group(1), "year": m.group(2),
                     "org": "Росстандарт", "raw": m.group(0).strip()})

    pattern = rf"({'|'.join(KIND_STEMS)})\w*\s*({ORG})[^.\n;]{{0,30}}?(?:№|N|номер)\s*(\d{{1,4}})"
    for m in re.finditer(pattern, text, re.I):
        refs.append({"kind": kind_stem(m.group(1)), "number": m.group(3), "year": None,
                     "org": m.group(2), "raw": m.group(0).strip()})

    # «№ 76» рядом с органом, без слова-вида перед ним
    for m in re.finditer(rf"(ФСТЭК|ФСБ|Росстандарт)\w*[^.\n;]{{0,30}}?(?:№|N)\s*(\d{{1,4}})", text, re.I):
        ref = {"kind": "", "number": m.group(2), "year": None, "org": m.group(1),
               "raw": m.group(0).strip()}
        if not any(r["number"] == ref["number"] for r in refs):
            refs.append(ref)

    # дедупликация по паре «вид + номер»
    seen, out = set(), []
    for r in refs:
        key = (r["kind"], r["number"], r["year"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def org_matches(ref_org: str, row_org: str) -> bool:
    if not ref_org:
        return True
    return ref_org.lower() in (row_org or "").lower()


def match_ref(ref: dict, catalog: list[dict]) -> dict:
    # 1) точное совпадение вида и номера
    for row in catalog:
        if ref["kind"] == "гост":
            if not row["id"].startswith("gost"):
                continue
            if ref["number"] not in row["kind"] and not row["id"].startswith(f"gost-r-{ref['number']}"):
                continue
            if ref["year"] and ref["year"] not in row["date"]:
                continue
            return {"verdict": "есть в каталоге", "doc": row}
        row_stem = kind_stem(row["kind"].split()[0]) if row["kind"] else ""
        if ref["kind"] and row_stem != ref["kind"]:
            continue
        if row["number"] != ref["number"]:
            continue
        return {"verdict": "есть в каталоге", "doc": row}

    # 2) тот же номер под другим видом («приказ № 76» ↔ запись «требования 76»):
    #    номер вместе с органом уникален, вид в каталоге показываем отдельно
    if ref["kind"] != "гост":
        same_number = [r for r in catalog if r["number"] == ref["number"]
                       and org_matches(ref["org"], r["org"])]
        if len(same_number) == 1:
            return {"verdict": "есть в каталоге (вид в каталоге не тот же)", "doc": same_number[0]}
        if len(same_number) > 1:
            return {"verdict": f"неоднозначно: {len(same_number)} записей с номером {ref['number']}", "doc": None}

    return {"verdict": "нет в каталоге", "doc": None}


def check_text(text: str, catalog: list[dict]) -> dict:
    refs = extract_refs(text)
    results = []
    for ref in refs:
        m = match_ref(ref, catalog)
        results.append({
            "упомянуто": ref["raw"],
            "вид": ref["kind"] or "не распознан",
            "номер": ref["number"],
            "вердикт": m["verdict"],
            "id": m["doc"]["id"] if m["doc"] else None,
            "статус_в_каталоге": m["doc"]["status"] if m["doc"] else None,
        })
    return {"упоминаний": len(refs), "проверки": results}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default=os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    ap.add_argument("--text", help="текст отказа для проверки")
    ap.add_argument("--refusals", help="refusals.json или каталог дайджеста с ним")
    args = ap.parse_args()

    home = Path(args.home).expanduser()
    catalog = load_catalog(home)

    if args.text:
        print(json.dumps(check_text(args.text, catalog), ensure_ascii=False, indent=1))
        res = check_text(args.text, catalog)
        return 2 if any(p["вердикт"] == "нет в каталоге" for p in res["проверки"]) else 0

    if not args.refusals:
        ap.error("нужен --text или --refusals")

    target = Path(args.refusals).expanduser()
    if target.is_dir():
        target = target / "refusals.json"
    if not target.is_file():
        print(json.dumps({"error": "файл не найден", "file": str(target)}, ensure_ascii=False))
        return 3

    items = json.loads(target.read_text(encoding="utf-8"))
    out, missing = [], 0
    for it in items:
        text = (it.get("user_ask", "") + " " + it.get("answer_excerpt", ""))
        res = check_text(text, catalog)
        if res["упоминаний"]:
            miss = [p for p in res["проверки"] if p["вердикт"] == "нет в каталоге"]
            missing += len(miss)
            out.append({
                "сессия": it.get("session"),
                "дата": it.get("date"),
                "проверки": res["проверки"],
                "кандидат_в_промах": bool(miss),
            })

    print(json.dumps({
        "каталог": str(home / "catalog.md"),
        "отказов_с_реквизитами": len(out),
        "реквизитов_нет_в_каталоге": missing,
        "детали": out,
    }, ensure_ascii=False, indent=1))

    if not out:
        print("\nупоминаний нормативных документов в отказах нет — проверка неприменима, "
              "дальше только чтение дайджестов", file=sys.stderr)
    return 2 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
