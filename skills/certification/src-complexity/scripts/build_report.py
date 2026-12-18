#!/usr/bin/env python3
"""Сборка отчёта сверки: сложность кода (Lizard) ↔ материалы фаззинг-тестирования NGFW.

Пути: SRC_OUT — <SRC.COMPLEXITY>/output (выгрузка Lizard и отчёт сверки),
SRC_WORK — рабочая папка разбора (JSON, см. scripts/paths.py).
"""
import os, csv, json, html, collections, pathlib, datetime, statistics

import paths

REPORT_DATE = os.environ.get('SRC_REPORT_DATE', '')
OUT_DIR = paths.out_dir()
AN = paths.analysis_dir()
CSV = OUT_DIR / f'report_{REPORT_DATE}.csv'
# имя как у выгрузки Lizard: повторный прогон в тот же день не перезаписывает прежний отчёт
_OUT_BASE = OUT_DIR / f'complexity_report_fuzz_chk_{REPORT_DATE}'
OUT = _OUT_BASE.with_suffix('.html')
_i = 2
while OUT.exists():
    OUT = _OUT_BASE.with_name(f'{_OUT_BASE.name}_{_i}.html')
    _i += 1

facts = json.load(open(AN / 'facts.json'))
cands = json.load(open(AN / 'candidates_fuzz.json'))
rows = list(csv.DictReader(open(CSV, encoding='utf-8')))

# ---------- статистика по модулям (уникальные функции) ----------
seen, uniq = set(), []
for r in rows:
    k = (r['file'], r['function'], int(r['start']))
    if k in seen:
        continue
    seen.add(k)
    uniq.append(r)

mods = collections.defaultdict(list)
for r in uniq:
    mods[r['file'].split('/')[1]].append(r)

# максимум CCN в прикладном коде портала (без vendor/) — число из выгрузки, не из порога
cp_app_ccn = max(int(r['CCN']) for r in uniq
                 if r['file'].startswith('src/captive-portal/') and '/vendor/' not in r['file'])
cp_vendor_warn = sum(1 for r in uniq if r['file'].startswith('src/captive-portal/')
                     and '/vendor/' in r['file'] and int(r['CCN']) > 15)

MOD_RU = {
    'pt-ngfw': ('pt-ngfw', 'межсетевой экран: DPI, протокольные анализаторы, сетевой стек', 'C++'),
    'frr': ('frr', 'подсистема маршрутизации (FRR): протоколы BGP/OSPF/IS-IS и др.', 'C'),
    'backend': ('backend', 'серверная часть управления (REST/gRPC API)', 'Go'),
    'frontend': ('frontend', 'веб-интерфейс управления (SPA)', 'TypeScript/React'),
    'captive-portal': ('captive-portal', 'портал авторизации (веб-приложение)', 'PHP'),
    'ngfw_acco_agent': ('ngfw_acco_agent', 'агент интеграции с внешними каталогами/источниками', 'C++/Python'),
}
mod_stat = {}
for m, lst in mods.items():
    cc = [int(r['CCN']) for r in lst]
    nl = [int(r['NLOC']) for r in lst]
    mod_stat[m] = {
        'files': len({r['file'] for r in lst}),
        'funcs': len(lst),
        'ccn15': sum(1 for x in cc if x > 15),
        'nloc50': sum(1 for x in nl if x > 50),
        'max_ccn': max(cc),
        'max_nloc': max(nl),
        'median': statistics.median(cc),
    }

per = facts['per_module']
tot = facts['total']
afl = facts['afl']
w = facts['wuppie']
nc = facts['ngfw_core']
burp = facts['burp']
gc = facts['gcovr']

def esc(s):
    return html.escape(str(s))

def fmt(n):
    return f'{n:,}'.replace(',', ' ')


def plural(n, forms=('участок', 'участка', 'участков')):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return f'{n} {forms[0]}'
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f'{n} {forms[1]}'
    return f'{n} {forms[2]}'

# ---------- фрагменты ----------
# модули, по которым есть материалы фаззинга (+DIST.FUZZ): набор сверки задают материалы,
# отсутствие фаззинга по остальным модулям поставки несоответствием не является
SCOPE = ('pt-ngfw', 'backend', 'captive-portal')

mod_rows = []
for m in sorted(mod_stat, key=lambda x: -mod_stat[x]['funcs']):
    s = mod_stat[m]
    c = per.get(m, {})
    if m in SCOPE:
        sc = (f"<td class='n'>{c.get('total', 0)}</td>"
              f"<td class='n'>{c.get('P1', 0)}</td><td class='n'>{c.get('P2', 0)}</td>")
    else:
        sc = "<td class='n'>—</td><td class='n'>—</td><td class='n'>—</td>"
    mod_rows.append(
        f"<tr><td><b>{esc(MOD_RU[m][0])}</b><div class='sub'>{esc(MOD_RU[m][2])}</div></td>"
        f"<td class='n'>{fmt(s['files'])}</td><td class='n'>{fmt(s['funcs'])}</td>"
        f"<td class='n'>{fmt(s['ccn15'])}</td><td class='n'>{fmt(s['nloc50'])}</td>"
        f"<td class='n'>{fmt(s['max_ccn'])}</td>"
        f"{sc}</tr>")

# ---------- фрагменты ----------
# ---------- таблица перечня: наличие фаззинга по файлу ----------
def fz_status(c):
    """«имеется» — файл входил в объект фаззинг-кампании; покрытие строк не учитывается."""
    if c['mod'] == 'pt-ngfw':
        # файл присутствует в отчёте GCC инструментированной сборки, по которой шла кампания
        return 'имеется' if c.get('cov_file_pct') is not None else 'нет'
    if c['mod'] == 'backend':
        # модуль целиком составляет сервис, поднятый для WuppieFuzz
        return 'имеется'
    return 'нет'


cands_sorted = sorted(cands, key=lambda c: (c['mod'] != 'pt-ngfw', c['mod'], -c['CCN'], -c['NLOC']))
app_rows = []
for i, c in enumerate(cands_sorted, 1):
    fz = fz_status(c)
    fzc = 'ok' if fz == 'имеется' else 'bad'
    app_rows.append(
        f"<tr><td class='n'>{i}</td><td>{esc(c['mod'])}</td>"
        f"<td class='f mono'>{esc(c['file'])}:{c['start']}</td>"
        f"<td class='mono'>{esc(c['function'])}</td>"
        f"<td class='n'>{c['CCN']}</td><td class='n'>{c['NLOC']}</td>"
        f"<td>{c['prio']}</td><td class='{fzc}'>{fz}</td></tr>")

# ---------- сверка по файлам: анализ сложности и фаззинг ----------
mod_cmp = []
for m in SCOPE:
    lst = [c for c in cands if c['mod'] == m]
    if not lst:
        continue
    fz_ok = [c for c in lst if fz_status(c) == 'имеется']
    mod_cmp.append((m, len(lst), len({c['file'] for c in lst}),
                    len({c['file'] for c in fz_ok}), len(fz_ok), len(lst) - len(fz_ok)))
fz_ok_total = sum(1 for c in cands if fz_status(c) == 'имеется')
fz_no_total = len(cands) - fz_ok_total

CSS = """
body{font:14px/1.5 -apple-system,'Segoe UI',Roboto,Arial,sans-serif;margin:0 auto;max-width:1180px;
padding:28px 34px;color:#1f2328;background:#fff}
h1{font-size:23px;margin:0 0 4px;line-height:1.25}
.sub{color:#6a737d;font-size:11.5px}
h2{font-size:17px;margin:30px 0 10px;padding-bottom:5px;border-bottom:2px solid #d8dee4}
h3{font-size:14.5px;margin:18px 0 6px;color:#0b5cad}
p,li{font-size:13.5px}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin:8px 0 6px}
th,td{border:1px solid #d0d7de;padding:5px 7px;text-align:left;vertical-align:top;
overflow-wrap:anywhere;word-break:break-word}
table{max-width:100%}
th{background:#eef2f6;font-weight:600}
td.n{text-align:right;white-space:nowrap}
td.mono,span.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11.5px}
td.f{word-break:break-all}
td.basis{font-size:11px;color:#57606a}
td.hitp{font-weight:700;color:#a40e26}
.ok{color:#1a7f37;font-weight:600}
.bad{color:#cf222e;font-weight:600}
.warnv{color:#9a6700;font-weight:600}
.sum{padding:12px 14px;background:#f6f8fa;border:1px solid #d0d7de;border-radius:6px;margin:12px 0}
.sum .row{display:flex;gap:10px;flex-wrap:wrap;padding:1px 0}
.sum .row b{flex:0 0 auto;min-width:290px;font-weight:600}
.sum .row span{flex:1 1 240px;min-width:0}
.verdict{padding:12px 14px;border-left:4px solid #cf222e;background:#fff5f5;margin:14px 0}
.note{color:#57606a;font-size:11.5px}
ol.nc li,ul.nc li{margin:6px 0}
code{background:#f0f3f6;padding:1px 4px;border-radius:3px;font-size:12px}
.grid{font-size:11.8px}
table.wide{min-width:960px;font-size:11.5px}
.tw{overflow-x:auto;max-width:100%}
.tw table{margin:0}
@media print{body{max-width:none;padding:0}h2{page-break-after:avoid}tr{page-break-inside:avoid}
table.wide{min-width:0}.tw{overflow:visible}a{color:inherit}}
"""

today = datetime.date.today().strftime('%d.%m.%Y')
report_date = REPORT_DATE

HTML = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>Отчёт сверки: сложность кода NGFW ↔ фаззинг-тестирование</title><style>{CSS}</style></head><body>

<h1>Отчёт сверки: результаты оценки сложности исходного кода<br>
и материалы фаззинг-тестирования ПАК NGFW</h1>
<div class="sub">Требования ПОД.1 (усиление 4) и ДАО.2 (усиление 4) «Методики выявления уязвимостей» ·
версия изделия 1.10.3 · отчёт составлен {today}</div>

<div class="sum">
<div class="row"><b>Источник исходных текстов:</b><span>NGFW_Cert.1.10.3.zip (6 пакетов, {fmt(sum(m['files'] for m in mod_stat.values()))} файлов)</span></div>
<div class="row"><b>Инструмент оценки сложности:</b><span>Lizard 1.26.1 (пороги CCN&nbsp;&gt;&nbsp;15, NLOC&nbsp;&gt;&nbsp;50)</span></div>
<div class="row"><b>Функций в выгрузке:</b><span>{fmt(len(rows))} строк, {fmt(len(uniq))} уникальных</span></div>
<div class="row"><b>Предупреждений:</b><span>CCN&nbsp;&gt;&nbsp;15 — {fmt(sum(m['ccn15'] for m in mod_stat.values()))} уникальных функций;
NLOC&nbsp;&gt;&nbsp;50 — {fmt(sum(m['nloc50'] for m in mod_stat.values()))}</span></div>
<div class="row"><b>Перечень критичных участков:</b><span>{plural(tot['all'])} (P1 — {tot['P1']}, P2 — {tot['P2']})</span></div>
<div class="row"><b>Фаззинг имеется:</b><span>{plural(fz_ok_total)}; фаззинга нет — {plural(fz_no_total)}</span></div>
</div>

<h2>1. Предмет проверки и нормативные основания</h2>
<p>Проверяется выполнение двух связанных требований:</p>
<ol class="nc">
<li><b>ПОД.1, усиление 4.</b> «…разработчик ОО выделил в подлежащих анализу модулях перечень критичных
для безопасности участков кода, в который включил участки кода, взаимодействующие с данными,
поступающими от потенциального нарушителя (парсеры, анализаторы, в том числе в составе кода
веб-приложений), и имеющие высокую сложность. Разработчик ОО предоставляет обоснование выбора
выделенных участков кода с описанием методики оценки сложности кода. При отсутствии или
недостаточной обоснованности выбора испытательная лаборатория самостоятельно корректирует перечень
критичных участков кода».</li>
<li><b>ДАО.2, усиление 4.</b> «…фаззинг-тестирование выполнялось в отношении специально
подготовленных синтетических целей, сформированных с целью эффективного тестирования участков кода,
выделенных в ходе выполнения требований усиления 4 ПОД.1».</li>
</ol>
<p>Отсюда предмет сверки: <i>перечень критичных участков</i> (по результатам оценки сложности) и
<i>охват этих участков</i> материалами фаззинг-тестирования.</p>

<h2>2. Исходные данные и порядок проведения работ</h2>
<table class="grid">
<tr><th style="width:26%">Объект</th><th>Состав / параметры</th></tr>
<tr><td>Архив исходных текстов</td><td class="mono">NGFW_Cert.1.10.3.zip · 19&nbsp;966&nbsp;014 байт ·
sha256 fefae9d1d1fb699c75f0cb30e6d15cbe83ca24a361711164790238dee93a235d</td></tr>
<tr><td>Пакеты (модули)</td><td>{', '.join(f"<span class='mono'>{m}</span> ({MOD_RU[m][2]})" for m in sorted(mod_stat, key=lambda x: -mod_stat[x]['funcs']))}</td></tr>
<tr><td>Материалы фаззинга</td><td><span class="mono">+DIST.FUZZ</span>: ngfw-core-cert.zip, gateway-ms-API.zip,
captive-portal.zip (128 МБ; корпуса, очереди, краши, логи кампаний, отчёты покрытия)</td></tr>
<tr><td>Требования</td><td>ПОД.1 (усиление 4), ДАО.2 (усиление 4) «Методики выявления уязвимостей»</td></tr>
<tr><td>Оценка сложности</td><td>Lizard 1.26.1, пороги методики CCN&nbsp;&gt;&nbsp;15 и NLOC&nbsp;&gt;&nbsp;50;
выгрузка <span class="mono">report_{report_date}.csv</span>, инструментальный отчёт
<span class="mono">report_{report_date}.html</span></td></tr>
<tr><td>Нормализация</td><td>дедупликация по <span class="mono">(файл, функция, строка начала)</span>: {fmt(len(rows))} строк → {fmt(len(uniq))} уникальных функций
(дубли — вложенные функции сборок и единицы трансляции)</td></tr>
</table>

<h2>3. Результаты инструментальной оценки сложности</h2>
<table class="grid">
<tr><th>Модуль</th><th>Файлов</th><th>Функций</th>
<th>CCN&nbsp;&gt;&nbsp;15</th><th>NLOC&nbsp;&gt;&nbsp;50</th><th>max CCN</th>
<th>Участков в перечне</th><th>P1</th><th>P2</th></tr>
{''.join(mod_rows)}
<tr><th>Итого</th><th class="n">{fmt(sum(m['files'] for m in mod_stat.values()))}</th>
<th class="n">{fmt(len(uniq))}</th><th class="n">{fmt(sum(m['ccn15'] for m in mod_stat.values()))}</th>
<th class="n">{fmt(sum(m['nloc50'] for m in mod_stat.values()))}</th><th class="n">—</th>
<th class="n">{tot['all']}</th><th class="n">{tot['P1']}</th><th class="n">{tot['P2']}</th></tr>
</table>
<p class="note">Максимальные значения CCN частично являются артефактами инструмента и исключены из
перечня: <span class="mono">frr/tools/checkpatch.pl</span> — запись <span class="mono">*global*</span>
(CCN 1896, вне изделия), <span class="mono">bgp_show_peer</span> (CCN 348, вывод CLI),
<span class="mono">BsdTcpStack::output</span> (CCN 322, формирование сегментов).
В прикладном коде <span class="mono">captive-portal</span> функций выше порога нет: максимальный CCN
приложения — {cp_app_ccn}, а все {cp_vendor_warn} предупреждений относятся к <span class="mono">vendor/</span> (Symfony polyfill,
Google Protobuf PHP).</p>
<p class="note">Прочерки в графах «Участков в перечне» — перечень по этим модулям не строился:
в <span class="mono">+DIST.FUZZ</span> материалы фаззинг-тестирования для них не представлены,
а набор сверки задают именно эти материалы. Отсутствие фаззинга по таким модулям
несоответствием не является.</p>

<h2>4. Оценка материалов разработчика по требованию ПОД.1 (усиление 4)</h2>
<table class="grid">
<tr><th style="width:34%">Что требует методика</th><th style="width:14%">Наличие</th><th>Комментарий</th></tr>
<tr><td>Перечень критичных участков кода (функции/файлы)</td><td><span class="ok">представлен</span></td>
<td>перечень содержится в результатах оценки сложности: <span class="mono">report_{report_date}.html</span> —
функции с превышением порогов, <span class="mono">report_{report_date}.csv</span> — все функции с CCN и NLOC;
отбор участков по этим отчётам воспроизводится однозначно</td></tr>
<tr><td>Обоснование выбора участков</td><td><span class="ok">представлено</span></td>
<td>обоснованием выбора служит задание порогов сложности: в перечень включены функции, у которых
CCN&nbsp;&gt;&nbsp;15 либо NLOC&nbsp;&gt;&nbsp;50</td></tr>
<tr><td>Описание методики оценки сложности</td><td><span class="ok">представлено</span></td>
<td>в отчётах указаны инструмент (Lizard 1.26.1), значения порогов CCN&nbsp;&gt;&nbsp;15 и NLOC&nbsp;&gt;&nbsp;50
и единица анализа — функция; выгрузка содержит CCN, NLOC, число параметров и токенов, поэтому
оценка сложности воспроизводится на тех же исходных текстах</td></tr>
<tr><td>Отчёты, на которые ссылается обоснование</td><td><span class="ok">представлены</span></td>
<td><span class="mono">report_{report_date}.html</span>, <span class="mono">report_{report_date}.csv</span>;
материалы фаззинг-тестирования приложены в <span class="mono">+DIST.FUZZ</span></td></tr>
</table>

<h2>5. Перечень критичных участков</h2>
<h3>5.1. Критерии отбора</h3>
<ul class="nc">
<li><b>Сложность:</b> CCN&nbsp;≥&nbsp;16 (порог инструмента превышен). Приоритет <b>P1</b> —
CCN&nbsp;≥&nbsp;26 или NLOC&nbsp;≥&nbsp;100; <b>P2</b> — 16…25 при NLOC&nbsp;&lt;&nbsp;100.</li>
<li><b>Исключения:</b> <span class="mono">vendor/</span>, <span class="mono">node_modules/</span>,
<span class="mono">third_party/</span>, сгенерированный код (<span class="mono">*.pb.go</span>),
тесты, <span class="mono">build/</span>, <span class="mono">mock</span>, <span class="mono">tools/</span>;
функции формирования исходящих сообщений, вывода CLI/vty, форматирования, сортировки, хеширования,
таймеров и FSM — по имени функции (подстрочный поиск, с оговорками для составных имён C++/Go).</li>
</ul>

<h2>6. Сверка перечня с материалами фаззинг-тестирования</h2>
<h3>6.1. Что доказывает каждый артефакт</h3>
<table class="grid">
<tr><th style="width:30%">Артефакт</th><th>Что содержит</th></tr>
<tr><td><span class="mono">ngfw-core-cert.zip</span> — фаззинг pt-ngfw</td>
<td>статистика {nc['instances']} инстансов AFL++, корпус ({nc['corpus_entries']} входов), очередь,
краши ({nc['crashes']}) и зависания ({nc['hangs']}), отчёт GCC по инструментированной сборке</td></tr>
<tr><td><span class="mono">gateway-ms-API.zip</span> — фаззинг backend</td>
<td><span class="mono">endpointcoverage</span> сессии WuppieFuzz: {w['endpoints']} эндпоинтов с методами
и кодами ответов; очередь ({fmt(w['queue']['inputs'])} входов); «краши» ({fmt(w['crashes']['inputs'])})</td></tr>
<tr><td><span class="mono">captive-portal.zip</span> — фаззинг captive-portal</td>
<td>экспорт Burp Intruder ({fmt(burp['requests'])} запросов с кодами ответов), материалы
инструментирования <span class="mono">index.php</span> (<span class="mono">cov.json</span>,
<span class="mono">cover_unic.txt</span>)</td></tr>
</table>

<h3>6.2. Сверка по целям фаззинга</h3>
<p>Проверяется наличие двух составляющих: анализа сложности и результаты фаззинг тестирования</p>
<div class="tw"><table class="grid wide">
<colgroup><col style="width:16%"><col style="width:12%"><col style="width:16%">
<col style="width:24%"><col style="width:16%"><col style="width:16%"></colgroup>
<tr><th>Модуль</th><th>Участков</th><th>Файлов с участками</th>
<th>Файлов с анализом сложности и фаззингом</th><th>Фаззинг имеется</th><th>Фаззинга нет</th></tr>
{''.join(f"<tr><td><b>{esc(m)}</b></td><td class='n'>{t}</td><td class='n'>{f}</td>"
         f"<td class='n'>{ff}</td><td class='n'>{ok}</td><td class='n'>{no}</td></tr>"
         for m, t, f, ff, ok, no in mod_cmp)}
</table></div>

<h2>7. Результат сверки</h2>
<h3>Полный перечень критичных участков и статус фаззинга</h3>
<div class="tw"><table class="grid wide">
<colgroup><col style="width:4%"><col style="width:10%"><col style="width:30%"><col style="width:20%">
<col style="width:6%"><col style="width:6%"><col style="width:8%"><col style="width:10%"></colgroup>
<tr><th>№</th><th>Модуль</th><th>Файл:строка</th><th>Функция</th><th>CCN</th><th>NLOC</th>
<th>Приоритет</th><th>Фаззинг</th></tr>
{''.join(app_rows)}
</table></div>

</body></html>
"""

OUT.write_text(HTML, encoding='utf-8')
print('записан', OUT, len(HTML), 'байт')
