#!/usr/bin/env python3
"""Собирает отзыв из findings.json по типовой форме.

Форма — assets/otzyv-form.docx (альбомный A4, 5 колонок, шапка «Отзыв» + подзаголовок + название).

Название документа берётся дословно из поля document.title, подзаголовок — из document.kind_line
(«на проект требований безопасности информации», «на проект национального стандарта» и т. п.).
Оба поля — с титульного листа документа, а не из памяти и не из реестра; сверка с исходником —
флаг --source (сравнение по нормализованному тексту: пробелы, кавычки, тире).

Использование:
    python3 scripts/build_otzyv.py findings.json --source "Требования.docx" -o "Отзыв.docx"
    python3 scripts/build_otzyv.py findings.json --source "Требования.docx" --check

Требуемые поля каждой находки: element (или clause), remark, proposal, rationale.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_FORM = HERE.parent / "assets" / "otzyv-form.docx"
NAME_PLACEHOLDER = "<Название документа>"
SUBTITLE_PLACEHOLDER = "на проект национального стандарта"
FONT = "Times New Roman"
FONT_SIZE_PT = 12
QUOTES = str.maketrans({"\u00ab": '"', "\u00bb": '"', "\u201e": '"', "\u201c": '"', "\u201d": '"',
                        "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})


def fail(msg: str) -> None:
    print(f"ОШИБКА: {msg}", file=sys.stderr)
    raise SystemExit(2)


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        fail(f"нет файла {path}")
    except json.JSONDecodeError as exc:
        fail(f"{path}: не JSON — {exc}")


def norm(text: str) -> str:
    text = " ".join(text.translate(QUOTES).split()).lower()
    return " ".join("".join(ch for ch in text if ch not in ".,;:").split())


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError:
            fail("нет python-docx — нечем прочитать исходный документ (.docx)")
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(parts)
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        try:
            out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            fail("нет pdftotext — сохраните документ в .docx или .txt")
        if out.returncode != 0:
            fail(f"pdftotext не смог прочитать {path}: {out.stderr.strip()[:200]}")
        return out.stdout
    fail(f"не знаю, как читать {path.suffix}: нужен .docx, .pdf или .txt")


STOPWORDS = {"на", "проект", "проекта", "к", "по", "и", "в", "о", "об", "для", "из", "его"}


def check_against_source(title: str, subtitle: str, source: Path) -> list[str]:
    """Название — дословно из документа; тип в подзаголовке — подтверждён словами документа."""
    problems: list[str] = []
    haystack = norm(extract_text(source))

    needle = norm(title)
    if needle not in haystack:
        idx = haystack.find(" ".join(needle.split()[:6]))
        hint = f"; в документе похоже на: «{haystack[idx: idx + len(needle) + 20].strip()}»" if idx >= 0 else ""
        problems.append(f"название не найдено в документе дословно{hint}")

    words = [w for w in re.findall(r"[а-яёa-z\-]+", subtitle.lower()) if w not in STOPWORDS and len(w) >= 5]
    stems = [w[:6] for w in words]
    if stems and not any(s in haystack for s in stems):
        problems.append(
            "подзаголовок не подтверждён документом: в нём нет ни одного из слов "
            + ", ".join(f"«{w}»" for w in words)
            + " (ГОСТ — это не требования ФСТЭК; тип берётся из документа)"
        )
    return problems


def validate(data: dict) -> list[str]:
    notes: list[str] = []
    doc = data.get("document") or {}
    if not str(doc.get("title") or "").strip():
        fail("document.title пуст — название документа нужно в шапке отзыва")
    if not str(doc.get("kind_line") or "").strip():
        kind = str(doc.get("kind") or "").strip()
        derived = re.sub(r"^проект\s+", "", kind, flags=re.I)
        if derived:
            notes.append(
                "document.kind_line не задан: подзаголовок собран из kind ("
                f"«на проект {derived}») — сверьте с титульным листом"
            )
        else:
            fail("document.kind_line и document.kind пусты — нечего ставить подзаголовком отзыва")

    findings = data.get("findings") or []
    if not findings:
        fail("findings пуст: нечего выносить в отзыв")
    missing: list[str] = []
    for i, f in enumerate(findings, 1):
        where = f.get("id") or f"#{i}"
        problems = [k for k in ("remark", "proposal", "rationale") if not str(f.get(k) or "").strip()]
        if not (f.get("element") or f.get("clause")):
            problems.append("element/clause")
        if problems:
            missing.append(f"{where}: {', '.join(problems)}")
    if missing:
        fail("в форму нужны remark, proposal и rationale — не заполнено у " + "; ".join(missing))
    return notes


def subtitle_for(doc: dict) -> str:
    line = str(doc.get("kind_line") or "").strip()
    if line:
        return line
    kind = re.sub(r"^проект\s+", "", str(doc.get("kind") or "").strip(), flags=re.I)
    return f"на проект {kind}" if kind else "на проект документа"


def order_key(f: dict) -> tuple:
    element = str(f.get("element") or f.get("clause") or "").strip()
    low = element.lower()
    if low.startswith("в целом"):
        return (0, (0,), element)
    if low.startswith("введен"):
        return (1, (0,), element)
    nums = tuple(int(n) for n in re.findall(r"\d+", element))
    if nums:
        return (2, nums, element)
    return (3, (0,), element)


def replace_paragraph_text(doc, old: str, new: str, what: str) -> bool:
    for p in doc.paragraphs:
        if old in p.text:
            runs = p.runs
            if not runs:
                p.add_run(new)
                return True
            runs[0].text = new
            for extra in runs[1:]:
                extra.text = ""
            return True
    print(f"ВНИМАНИЕ: в форме не найден {what} — проверьте шаблон", file=sys.stderr)
    return False


def set_cell(cell, text: str) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt

    for extra in cell.paragraphs[1:]:
        extra._element.getparent().remove(extra._element)
    par = cell.paragraphs[0]
    # строка-образец может нести автонумерацию и отступы списка — наследнику они не нужны
    p_pr = par._p.get_or_add_pPr()
    for tag in ("w:numPr", "w:ind"):
        el = p_pr.find(qn(tag))
        if el is not None:
            p_pr.remove(el)
    for run in list(par.runs):
        run.text = ""
    run = par.add_run(text)
    run.font.name = FONT
    run.font.size = Pt(FONT_SIZE_PT)


def fill_table(table, findings: list[dict]) -> None:
    data_rows = list(table.rows)[1:]
    if not data_rows:
        fail("в форме нет ни одной строки-образца для содержания")
    proto = copy.deepcopy(data_rows[-1]._tr)
    for row in data_rows:
        table._tbl.remove(row._tr)

    for i, f in enumerate(findings, 1):
        table._tbl.append(copy.deepcopy(proto))
        cells = table.rows[-1].cells
        set_cell(cells[0], str(i))
        set_cell(cells[1], str(f.get("element") or f.get("clause")))
        set_cell(cells[2], str(f["remark"]))
        set_cell(cells[3], str(f["proposal"]))
        set_cell(cells[4], str(f["rationale"]))


def add_conclusion(table, heading: str, paragraphs: list[str]) -> None:
    """Две строки в конце таблицы с объединёнными ячейками: заголовок и текст."""
    from docx.oxml.ns import qn
    from docx.shared import Pt

    proto = copy.deepcopy(table.rows[-1]._tr)

    def merged_row(text: str, bold: bool = False) -> None:
        table._tbl.append(copy.deepcopy(proto))
        row = table.rows[-1]
        cells = row.cells
        cell = cells[0]
        for other in cells[1:]:
            cell = cell.merge(other)
        set_cell(cell, text)
        if bold:
            for run in cell.paragraphs[0].runs:
                run.bold = True
                run.font.size = Pt(FONT_SIZE_PT)

    merged_row(heading, bold=True)
    for part in paragraphs:
        merged_row(part)


def repeat_header(table) -> None:
    from docx.oxml.ns import qn

    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:tblHeader")) is None:
        tr_pr.append(tr_pr.makeelement(qn("w:tblHeader"), {}))


def build(data: dict, out: Path, form: Path, author: str | None) -> None:
    try:
        from docx import Document
    except ImportError:
        fail("нет python-docx — запустить интерпретатором, где он установлен (python3 -c 'import docx')")
    if not form.exists():
        fail(f"нет формы {form}")

    doc = Document(str(form))
    title = str(data["document"]["title"]).strip()
    display = title if title[:1] in {"\u00ab", '"'} else f"\u00ab{title}\u00bb"
    subtitle = subtitle_for(data["document"])

    replace_paragraph_text(doc, SUBTITLE_PLACEHOLDER, subtitle, "подзаголовок формы")
    replace_paragraph_text(doc, NAME_PLACEHOLDER, display, "плейсхолдер названия документа")

    if not doc.tables:
        fail("в форме нет таблицы — проверьте assets/otzyv-form.docx")
    findings = sorted(data["findings"], key=order_key)
    fill_table(doc.tables[0], findings)
    repeat_header(doc.tables[0])
    conclusion = data.get("conclusion") or []
    if conclusion:
        heading = data.get("conclusion_title") or "Общее заключение"
        add_conclusion(doc.tables[0], heading, list(conclusion))

    if author and len(doc.tables) > 1:
        set_cell(doc.tables[1].rows[0].cells[0], author)

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))


def main() -> None:
    ap = argparse.ArgumentParser(description="Отзыв по типовой форме из findings.json")
    ap.add_argument("findings", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=None)
    ap.add_argument("--form", type=Path, default=DEFAULT_FORM)
    ap.add_argument("--source", type=Path, default=None,
                    help="исходный документ для сверки названия и подзаголовка (.docx/.pdf/.txt)")
    ap.add_argument("--author", default=None, help="составитель отзыва: ФИО, должность")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    data = load(args.findings)
    notes = validate(data)
    if args.source:
        notes += check_against_source(str(data["document"]["title"]).strip(), subtitle_for(data["document"]), args.source)
    else:
        notes.append("название не сверено с исходником: передайте --source, чтобы проверить дословность")
    for n in notes:
        print(f"ВНИМАНИЕ: {n}")

    blocking = [n for n in notes if n.startswith("название не найдено") or n.startswith("подзаголовок не подтверждён")]
    if blocking:
        fail("шапка отзыва не совпадает с документом — название и подзаголовок берутся с титульного листа дословно")

    print(f"строк в отзыве: {len(data['findings'])}")
    if args.check:
        print("проверка пройдена, файл не собирался")
        return

    out = args.out or args.findings.with_name("Отзыв — " + str(data["document"]["title"])[:60] + ".docx")
    build(data, out, args.form, args.author)
    print(f"отзыв: {out}")


if __name__ == "__main__":
    main()
