#!/usr/bin/env python3
"""HTML-сводка покрытия из CSV: без class-файлов и без JaCoCo XML.

Источник — две CSV, которые уже лежат в комплекте:
  <BASE>/summary.csv          — цель, затронутых_классов, инструкций_seeds,
                                инструкций_final, всего_инструкций,
                                процент_seeds, процент_final
  <BASE>/<цель>/classes.csv   — класс, инструкций_покрыто_seeds,
                                инструкций_покрыто_final, инструкций_всего,
                                процент_seeds, процент_final,
                                ветвей_покрыто_final, ветвей_всего

Пишет <BASE>/html/index.html и <BASE>/html/<цель>.html: карточки сводки, таблица классов
с сортировкой и фильтром, разбивка по пакетам. Полный JaCoCo HTML не заменяет (ему нужны
class-файлы зависимостей, и он весит сотни мегабайт), но читается за минуту и сходится
с CSV: после сборки проценты и суммы по каждой цели сверяются с summary.csv, расхождение
даёт код 1.

usage: coverage-html-from-csv.py BASE [--out DIR] [--labels labels.tsv]
  labels.tsv — строки «каталог_цели<TAB>Заголовок» для человекочитаемых имён.
"""
import argparse
import csv
import html
import os
import sys
from collections import OrderedDict

CSS = """<style>
:root{--ink:#1a1f2e;--muted:#5b6478;--line:#d8dde8;--panel:#f5f7fb;--accent:#1f4b8e;
--ok:#0d6b4f;--warn:#8a4b00;--bad:#a11616;--code:#f3f5f9}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);font:14px/1.55 -apple-system,"Segoe UI",Roboto,Arial,sans-serif}
.page{max-width:1100px;margin:0 auto;padding:36px 28px 70px}
header.doc{border-bottom:3px solid var(--accent);padding-bottom:14px;margin-bottom:20px}
.kicker{letter-spacing:.08em;text-transform:uppercase;font-size:11px;color:var(--muted);font-weight:600}
h1{font-size:23px;margin:8px 0 6px}
h2{font-size:17px;margin:26px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}
p{margin:8px 0}
a{color:var(--accent)}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:12.5px}
th,td{border:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}
th{background:var(--panel);font-weight:600;cursor:pointer;user-select:none;white-space:nowrap}
th.num,td.num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
tbody tr:nth-child(even){background:#fbfcfe}
tbody tr:hover{background:#eef3fb}
code{background:var(--code);padding:1px 4px;border-radius:3px;font-size:12px}
.muted{color:var(--muted)}
.bar{display:inline-block;width:64px;height:7px;background:#e6eaf2;border-radius:4px;vertical-align:middle;margin-right:6px;overflow:hidden}
.bar>i{display:block;height:100%;background:var(--accent)}
.bar.ok>i{background:var(--ok)}.bar.warn>i{background:var(--warn)}.bar.bad>i{background:var(--bad)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin:14px 0}
.card{border:1px solid var(--line);border-radius:6px;padding:10px 12px;background:var(--panel)}
.card b{display:block;font-size:19px;margin-top:2px}
.card span{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.tools{display:flex;gap:10px;align-items:center;margin:12px 0}
.tools input[type=text]{flex:0 0 320px;padding:6px 9px;border:1px solid var(--line);border-radius:5px;font:inherit}
.tools label{font-size:12.5px;color:var(--muted)}
footer{margin-top:34px;padding-top:12px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}
</style>"""

JS = """<script>
function sortTable(t,i,numeric){
  var tb=t.tBodies[0],rows=[].slice.call(tb.rows),dir=t.dataset['d'+i]==='asc'?'desc':'asc';
  t.dataset['d'+i]=dir;
  rows.sort(function(a,b){
    var x=a.cells[i].dataset.v||a.cells[i].textContent,y=b.cells[i].dataset.v||b.cells[i].textContent;
    if(numeric){x=parseFloat(x)||0;y=parseFloat(y)||0;return dir==='asc'?x-y:y-x}
    return dir==='asc'?x.localeCompare(y,'ru'):y.localeCompare(x,'ru');
  });
  rows.forEach(function(r){tb.appendChild(r)});
}
function filterRows(input,tableId,grownOnly){
  var q=input.value.toLowerCase(),tb=document.getElementById(tableId).tBodies[0];
  [].forEach.call(tb.rows,function(r){
    var ok=r.textContent.toLowerCase().indexOf(q)>=0;
    if(ok&&grownOnly&&r.dataset.grown!=='1')ok=false;
    r.style.display=ok?'':'none';
  });
}
</script>"""


def fmt(n):
    return f"{n:,}".replace(",", "\u00a0")


def bar(pct):
    cls = "ok" if pct >= 75 else ("warn" if pct >= 50 else "bad")
    w = max(0.0, min(100.0, pct))
    return '<span class="bar %s"><i style="width:%.0f%%"></i></span>' % (cls, w)


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def package_of(cls):
    return cls.rsplit("/", 1)[0] if "/" in cls else "(default)"


def short_name(cls):
    return cls.rsplit("/", 1)[-1]


def page(title, body):
    return (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title>{CSS}</head><body><div class="page">{body}'
            f'<footer>Источник данных — <code>classes.csv</code> целей; числа совпадают с CSV '
            f'и с разделом покрытия отчёта.</footer></div>{JS}</body></html>')


def target_page(target, title, rows):
    total_ins = sum(int(r["инструкций_всего"]) for r in rows)
    ins_s = sum(int(r["инструкций_покрыто_seeds"]) for r in rows)
    ins_f = sum(int(r["инструкций_покрыто_final"]) for r in rows)
    br_c = sum(int(r["ветвей_покрыто_final"]) for r in rows)
    br_t = sum(int(r["ветвей_всего"]) for r in rows)
    ps = 100.0 * ins_s / total_ins if total_ins else 0.0
    pf = 100.0 * ins_f / total_ins if total_ins else 0.0

    pk = OrderedDict()
    for r in rows:
        p = package_of(r["класс"])
        a = pk.setdefault(p, [0, 0, 0, 0])
        a[0] += 1
        a[1] += int(r["инструкций_покрыто_final"])
        a[2] += int(r["инструкций_всего"])
        a[3] += int(r["ветвей_всего"])
    pkg_rows = "".join(
        '<tr><td><code>%s</code></td><td class="num">%d</td><td class="num">%d</td>'
        '<td class="num">%d</td><td class="num">%s%.1f %%</td><td class="num">%d</td></tr>'
        % (html.escape(p), a[0], a[1], a[2], bar(100.0 * a[1] / a[2] if a[2] else 0),
           100.0 * a[1] / a[2] if a[2] else 0, a[3])
        for p, a in sorted(pk.items(), key=lambda kv: -(kv[1][1] / kv[1][2] if kv[1][2] else 0)))

    body = [f'<header class="doc"><div class="kicker">Покрытие по затронутым классам</div>'
            f'<h1>{html.escape(title)}</h1>'
            f'<p class="muted">Цель <code>{html.escape(target)}</code>. Затронутые классы — те, '
            f'что исполнялись на коллекции; счёт по инструкциям и ветвям.</p></header>']
    body.append('<div class="cards">'
                f'<div class="card"><span>Классов</span><b>{len(rows)}</b></div>'
                f'<div class="card"><span>Инструкций покрыто, старт</span><b>{fmt(ins_s)}</b></div>'
                f'<div class="card"><span>Инструкций покрыто, финал</span><b>{fmt(ins_f)}</b></div>'
                f'<div class="card"><span>Всего инструкций</span><b>{fmt(total_ins)}</b></div>'
                f'<div class="card"><span>Покрытие, старт → финал</span><b>{ps:.1f} → {pf:.1f} %</b></div>'
                f'<div class="card"><span>Ветвей покрыто</span><b>{fmt(br_c)} / {fmt(br_t)}</b></div>'
                '</div>')

    body.append('<div class="tools"><input type="text" id="q" '
                'placeholder="фильтр по имени класса или пакета" '
                "oninput=\"filterRows(this,'cls',document.getElementById('g').checked)\">"
                '<label><input type="checkbox" id="g" '
                "onchange=\"filterRows(document.getElementById('q'),'cls',this.checked)\"> "
                'только выросшие</label></div>')

    trs = []
    for r in rows:
        cls = r["класс"]
        s = int(r["инструкций_покрыто_seeds"])
        f_ = int(r["инструкций_покрыто_final"])
        tot = int(r["инструкций_всего"])
        p_s = float(r["процент_seeds"])
        p_f = float(r["процент_final"])
        bc = int(r["ветвей_покрыто_final"])
        bt = int(r["ветвей_всего"])
        pb = 100.0 * bc / bt if bt else 0.0
        grown = "1" if f_ > s else "0"
        delta = p_f - p_s
        sign = "+" if delta >= 0 else ""
        trs.append(
            f'<tr data-grown="{grown}"><td><code>{html.escape(short_name(cls))}</code>'
            f'<br><span class="muted">{html.escape(package_of(cls))}</span></td>'
            f'<td class="num" data-v="{s}">{s}</td><td class="num" data-v="{f_}">{f_}</td>'
            f'<td class="num">{tot}</td>'
            f'<td class="num" data-v="{p_s}">{p_s:.1f}</td>'
            f'<td class="num" data-v="{p_f}">{bar(p_f)}{p_f:.1f}</td>'
            f'<td class="num" data-v="{delta}">{sign}{delta:.1f}</td>'
            f'<td class="num">{bc} / {bt}</td><td class="num">{pb:.0f} %</td></tr>')

    body.append('<h2>Классы</h2><table id="cls"><thead><tr>'
                '<th onclick="sortTable(this.parentNode.parentNode,0,false)">Класс</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,1,true)">Инстр. старт</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,2,true)">Инстр. финал</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,3,true)">Всего</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,4,true)">% старт</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,5,true)">% финал</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,6,true)">Δ п.п.</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,7,true)">Ветви</th>'
                '<th class="num" onclick="sortTable(this.parentNode.parentNode,8,true)">% ветвей</th>'
                f'</tr></thead><tbody>{"".join(trs)}</tbody></table>')

    body.append('<h2>Пакеты</h2><table><thead><tr><th>Пакет</th><th class="num">Классов</th>'
                '<th class="num">Инстр. покрыто</th><th class="num">Инстр. всего</th>'
                '<th class="num">Покрытие</th><th class="num">Ветвей всего</th></tr></thead>'
                f'<tbody>{pkg_rows}</tbody></table>')
    body.append('<p><a href="index.html">← сводка по всем целям</a> · '
                f'<a href="../{target}/classes.csv">classes.csv</a></p>')
    return page(f"Покрытие: {target}", "".join(body))


def index_page(summary, labels):
    rows = []
    for r in summary:
        t = r["цель"]
        n = int(r["затронутых_классов"])
        s = int(r["инструкций_seeds"])
        f_ = int(r["инструкций_final"])
        tot = int(r["всего_инструкций"])
        ps = float(r["процент_seeds"])
        pf = float(r["процент_final"])
        rows.append(
            f'<tr><td><a href="{t}.html">{html.escape(labels.get(t, t))}</a></td>'
            f'<td class="num">{n}</td><td class="num">{fmt(s)}</td><td class="num">{fmt(f_)}</td>'
            f'<td class="num">{fmt(tot)}</td><td class="num">{ps:.1f}</td>'
            f'<td class="num">{bar(pf)}{pf:.1f}</td><td class="num">+{pf-ps:.1f}</td></tr>')
    body = ('<header class="doc"><div class="kicker">Покрытие по затронутым классам</div>'
            '<h1>Сводка покрытия по целям</h1>'
            '<p class="muted">Старт кампании (коллекции) → финал кампании. Разбивка по классам '
            'и пакетам — по ссылке в строке цели.</p></header>'
            '<table><thead><tr><th>Цель</th><th class="num">Классов</th>'
            '<th class="num">Инстр. старт</th><th class="num">Инстр. финал</th>'
            '<th class="num">Инстр. всего</th><th class="num">% старт</th>'
            '<th class="num">% финал</th><th class="num">Δ п.п.</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
            '<p><a href="summary.csv">summary.csv</a> — те же числа в CSV.</p>')
    return page("Покрытие по целям", body)


def main():
    ap = argparse.ArgumentParser(description="HTML-сводка покрытия из CSV")
    ap.add_argument("base", help="каталог с summary.csv и <цель>/classes.csv")
    ap.add_argument("--out", default=None, help="каталог для HTML (по умолчанию <base>/html)")
    ap.add_argument("--labels", default=None, help="TSV: каталог_цели<TAB>Заголовок")
    args = ap.parse_args()

    labels = {}
    if args.labels:
        with open(args.labels, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2:
                    labels[parts[0]] = parts[1]

    out = args.out or os.path.join(args.base, "html")
    os.makedirs(out, exist_ok=True)
    summary = read_csv(os.path.join(args.base, "summary.csv"))

    mismatches = 0
    for r in summary:
        t = r["цель"]
        rows = read_csv(os.path.join(args.base, t, "classes.csv"))
        with open(os.path.join(out, f"{t}.html"), "w", encoding="utf-8") as f:
            f.write(target_page(t, labels.get(t, t), rows))

        total_ins = sum(int(x["инструкций_всего"]) for x in rows)
        ins_s = sum(int(x["инструкций_покрыто_seeds"]) for x in rows)
        ins_f = sum(int(x["инструкций_покрыто_final"]) for x in rows)
        got = (len(rows), ins_s, ins_f, total_ins,
               "%.1f" % (100.0 * ins_s / total_ins) if total_ins else "0.0",
               "%.1f" % (100.0 * ins_f / total_ins) if total_ins else "0.0")
        exp = (int(r["затронутых_классов"]), int(r["инструкций_seeds"]),
               int(r["инструкций_final"]), int(r["всего_инструкций"]),
               r["процент_seeds"], r["процент_final"])
        ok = got == exp
        mismatches += 0 if ok else 1
        tail = "OK" if ok else "РАСХОЖДЕНИЕ с summary.csv: " + str(exp)
        print(f"{t:28} классов {got[0]:4}  {got[4]} -> {got[5]} %  {tail}")

    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_page(summary, labels))
    print(f"готово: {out} (страниц {len(summary) + 1})")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
