#!/usr/bin/env python3
"""Собирает аналитическую записку .docx из findings.json.

Использование:
    python3 scripts/build_note.py findings.json [-o "записка.docx"]
    python3 scripts/build_note.py findings.json --check      # только проверить вход

Схема findings.json — в templates/finding-card.md, структура записки — в templates/note.md.
Требует python-docx: проверка на входе, без него скрипт сообщает, какой интерпретатор нужен
(`python3 -c 'import docx'`).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PRIORITY_ORDER = {"Блокер": 0, "Высокий": 1, "Средний": 2, "Низкий": 3}
PRIORITY_BY_LOWER = {k.lower(): k for k in PRIORITY_ORDER}
STATUSES = {"выполняется", "частично", "не выполняется", "неприменимо", "требует подтверждения"}
PASSPORT_FIELDS = [
    ("title", "Документ"),
    ("kind", "Тип"),
    ("issuer", "Орган"),
    ("stage", "Стадия"),
    ("date", "Дата и редакция"),
    ("replaces", "Что заменяет"),
    ("effective", "Срок вступления"),
    ("scope", "Область действия"),
]


def fail(msg: str) -> None:
    print(f"ОШИБКА: {msg}", file=sys.stderr)
    raise SystemExit(2)


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        fail(f"нет файла {path}")
    except json.JSONDecodeError as exc:
        fail(f"{path}: не JSON — {exc}")
    return data


def validate(data: dict, need_docx: bool) -> list[str]:
    notes: list[str] = []
    doc = data.get("document") or {}
    if not doc.get("title"):
        fail("document.title пуст — без названия документа записка не собирается")
    for key, label in PASSPORT_FIELDS[1:]:
        if not doc.get(key):
            notes.append(f"паспорт: не заполнено «{label}»")

    findings = data.get("findings") or []
    if not findings:
        fail("findings пуст: нет ни одной находки")

    seen_ids: set[str] = set()
    for i, f in enumerate(findings, 1):
        where = f.get("id") or f"#{i}"
        for key in ("id", "clause", "requirement", "priority", "status"):
            if not f.get(key):
                fail(f"находка {where}: не заполнено «{key}»")
        if where in seen_ids:
            fail(f"находка {where}: повторяется id")
        seen_ids.add(where)
        if f["priority"] not in PRIORITY_ORDER:
            fail(f"находка {where}: приоритет «{f['priority']}» не из списка {list(PRIORITY_ORDER)}")
        if f["status"] not in STATUSES:
            fail(f"находка {where}: статус «{f['status']}» не из списка {sorted(STATUSES)}")
        if f["status"] in {"выполняется", "частично", "не выполняется"} and not f.get("source"):
            fail(f"находка {where}: статус «{f['status']}» без source — утверждение о продукте требует источника")
        if not f.get("quote"):
            notes.append(f"находка {where}: нет дословной цитаты (quote)")
        if PRIORITY_ORDER[f["priority"]] <= 1 and not f.get("argument"):
            notes.append(f"находка {where}: приоритет «{f['priority']}» без развёрнутой аргументации")
        if f.get("argument") and not f.get("proposal"):
            notes.append(f"находка {where}: есть аргументация, но нет предложенной редакции")
    if need_docx:
        try:
            import docx  # noqa: F401
        except ImportError:
            fail("нет python-docx — запустить интерпретатором, где он установлен (python3 -c 'import docx')")
    return notes


def sort_findings(findings: list[dict]) -> list[dict]:
    def clause_key(f: dict) -> tuple:
        nums = [int(n) for n in re.findall(r"\d+", str(f.get("clause", "")))]
        return (PRIORITY_ORDER[f["priority"]], nums or [10**6], str(f.get("clause")))

    return sorted(findings, key=clause_key)


def add_runs(par, text: str) -> None:
    """Жирный текст через **...** и курсив через *...*."""
    for chunk in re.split(r"(\*\*[^*]+\*\*)", text):
        if not chunk:
            continue
        if chunk.startswith("**") and chunk.endswith("**"):
            par.add_run(chunk[2:-2]).bold = True
        else:
            for sub in re.split(r"(\*[^*]+\*)", chunk):
                if not sub:
                    continue
                if sub.startswith("*") and sub.endswith("*") and len(sub) > 2:
                    par.add_run(sub[1:-1]).italic = True
                else:
                    par.add_run(sub)


def render_markdown(doc, md: str) -> None:
    from docx.shared import Cm

    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=3)
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=2)
        elif line.startswith("# "):
            doc.add_heading(line[2:].strip(), level=1)
        elif line.lstrip().startswith(("- ", "* ")):
            p = doc.add_paragraph(style="List Bullet")
            add_runs(p, line.lstrip()[2:])
        elif re.match(r"^\d+\.\s", line.strip()):
            p = doc.add_paragraph(style="List Number")
            add_runs(p, re.sub(r"^\d+\.\s+", "", line.strip()))
        elif line.lstrip().startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(1)
            add_runs(p, line.lstrip()[2:])
            for r in p.runs:
                r.italic = True
        else:
            add_runs(doc.add_paragraph(), line.strip())


def table(doc, headers: list[str], rows: list[list[str]], widths_cm: list[float] | None = None):
    from docx.shared import Cm, Pt

    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    for i, h in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(h)
        run.bold = True
        run.font.size = Pt(11)
    for row in rows:
        cells = t.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            add_runs(cells[i].paragraphs[0], str(val))
            for r in cells[i].paragraphs[0].runs:
                r.font.size = Pt(11)
    if widths_cm:
        t.autofit = False
        for i, w in enumerate(widths_cm):
            if i < len(t.columns):
                t.columns[i].width = Cm(w)
        for row in t.rows:
            for i, w in enumerate(widths_cm):
                if i < len(row.cells):
                    row.cells[i].width = Cm(w)
    _row_flags(t)
    return t


def _row_flags(table) -> None:
    """Шапка повторяется на новой странице, строки не рвутся по половине."""
    from docx.oxml.ns import qn

    head = table.rows[0]._tr.get_or_add_trPr()
    if head.find(qn("w:tblHeader")) is None:
        head.append(head.makeelement(qn("w:tblHeader"), {}))
    for row in table.rows:
        tr_pr = row._tr.get_or_add_trPr()
        if tr_pr.find(qn("w:cantSplit")) is None:
            tr_pr.append(tr_pr.makeelement(qn("w:cantSplit"), {}))


def build(data: dict, out: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    for section in doc.sections:
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(1.5)
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)

    meta = data["document"]
    findings = sort_findings(data["findings"])
    blockers = sum(1 for f in findings if f["priority"] == "Блокер")
    no_impact = [f for f in findings if f.get("risk") == "влияния не выявлено"]

    title = doc.add_heading(f"Аналитическая записка по документу «{meta['title']}»", level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_heading("1. Паспорт документа", level=2)
    table(
        doc,
        ["Поле", "Значение"],
        [[label, meta.get(key, "—")] for key, label in PASSPORT_FIELDS],
        widths_cm=[4.8, 12.1],
    )

    doc.add_heading("2. Вывод", level=2)
    summary = data.get("summary")
    if summary:
        render_markdown(doc, summary)
    else:
        doc.add_paragraph(
            f"Находок: {len(findings)}, блокеров: {blockers}. "
            "Сводка не заполнена — дописать до отправки."
        )

    doc.add_heading("3. Сводная таблица находок", level=2)
    table(
        doc,
        ["№", "Пункт", "Приоритет", "Влияние", "Требование (кратко)", "Статус у нас"],
        [
            [
                f["id"],
                f["clause"],
                f["priority"],
                ", ".join(f.get("impact") or []) or "—",
                f["requirement"],
                f["status"],
            ]
            for f in findings
        ],
        widths_cm=[1.4, 1.7, 2.4, 3.0, 5.4, 3.0],
    )

    argued = [f for f in findings if f.get("argument")]
    if argued:
        doc.add_heading("4. Аргументация по находкам", level=2)
        for f in argued:
            doc.add_heading(f"{f['id']}. {f['clause']} — {f['priority']}", level=3)
            if f.get("quote"):
                q = doc.add_paragraph()
                add_runs(q, f["quote"])
                for r in q.runs:
                    r.italic = True
            render_markdown(doc, f["argument"])

    proposals = [f for f in findings if (f.get("proposal") or "").strip() not in {"", "—", "-"}]
    if proposals:
        doc.add_heading("5. Предложения по редакции", level=2)
        table(
            doc,
            ["№", "Пункт", "Предложение"],
            [[f["id"], f["clause"], f["proposal"]] for f in proposals],
            widths_cm=[1.4, 1.9, 13.6],
        )

    doc.add_heading("6. Приложения", level=2)
    if no_impact:
        doc.add_paragraph("Требования без выявленного влияния: " + ", ".join(f["clause"] for f in no_impact) + ".")
    sources = data.get("sources") or []
    if sources:
        doc.add_paragraph("Источники и даты сверки:")
        for s in sources:
            p = doc.add_paragraph(style="List Bullet")
            add_runs(p, str(s))
    else:
        doc.add_paragraph("Источники не указаны — дописать до отправки.")

    doc.add_paragraph()
    add_runs(doc.add_paragraph(), f"Подготовлено: {data.get('prepared', '—')}")

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Сборка аналитической записки .docx из findings.json")
    ap.add_argument("findings", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=None)
    ap.add_argument("--check", action="store_true", help="только проверить вход, файл не собирать")
    args = ap.parse_args()

    data = load(args.findings)
    notes = validate(data, need_docx=not args.check)
    for n in notes:
        print(f"ВНИМАНИЕ: {n}")
    findings = data["findings"]
    by_priority: dict[str, int] = {}
    for f in findings:
        by_priority[f["priority"]] = by_priority.get(f["priority"], 0) + 1
    print(f"находок: {len(findings)} " + ", ".join(f"{k}: {v}" for k, v in sorted(by_priority.items(), key=lambda kv: PRIORITY_ORDER[kv[0]])))
    if args.check:
        print("проверка пройдена, файл не собирался")
        return

    out = args.out or args.findings.with_name(args.findings.stem + ".docx")
    build(data, out)
    print(f"записка: {out}")


if __name__ == "__main__":
    main()
