#!/usr/bin/env python3
"""Режим B — проверка и правка отчёта SAST: `_filtered.xlsx` + HTML-отчёт с правками и журналом.

Что делает:
  1) читает csv/xlsx (кодировка, мойибаке, шапка по именам колонок, лист по объёму данных),
     убирает служебные строки `Column1…`, пустые строки и пустые хвостовые колонки;
  2) правит орфографию и лишние пробелы в «Комментарий» (без согласования, с записью в
     раздел «Внесённые правки»);
  3) накладывает оформление образца (ширины, таблица со стилем, тема, шрифт) — для любого входа;
  4) собирает HTML-отчёт: состав, ошибки в полях, рекомендации к разметке, пустые поля,
     внесённые правки, журнал.

Понимает выгрузки PTAF (15 колонок), OakShield (10) и канонический XLSX по ГОСТ Р 71207-2024
(9 колонок); незнакомые колонки (например `ID`) сохраняются на своих местах.

Вердикты, категории, правила, фрагменты кода и порядок строк не переписываются — это авторские
данные разметки. Нормализация категорий по ГОСТ Р 71207-2024 не выполняется (этап 2): поэтому
соответствие разметки словарю ГОСТ этим прогоном не подтверждается.

    python3 check_report.py <отчёт.xlsx|.csv> [--outdir <шара>/src-sast-check-report]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sastsrc_lib as L  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from openpyxl.styles import Alignment  # noqa: E402

# поля, без которых строка считается неразмеченной (идут в раздел «Пустые поля»)
REQUIRED_FIELDS = ("verdict", "detail")


def build(items, meta, journal, html_path: Path, changes=None, issues=None, markup=None):
    """HTML-отчёт: карточки статистики, состав по сканерам, пустые поля, правки, журнал."""
    def table(head, cols, data, cls=""):
        if not data:
            return "<p class='empty'>Раздел пуст.</p>"
        th = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
        body = []
        for num, i in enumerate(data, 1):
            tds = []
            for c in cols:
                key = {"№": "id", "строка": "row", "сканер": "scanner", "группа": "group",
                       "название": "title", "поле": "field", "значение": "value",
                       "что не так": "problem", "текущий комментарий": "current",
                       "предлагаемый вариант": "proposed",
                       "файл": "file", "вердикт": "verdict", "пусто": "current",
                       "что сделать": "proposed"}[c]
                v = num if c == "№" else (i.get(key, "") or "—")
                cellcls = "num" if c in ("№", "строка") else ""
                tds.append(f"<td class='{cellcls}'>{html.escape(str(v))}</td>")
            body.append("<tr>" + "".join(tds) + "</tr>")
        return (f"<div class='tablewrap'><table class='{cls}'><thead><tr>{th}</tr></thead>"
                f"<tbody>{''.join(body)}</tbody></table></div>")

    fills = [i for i in items if i["kind"] == "fill"]
    issues_list = issues or []
    markup_list = markup or []
    cards = [
        ("sec-composition", "строк в отчёте", meta["rows_in"]),
        ("sec-issues", "ошибок в полях", len(issues_list)),
        ("sec-markup", "рекомендаций к разметке", len(markup_list)),
        ("sec-fills", "пустых полей", len(fills)),
        ("sec-changes", "исправлено опечаток и формата", meta["typos"]),
    ]
    cards_html = "".join(f"<a class='card' href='#{a}'><div class='n'>{v}</div>"
                         f"<div class='l'>{html.escape(k)}</div></a>" for a, k, v in cards)
    scanners = meta.get("groups") or {}
    glabel = meta.get("group_label", "сканер")
    comp_body = "".join(f"<tr><td>{html.escape(str(k))}</td><td class='num'>{v}</td></tr>"
                        for k, v in sorted(scanners.items(), key=lambda x: (-x[1], str(x[0]))))
    composition_html = (f"<div class='tablewrap'><table><thead><tr><th>{html.escape(glabel)}</th><th>строк</th>"
                        f"</tr></thead><tbody>{comp_body}</tbody></table></div>")
    journal_html = "".join(f"<li>{html.escape(j)}</li>" for j in journal)
    cols_fill = ["№", "строка", "группа", "название", "файл", "пусто", "что сделать"]
    cols_issues = ["№", "строка", "поле", "значение", "что не так", "что сделать"]
    cols_markup = ["№", "строка", "группа", "название", "текущий комментарий", "что не так",
                   "предлагаемый вариант"]
    changes = changes or []
    if changes:
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in row) + "</tr>"
                       for row in changes)
        changes_html = ("<div class='tablewrap'><table><thead><tr><th>строка</th><th>поле</th>"
                        "<th>было</th><th>стало</th><th>основание</th></tr></thead>"
                        f"<tbody>{body}</tbody></table></div>")
    else:
        changes_html = "<p class='empty'>Правок нет.</p>"
    doc = f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Правки отчёта SAST {html.escape(meta['source_name'])}</title>
<style>
 :root {{ --ink:#1b1f24; --muted:#5b6570; --line:#d8dee4; --accent:#0b6bcb; }}
 * {{ box-sizing:border-box; }}
 body {{ margin:0; padding:32px 24px 64px; font:15px/1.5 -apple-system,"Segoe UI",Roboto,Arial,sans-serif;
        color:var(--ink); background:#fbfcfd; }}
 main {{ max-width:1180px; margin:0 auto; }}
 h1 {{ font-size:26px; margin:0 0 6px; }}
 h2 {{ font-size:19px; margin:34px 0 10px; padding-bottom:6px; border-bottom:1px solid var(--line); }}
 .meta {{ color:var(--muted); font-size:13px; margin-bottom:22px; }}
 .cards {{ display:flex; flex-wrap:wrap; gap:12px; }}
 .card {{ flex:1 1 170px; background:#fff; border:1px solid var(--line); border-radius:10px; padding:14px 16px; }}
 .card .n {{ font-size:24px; font-weight:700; }}
 .card .l {{ color:var(--muted); font-size:12.5px; margin-top:2px; }}
 a.card {{ text-decoration:none; color:inherit; display:block; }}
 a.card:hover {{ border-color:var(--accent); box-shadow:0 0 0 2px #dbe7f6; }}
 h2 {{ scroll-margin-top:12px; }}
 .tablewrap {{ overflow-x:auto; border:1px solid var(--line); border-radius:10px; background:#fff; }}
 table {{ width:100%; min-width:1080px; border-collapse:collapse; font-size:12.8px; }}
 th, td {{ border-bottom:1px solid var(--line); border-right:1px solid var(--line); padding:7px 9px;
        vertical-align:top; text-align:left; }}
 th {{ background:#f1f4f7; font-size:12px; text-transform:uppercase; letter-spacing:.02em;
       color:var(--muted); white-space:nowrap; }}
 td:nth-child(3) {{ min-width:130px; }}
 td:nth-child(4) {{ min-width:230px; overflow-wrap:anywhere; }}
 td:nth-child(5) {{ white-space:nowrap; }}
 tr:last-child td {{ border-bottom:none; }}
 th:last-child, td:last-child {{ border-right:none; }}
 td.num {{ text-align:right; color:var(--muted); width:52px; }}
 tr:nth-child(even) td {{ background:#fcfdfe; }}
 code {{ font:12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace; background:#f1f4f7;
         padding:1px 5px; border-radius:4px; }}
 .empty {{ color:var(--muted); font-style:italic; }}
 .note {{ background:#fff8ec; border:1px solid #f0d9b5; border-radius:10px; padding:12px 16px; }}
 ul.journal {{ columns:2; column-gap:28px; font-size:13px; color:var(--muted); padding-left:18px; }}
 @media print {{ body {{ background:#fff; padding:0; }} th {{ position:static; }}
   .card {{ break-inside:avoid; }} table {{ font-size:11.5px; }} }}
</style></head><body><main>
<h1>Правки отчёта SAST</h1>
<div class="meta">Файл: <code>{html.escape(meta['source'])}</code> · результат:
 <code>{html.escape(meta['filtered'])}</code> · сформировано {meta['ts']}<br>
 Вердикты, правила, фрагменты кода и порядок строк не изменялись; строки с критичностью ниже
 High в отчёт не включены (удалено: {meta.get('dropped_low', 0)}).</div>
<div class="cards">{cards_html}</div>
<h2 id="sec-composition">Состав отчёта</h2>
<p>Строки отчёта по {html.escape(glabel)} (значение одноимённой колонки).</p>
{composition_html}
<h2 id="sec-issues">Ошибки в полях</h2>
<p>Значения, не соответствующие формату поля: «Файл» должен быть путём, «Строка» — номером
строки, «Критичность» — известным уровнем. Значения не исправлены — их правит человек в исходном
отчёте. Строка с нераспознанной критичностью в отчёт включена: удаляются только строки с
известным уровнем ниже High.</p>
{table("Ошибки в полях", cols_issues, issues_list)}
<h2 id="sec-markup">Рекомендации к разметке</h2>
<p>«Комментарий» не читается как обоснование по уязвимости: набор символов вместо текста,
нечитаемые слова или отсутствие букв. Значение в отчёте не изменено — предлагаемый вариант
ниже это шаблон для ручного заполнения по вердикту и контексту находки.</p>
{table("Рекомендации к разметке", cols_markup, markup_list)}
<h2 id="sec-fills">Пустые поля</h2>
<p>Поля, пустые в исходном отчёте: без вердикта и комментария строка не считается
размеченной. Строка перечислена здесь один раз.</p>
{table("Пустые поля", cols_fill, fills)}
<h2 id="sec-changes">Внесённые правки</h2>
<p>Правки орфографии и формата в самом отчёте. Отдельного листа в документе нет: всё, что
изменено, перечислено здесь.</p>
{changes_html}
<h2 id="sec-journal">Журнал этапа</h2>
<div class="note"><ul class="journal">{journal_html}</ul></div>
</main></body></html>"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def neutralise_query_tables(wb):
    """Снять признак запроса у таблиц, сохранив сами таблицы (полосы, фильтры, ширины)."""
    touched = 0
    for ws in wb.worksheets:
        for table in ws.tables.values():
            if getattr(table, "tableType", None):
                touched += 1
            table.tableType = None
            for col in table.tableColumns:
                if getattr(col, "queryTableFieldId", None) is not None:
                    col.queryTableFieldId = None
        for name in list(getattr(ws.defined_names, "keys", lambda: [])()):
            if name.lower().startswith("externaldata"):
                del ws.defined_names[name]
    for name in list(getattr(wb.defined_names, "keys", lambda: [])()):
        if name.lower().startswith("externaldata"):
            del wb.defined_names[name]
    return touched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", nargs="?")
    ap.add_argument("--outdir", default=None, help="каталог результата (по умолчанию src-sast-check-report)")
    ap.add_argument("--template", default=None,
                    help="образец оформления (xlsx); по умолчанию каталог «пример» рядом с отчётом")
    ap.add_argument("--workdir", default=None,
                    help="где держать машиночитаемую спецификацию (по умолчанию ~/.cache/src-sast-check-report/work)")
    a = ap.parse_args()
    if not a.source:
        sys.exit("укажите отчёт: check_report.py <файл.xlsx|.csv>")

    src = Path(a.source).expanduser().resolve()
    outdir = Path(a.outdir).expanduser() if a.outdir else src.parent / "src-sast-check-report"
    outdir.mkdir(parents=True, exist_ok=True)
    filtered = outdir / f"{src.stem}_filtered.xlsx"
    html_out = outdir / f"{src.stem}_recommendations.html"

    wb, sheet, hnum, idx, rows = L.read_table(src)
    tpl = L.find_template(src, a.template)
    if wb is None:  # csv: собираем книгу в памяти, чтобы правки шли тем же путём
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Отчёт"
        sheet = "Отчёт"
        for _, r in rows:
            ws.append(["" if c is None else c for c in r])
        rows = [(i, [c.value for c in row]) for i, row in enumerate(ws.iter_rows(), 1)]

    external = neutralise_query_tables(wb)
    src_ws = wb[sheet]
    # лист-выгрузка CSV в одной колонке: переносим в чистую таблицу, исходный лист не входит
    hdr_cells = sum(1 for c in next(src_ws.iter_rows(min_row=hnum, max_row=hnum), []) if c.value not in (None, ""))
    if hdr_cells < 4 and (idx.get("detail") or 0) >= 1:
        from openpyxl import Workbook
        clean = Workbook()
        cws = clean.active
        cws.title = "Отчёт"
        for _, r in rows:
            cws.append(["" if c is None else c for c in r])
        wb, sheet = clean, "Отчёт"
        rows = [(i, [c.value for c in row]) for i, row in enumerate(cws.iter_rows(), 1)]

    ws = wb[sheet]
    # служебная строка `Column1 … ColumnN` над шапкой — в отчёт не попадает
    service = [n for n, r in rows if n < hnum
               and any(str(v or "").strip() for v in r)
               and all(not str(v or "").strip() or re.match(r"^column\s*\d+$", str(v).strip(), re.I)
                       for v in r)]
    if service:
        for n in sorted(service, reverse=True):
            ws.delete_rows(n, 1)
        hnum -= len(service)
        rows = [(r[0].row, [c.value for c in r]) for r in ws.iter_rows()]

    # пустые хвостовые колонки (шапка «…Файлы;;;;;») обрезаются справа по последней непустой
    header_row = [c.value for c in next(ws.iter_rows(min_row=hnum, max_row=hnum), [])]
    last_real = max((i for i, v in enumerate(header_row) if v not in (None, "") and str(v).strip()),
                    default=-1)
    if last_real >= 0 and ws.max_column > last_real + 1:
        ws.delete_cols(last_real + 2, ws.max_column - last_real - 1)
        rows = [(r[0].row, [c.value for c in r]) for r in ws.iter_rows()]

    missing = [f for f in L.FIELDS if f not in idx]
    data = [(n, r) for n, r in rows if n > hnum and any(str(c).strip() for c in r if c is not None)]
    empty = [n for n, r in rows if n > hnum and not any(str(c or "").strip() for c in r)]

    # --- фильтр по критичности: ниже High строка в итоговый отчёт не попадает;
    #     нераспознанное значение не удаляется молча — оно уходит в «Ошибки в полях»
    low_sev, unknown_sev = [], []
    if "severity" in idx:
        empty_set = set(empty)
        for n, r in data:
            if n in empty_set:
                continue
            raw = L.cell(r, idx, "severity")
            if not raw:
                continue  # пустая критичность: ни фильтра, ни ошибки поля
            rank = L.severity_rank(raw)
            if rank is None:
                unknown_sev.append((n, raw))
            elif rank < L.KEEP_FROM_RANK:
                low_sev.append((n, raw))
    dropped = sorted({int(n) for n in set(empty) | {n for n, _ in low_sev}}, reverse=True)
    for n in dropped:
        ws.delete_rows(n, 1)
    dropped_set = set(dropped)
    kept = [(n, r) for n, r in data if n not in dropped_set]

    by_scanner = Counter((L.cell(r, idx, "scanner") or "—") for _, r in kept)
    # состав по самому содержательному доступному признаку: компонент, затем сканер
    group_key = "component" if ("component" in idx and any(L.cell(r, idx, "component") for _, r in kept)) else "scanner"
    by_group = Counter((L.cell(r, idx, group_key) or "—") for _, r in kept)
    group_label = "компонент" if group_key == "component" else "сканер"
    shift = {int(n): int(n) - sum(1 for d in dropped if d < n) for n, _ in kept}

    # --- орфография и формат (только «Комментарий» — русский текст триажа)
    changes, typos = [], 0
    det_i = idx.get("detail")
    final_detail = {}
    for n, r in kept:
        if det_i is None:
            continue
        old = L.cell(r, idx, "detail")
        new, notes = L.fix_text(old)
        final_detail[n] = new
        if notes and new != old:
            c = ws.cell(row=shift[n], column=det_i + 1)
            c.value = new
            c.alignment = Alignment(wrap_text=True, vertical="top")
            typos += 1
            changes.append([shift[n], "Комментарий", old, new, "; ".join(notes)])

    # --- проверки «Файл» и «Строка»: выделяем как ошибку, но значение не меняем
    issues = []
    for n, r in kept:
        p = L.path_problem(L.cell(r, idx, "file"))
        if p:
            issues.append({"row": n, "field": "Файл", "value": L.cell(r, idx, "file"), "problem": p,
                           "proposed": "проверить путь в исходном отчёте"})
        q = L.line_problem(L.cell(r, idx, "line"))
        if q:
            issues.append({"row": n, "field": "Строка", "value": L.cell(r, idx, "line"), "problem": q,
                           "proposed": "указать номер строки цифрами"})
    kept_rows = {n for n, _ in kept}
    for n, raw in unknown_sev:
        if n in kept_rows:
            issues.append({"row": n, "field": "Критичность", "value": raw,
                           "problem": "значение не распознано — фильтр по критичности неприменим, строка оставлена",
                           "proposed": "уточнить уровень (Critical/High/Medium/Low) вручную"})
    issues.sort(key=lambda i: (i["row"], i["field"]))
    for num, item in enumerate(issues, 1):
        item["id"] = num

    # --- логичность «Комментария»: бред вместо обоснования — только рекомендация
    markup = []
    for n, r in kept:
        if det_i is None:
            continue
        cur = final_detail.get(n, L.cell(r, idx, "detail"))
        prob = L.comment_problem(cur)
        if not prob:
            continue
        markup.append({
            "id": len(markup) + 1, "row": n,
            "group": L.cell(r, idx, group_key) or "—",
            "title": L.cell(r, idx, "title") or "—",
            "current": cur, "problem": prob,
            "proposed": L.suggest_comment(L.cell(r, idx, "verdict"), L.cell(r, idx, "title"),
                                          L.cell(r, idx, "file"), L.cell(r, idx, "line"),
                                          L.cell(r, idx, group_key)),
        })

    # --- пустые поля
    required = [f for f in REQUIRED_FIELDS if f in idx]
    items = []
    for n, r in kept:
        for f in required:
            if not L.cell(r, idx, f):
                items.append({"id": len(items) + 1, "row": n,
                              "group": L.cell(r, idx, group_key) or "—",
                              "title": L.cell(r, idx, "title") or "—",
                              "file": L.cell(r, idx, "file") or "—",
                              "kind": "fill", "field": f,
                              "current": f, "proposed": "необходимо заполнить"})

    # лишних листов в документе быть не должно: в результате остаётся только сам отчёт.
    # Прочие листы исходной книги (выгрузка в одну колонку, «Полный отчёт») несут
    # неотфильтрованные строки — читатель принимает их за часть результата.
    for extra in [name for name in wb.sheetnames if name != sheet]:
        del wb[extra]

    # оформление — для любого входа: ширины по полям, таблица, закрепление, тема
    tpl_style = L.style_output(ws, hnum, tpl) if tpl else ""

    journal = [
        f"вход: {src.name}, лист «{sheet}», шапка в строке {hnum}, строк данных {len(data)}",
        f"поля отчёта: {', '.join(sorted(idx))}"
        + (f"; отсутствуют: {', '.join(missing)}" if missing else "; все известные поля есть"),
        f"удалены служебные строки Column над шапкой: {len(service)}",
        f"удалено пустых строк в диапазоне: {len(empty)} (в рекомендации не описываются)",
        f"удалено строк с критичностью ниже High: {len(low_sev)}"
        + (f" ({', '.join(sorted({str(raw) for _, raw in low_sev}))})" if low_sev else ""),
        f"нераспознанная критичность: {len(unknown_sev)} (строка оставлена, значение — в «Ошибках в полях»)",
        f"сняты внешние данные и служебные структуры: {external}",
        (f"оформление взято с образца {tpl.name}: таблица со стилем {tpl_style}, ширины колонок, "
         f"закрепление и шрифт — как в образце" if tpl else "образец оформления не найден: лист без оформления"),
        f"проверяю орфографию — правлено ячеек: {typos} (опечатки и формат)",
        f"проверяю «Файл» — значений не по формату пути: {sum(1 for i in issues if i['field'] == 'Файл')} (не правятся)",
        f"проверяю «Строка» — нечисловых значений: {sum(1 for i in issues if i['field'] == 'Строка')} (не правятся)",
        f"проверяю логичность «Комментария» — не читается как обоснование: {len(markup)} (вариант — в «Рекомендациях к разметке»)",
        f"вердикты, правила и фрагменты кода не изменялись: правки только орфография и формат",
        f"обязательные поля для проверки на пустоту: {', '.join(required) or 'нет (ни одно не распознано)'}",
        f"пустых полей: {sum(1 for i in items if i['kind'] == 'fill')}",
    ]

    wb.save(filtered)

    meta = {"groups": dict(by_group), "group_label": group_label, "source": str(src), "source_name": src.name,
            "filtered": str(filtered), "rows_in": len(data), "rows_out": len(kept),
            "dropped_low": len(low_sev), "unknown_severity": len(unknown_sev),
            "issues": len(issues), "markup": len(markup), "typos": typos,
            "ts": datetime.now().strftime("%d.%m.%Y %H:%M")}
    workdir = (Path(a.workdir).expanduser() if a.workdir
               else Path.home() / ".cache" / "src-sast-check-report" / "work")
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = workdir / f"{src.stem}.json"
    payload = {"source": str(src), "filtered": str(filtered), "meta": meta, "items": items,
               "issues": issues, "markup": markup, "journal": journal, "changes": changes,
               "sheet": sheet,
               "row_map": {str(n): shift[n] for n, _ in kept}}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    html_path = build(items, meta, journal, html_out, changes, issues, markup)
    print(json.dumps({"filtered": str(filtered), "html": str(html_path), "json": str(json_path),
                      "rows_in": len(data), "rows_out": len(kept), "dropped_low": len(low_sev),
                      "typos": typos, "issues": len(issues), "markup": len(markup),
                      "fills": sum(1 for i in items if i["kind"] == "fill")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
