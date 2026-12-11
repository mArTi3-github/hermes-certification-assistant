# -*- coding: utf-8 -*-
"""Образец вставки дополнений в существующий .docx регламента (python-docx 1.2).

Копировать и заполнять под задачу: SRC — исходный регламент, DST — результат,
ANCHOR_PREFIX — начало абзаца, ПЕРЕД которым встают новые блоки (обычно последний
абзац раздела, который новыми пунктами заменяется).

Запуск интерпретатором с python-docx:
  /home/administrator/.hermes/tools/python-3.14.7+202****0901-linux-x64/bin/python3 \
      insert_into_docx.py
"""
import copy
import shutil
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Twips

SRC = Path("ИСХОДНЫЙ.docx")
DST = Path("РЕЗУЛЬТАТ.docx")
ANCHOR_PREFIX = "Первые слова опорного абзаца"
BODY = "Normal (Web)"  # стиль тела в экспорте из Confluence; сверить по styles.xml


# --- помощники --------------------------------------------------------------
def hl(run):
    """Пометить новый текст жёлтым: человек видит, что добавлено, и снимает заливку разом."""
    run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    return run


def add_body(doc, text):
    p = doc.add_paragraph(style=BODY)
    return p, hl(p.add_run(text))


def add_heading(doc, text):
    """Подзаголовок 1.x: нумерация набирается руками, если в пакете нет numbering.xml."""
    p = doc.add_paragraph(style=BODY)
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(12)
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(14)
    return p


def set_cell_borders(tc):
    tcPr = tc.get_or_add_tcPr()
    borders = OxmlElement("w:tcBorders")
    for edge in ("top", "left", "bottom", "right"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "6")
        e.set(qn("w:space"), "0")
        e.set(qn("w:color"), "auto")
        borders.append(e)
    tcPr.append(borders)


# --- сборка -----------------------------------------------------------------
DST.parent.mkdir(parents=True, exist_ok=True)
shutil.copy(SRC, "base.docx")
doc = Document("base.docx")

anchor = next(p for p in doc.paragraphs if p.text.startswith(ANCHOR_PREFIX))
# гиперссылку на смежный регламент переиспользуем, а не набираем заново (r:id остаётся валидным)
link_el = copy.deepcopy(anchor._p.find(qn("w:hyperlink"))) if anchor._p.find(qn("w:hyperlink")) else None

blocks = []

p, _ = add_body(doc, "Текст вводного абзаца.")
blocks.append(p)
blocks.append(add_heading(doc, "1.1 Заголовок дополнения"))
for item in ("а) пункт перечня;", "б) пункт перечня;"):
    p, _ = add_body(doc, item)
    blocks.append(p)

# абзац с гиперссылкой: текст ссылки в исходнике уже содержит «, поэтому фраза строится
# так, чтобы открывающая кавычка не удвоилась
p, _ = add_body(doc, "б) ревью в рамках экспертизы кода (")
if link_el is not None:
    p._p.append(link_el)
hl(p.add_run("); дальнейший текст пункта."))
blocks.append(p)

# таблица примеров: шапка с заливкой F1F2F4, кегль 11, сетка single
rows = [("Язык", "Опасная конструкция", "Безопасная конструкция"),
        ("C/C++", "strcpy(buf, input);", "snprintf(buf, sizeof(buf), \"%s\", input)")]
table = doc.add_table(rows=len(rows), cols=len(rows[0]))
tblPr = table._tbl.tblPr
for tag, attrs in (("w:tblW", {"w:w": "5000", "w:type": "pct"}),):
    el = OxmlElement(tag)
    for k, v in attrs.items():
        el.set(qn(k), v)
    tblPr.append(el)
borders = OxmlElement("w:tblBorders")
for edge in ("top", "left", "bottom", "right"):
    e = OxmlElement(f"w:{edge}")
    e.set(qn("w:val"), "single")
    e.set(qn("w:sz"), "6")
    e.set(qn("w:space"), "0")
    e.set(qn("w:color"), "auto")
    borders.append(e)
tblPr.append(borders)

for i, vals in enumerate(rows):
    for j, val in enumerate(vals):
        cell = table.cell(i, j)
        cell.width = Twips((1700, 3400, 4260)[j])
        set_cell_borders(cell._tc)
        cp = cell.paragraphs[0]
        run = cp.add_run(val)
        run.font.size = Pt(11)
        run.font.name = "Times New Roman"
        if i == 0:
            run.bold = True
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), "F1F2F4")
            cell._tc.get_or_add_tcPr().append(shd)
blocks.append(table)

# перенос собранного перед опорным абзацем и удаление самого опорного абзаца
for el in blocks:
    anchor._p.addprevious(el._element)  # _element работает и для Paragraph (_p), и для Table (_tbl)
anchor._p.getparent().remove(anchor._p)

doc.save(DST)
print("saved:", DST)

# --- проверка ---------------------------------------------------------------
check = Document(DST)
xml_hyperlinks = check.element.body.findall(
    ".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hyperlink")
print("tables:", len(check.tables), [f"{len(t.rows)}x{len(t.columns)}" for t in check.tables])
print("hyperlinks:", len(xml_hyperlinks))
for par in check.paragraphs:
    if par.text.startswith("б)"):
        print("проверить кавычки:", par.text[:120])
