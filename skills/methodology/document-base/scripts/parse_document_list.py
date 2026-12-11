#!/usr/bin/env python3
"""Разбор присланного перечня документов (текст письма/списка) в JSON для `kb plan import`.

Вход — плоский текст, сгруппированный по органам (ФСТЭК России, ФСБ России, ПП, УП, ФЗ, ГОСТ).
Выход — JSON-массив записей: id, kind, number, date, org, scope, title, note.

    python3 parse_document_list.py list.txt plan.json

После разбора обязательно просмотреть вывод на предмет: пустых номеров у документов без
номера (методические документы — норма), повторов одного номера с разными датами,
строк, где в одном абзаце склеены два разных документа. Такие места фиксируются в `note`
записи и уточняются у человека до загрузки текста.
"""
import json
import re
import sys
from pathlib import Path

MONTHS = {m: i for i, m in enumerate(
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), 1)}
SECTIONS = {"ФСТЭК России": "ФСТЭК России", "ФСБ России": "ФСБ России", "ПП": "Правительство РФ",
            "УП": "Президент РФ", "ФЗ": "Федеральное Собрание", "ГОСТ": "Росстандарт"}
ENTRY_START = re.compile(
    r"^(приказ|положение|регламент|требовани|порядок|методический|указ|федеральный|фз|пп|№|гост|правила)",
    re.I)


def norm(text: str) -> str:
    text = text.replace("\r", "").replace("\u00a0", " ").replace("«", " ").replace("»", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def parse_date(text: str) -> str:
    m = re.search(r"(\d{1,2})\s+([а-я]+)\s+(\d{4})", text)
    if m and m.group(2) in MONTHS:
        return f"{int(m.group(3)):04d}-{MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{1,2})\.(\d{2})\.(\d{4})", text)
    if m:
        return f"{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return ""


def split_entries(lines: list[str]) -> list[str]:
    out, cur = [], ""
    for line in filter(None, lines):
        if ENTRY_START.match(line):
            if cur:
                out.append(cur)
            cur = line
        elif cur:
            cur = f"{cur} {line}".strip()
    if cur:
        out.append(cur)
    return out


def classify(entry: str, section: str) -> tuple[str, str, str]:
    if section == "ГОСТ" or entry.upper().startswith("ГОСТ"):
        m = re.search(r"ГОСТ(?:\s+Р)?\s+([\d.]+-(\d{4}))", entry, re.I)
        kind = "ГОСТ Р" if re.search(r"ГОСТ\s+Р", entry, re.I) else "ГОСТ"
        return kind, (m.group(1) if m else ""), (m.group(2) if m else "")
    if section == "ПП":
        m = re.search(r"(?:№|N)\s*(\d+)", entry)
        return "постановление", (m.group(1) if m else ""), parse_date(entry)
    if section == "ФЗ" or "-ФЗ" in entry:
        m = re.search(r"(?:№|N)\s*(\d+)", entry)
        return "ФЗ", (m.group(1) if m else ""), parse_date(entry)
    num = re.search(r"(?:№|N)\s*(\d+)", entry)
    low = entry.lower()
    kind = ("методический документ" if low.startswith("методический") else
            "положение" if low.startswith("положение") else
            "регламент" if low.startswith("регламент") else
            "порядок" if low.startswith("порядок") else
            "правила" if low.startswith("правила") else
            "указ" if low.startswith("указ") else
            "требования" if low.startswith("требовани") else "приказ")
    return kind, (num.group(1) if num else ""), parse_date(entry)


def title_of(entry: str) -> str:
    quoted = re.findall(r"«([^»]{10,})»", entry) + re.findall(r'"([^"]{10,})"', entry)
    if quoted:
        return max(quoted, key=len)
    m = re.match(r"ГОСТ(?:\s+Р)?\s+[\d.]+-\d{4}\s+(.+)", entry, re.I)
    return m.group(1).strip() if m else entry[:180]


PREFIX = {"ФСТЭК России": "fstec", "ФСБ России": "fsb", "Правительство РФ": "pp",
          "Президент РФ": "up", "Федеральное Собрание": "fz"}


def main(src: str, dst: str) -> None:
    section, buf, sections = None, [], {}
    for raw in Path(src).read_text(encoding="utf-8").splitlines():
        line = norm(raw)
        if line in SECTIONS:
            if section:
                sections[section] = buf
            section, buf = line, []
        elif section:
            buf.append(line)
    if section:
        sections[section] = buf

    docs, seen = [], {}
    for sec, lines in sections.items():
        for entry in split_entries(lines):
            kind, num, date = classify(entry, sec)
            org = SECTIONS[sec]
            if kind.startswith("ГОСТ"):
                doc_id = ("gost-r-" if kind == "ГОСТ Р" else "gost-") + num
            elif kind == "методический документ":
                doc_id = "fstec-md-" + re.sub(r"\W+", "-", date or title_of(entry).lower())[:40]
            else:
                doc_id = f"{PREFIX[org]}-{num if num else ''}-{date}"
            doc_id = re.sub(r"[^a-z0-9-]+", "-", doc_id.lower()).strip("-")
            if doc_id in seen:
                seen[doc_id].setdefault("dupes", []).append(entry)
                continue
            rec = {"id": doc_id, "kind": kind, "number": num, "date": date, "org": org,
                   "scope": "gost" if kind.startswith("ГОСТ") else
                            ("method" if kind == "методический документ" else "npa"),
                   "title": title_of(entry).strip().rstrip("."), "raw": entry}
            seen[doc_id] = rec
            docs.append(rec)

    by_num = {}
    for doc in docs:
        if doc["number"]:
            by_num.setdefault((doc["org"], doc["number"]), []).append(doc)
    print(f"записей: {len(docs)}")
    for doc in docs:
        if doc.get("dupes"):
            print(f"  повтор: {doc['org']} №{doc['number']} — {len(doc['dupes'])}")
    for (org, num), group in by_num.items():
        if len(group) > 1:
            print(f"  один номер: {org} №{num}: " + "; ".join(
                f"{d['date'] or '—'} {d['kind']}" for d in group))
    Path(dst).write_text(json.dumps(docs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"сохранено: {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
