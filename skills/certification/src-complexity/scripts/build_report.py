#!/usr/bin/env python3
"""Сборка отчёта сверки: сложность кода (Lizard) ↔ материалы фаззинг-тестирования.

Пути: SRC_OUT — <SRC.COMPLEXITY>/output (выгрузка Lizard и отчёт сверки),
SRC_WORK — рабочая папка разбора (JSON, см. scripts/paths.py),
SRC_INPUT — <SRC.COMPLEXITY>/input (исходные тексты и +DIST.FUZZ),
SRC_MODULES — модули набора сверки через запятую (по умолчанию — модули из facts.json),
SRC_CCN / SRC_NLOC — пороги Lizard (15 / 50), SRC_P1_CCN / SRC_P1_NLOC — граница P1 (26 / 100),
SRC_PRODUCT / SRC_VERSION — наименование и версия изделия (по умолчанию из имени исходного архива).

Тексты вердиктов и таблицу MOD_RU правят под изделие; все числа берутся из выгрузки Lizard
и facts.json, а имя/размер/sha256 исходного архива — с диска.
"""
import os, csv, json, html, re, hashlib, collections, pathlib, datetime, statistics

import paths

REPORT_DATE = os.environ.get('SRC_REPORT_DATE', '')
OUT_DIR = paths.out_dir()
AN = paths.analysis_dir()
INPUT_DIR = pathlib.Path(os.environ.get('SRC_INPUT', str(OUT_DIR.parent / 'input')))
CSV = OUT_DIR / f'report_{REPORT_DATE}.csv'
# имя как у выгрузки Lizard: повторный прогон в тот же день не перезаписывает прежний отчёт
_OUT_BASE = OUT_DIR / f'complexity_report_fuzz_chk_{REPORT_DATE}'
OUT = _OUT_BASE.with_suffix('.html')
_i = 2
while OUT.exists():
    OUT = _OUT_BASE.with_name(f'{_OUT_BASE.name}_{_i}.html')
    _i += 1

CCN_TH = int(os.environ.get('SRC_CCN', 15))
NLOC_TH = int(os.environ.get('SRC_NLOC', 50))
P1_CCN = int(os.environ.get('SRC_P1_CCN', 26))
P1_NLOC = int(os.environ.get('SRC_P1_NLOC', 100))


def need(p, hint=''):
    if not p.exists():
        raise SystemExit(f'[x] нет {p} — {hint or "сначала выполните предыдущий шаг разбора"}')
    return p


facts = json.load(open(need(AN / 'facts.json', 'сначала scripts/parse_artifacts.py, select.py, evidence.py')))
cands = json.load(open(need(AN / 'candidates_fuzz.json', 'сначала scripts/evidence.py')))
with open(need(CSV, 'сначала scripts/run_scan.sh (выгрузка Lizard)'), encoding='utf-8') as f:
    rows = list(csv.DictReader(f))

# ---------- статистика по модулям (уникальные функции) ----------
seen, uniq = set(), []
for r in rows:
    k = (r['file'], r['function'], int(r['start']))
    if k in seen:
        continue
    seen.add(k)
    uniq.append(r)


def mod_of(path):
    parts = path.split('/')
    if len(parts) > 2 and parts[0] == 'src':
        return parts[1]
    return parts[0] if len(parts) > 1 else '?'


mods = collections.defaultdict(list)
for r in uniq:
    mods[mod_of(r['file'])].append(r)

# максимум CCN в прикладном коде портала (без vendor/) — число из выгрузки, не из порога
cp_rows = [r for r in uniq if r['file'].startswith('src/captive-portal/')]
cp_app_rows = [r for r in cp_rows if '/vendor/' not in r['file']]
cp_app_ccn = max((int(r['CCN']) for r in cp_app_rows), default=None)
cp_vendor_warn = sum(1 for r in cp_rows if '/vendor/' in r['file'] and int(r['CCN']) > CCN_TH)

MOD_RU = {
    'pt-ngfw': ('pt-ngfw', 'межсетевой экран: DPI, протокольные анализаторы, сетевой стек', 'C++'),
    'frr': ('frr', 'подсистема маршрутизации (FRR): протоколы BGP/OSPF/IS-IS и др.', 'C'),
    'backend': ('backend', 'серверная часть управления (REST/gRPC API)', 'Go'),
    'frontend': ('frontend', 'веб-интерфейс управления (SPA)', 'TypeScript/React'),
    'captive-portal': ('captive-portal', 'портал авторизации (веб-приложение)', 'PHP'),
    'ngfw_acco_agent': ('ngfw_acco_agent', 'агент интеграции с внешними каталогами/источниками', 'C++/Python'),
}


def mod_info(m):
    return MOD_RU.get(m, (m, 'модуль изделия', '—'))


mod_stat = {}
for m, lst in mods.items():
    cc = [int(r['CCN']) for r in lst]
    nl = [int(r['NLOC']) for r in lst]
    mod_stat[m] = {
        'files': len({r['file'] for r in lst}),
        'funcs': len(lst),
        'ccn_th': sum(1 for x in cc if x > CCN_TH),
        'nloc_th': sum(1 for x in nl if x > NLOC_TH),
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

# ---------- метаданные исходных текстов (с диска, не константами) ----------
FUZZ_NAMES = {'+dist.fuzz', 'dist.fuzz', 'fuzz', 'fuzzing', 'fuzz-materials', 'материалы фаззинга'}


def sha256_of(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def pick_source():
    if not INPUT_DIR.is_dir():
        return None
    found = []
    for p in sorted(INPUT_DIR.iterdir()):
        if p.name.startswith('.') or p.name == '__MACOSX':
            continue
        if p.is_dir() and p.name.lower() in FUZZ_NAMES:
            continue
        if p.is_file() or p.is_dir():
            found.append(p)
    return found[0] if found else None


SRC = pick_source()
SRC_NAME = SRC.name if SRC else '—'
SRC_EXTRA = ''
PRODUCT = os.environ.get('SRC_PRODUCT', '')
VERSION = os.environ.get('SRC_VERSION', '')
if SRC and SRC.is_file():
    SRC_EXTRA = f'{SRC.stat().st_size:,}'.replace(',', ' ') + f' байт · sha256 {sha256_of(SRC)}'
    mm = re.match(r'^(.+?)_Cert\.([0-9A-Za-z._-]+)\.(zip|tar\.gz|tgz)$', SRC.name)
    if mm:
        PRODUCT = PRODUCT or mm.group(1)
        VERSION = VERSION or mm.group(2)
elif SRC and SRC.is_dir():
    SRC_EXTRA = 'каталог, %s файлов' % f'{sum(1 for x in SRC.rglob("*") if x.is_file()):,}'.replace(',', ' ')
PRODUCT = PRODUCT or 'изделие'
VERSION = VERSION or '—'
SRC_LABEL = f'{SRC_NAME} · {SRC_EXTRA}' if SRC_EXTRA else SRC_NAME


def fuzz_info():
    names, total = [], 0
    if INPUT_DIR.is_dir():
        for d in sorted(INPUT_DIR.iterdir()):
            if d.is_dir() and d.name.lower() in FUZZ_NAMES:
                for f in sorted(d.glob('*.zip')):
                    names.append(f.name)
                    total += f.stat().st_size
    return names, total


def _size(n):
    if n >= 1024 * 1024:
        return f'{round(n / 1024 / 1024, 1)} МБ'
    return f'{round(n / 1024)} КБ'


FUZZ_FILES, FUZZ_BYTES = fuzz_info()
FUZZ_LABEL = (f'{", ".join(FUZZ_FILES)} ({_size(FUZZ_BYTES)}; корпуса, очереди, краши, '
              f'логи кампаний, отчёты покрытия)') if FUZZ_FILES else 'в input/+DIST.FUZZ не представлены'


def lizard_version():
    h = OUT_DIR / f'report_{REPORT_DATE}.html'
    if h.exists():
        mm = re.search(r'Версия Lizard:</b>\s*([^<]+)',
                       h.read_text(encoding='utf-8', errors='replace'))
        if mm:
            return mm.group(1).strip()
    return os.environ.get('SRC_LIZARD_VERSION', '—')


LIZ = lizard_version()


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
_scope_env = [m.strip() for m in os.environ.get('SRC_MODULES', '').split(',') if m.strip()]
SCOPE = tuple(_scope_env) if _scope_env else tuple(sorted(per))

mod_rows = []
for m in sorted(mod_stat, key=lambda x: -mod_stat[x]['funcs']):
    s = mod_stat[m]
    c = per.get(m, {})
    if m in SCOPE:
        sc = (f"<td class='n'>{c.get('total', 0)}</td>"
              f"<td class='n'>{c.get('P1', 0)}</td><td class='n'>{c.get('P2', 0)}</td>")
    else:
        sc = "<td class='n'>—</td><td class='n'>—</td><td class='n'>—</td>"
    mi = mod_info(m)
    mod_rows.append(
        f"<tr><td><b>{esc(mi[0])}</b><div class='sub'>{esc(mi[2])}</div></td>"
        f"<td class='n'>{fmt(s['files'])}</td><td class='n'>{fmt(s['funcs'])}</td>"
        f"<td class='n'>{fmt(s['ccn_th'])}</td><td class='n'>{fmt(s['nloc_th'])}</td>"
        f"<td class='n'>{fmt(s['max_ccn'])}</td>"
        f"{sc}</tr>")

# примечание: максимальные CCN, не попавшие в перечень (артефакты инструмента, вывод, vendor)
cand_keys = {(c['file'], c['function'], int(c['start'])) for c in cands}
excl = [r for r in uniq
        if (r['file'], r['function'], int(r['start'])) not in cand_keys
        and int(r['CCN']) > CCN_TH]
excl.sort(key=lambda r: int(r['CCN']), reverse=True)
if excl:
    top_excl = excl[:3]
    excl_note = ('Максимальные значения CCN частично являются артефактами инструмента и исключены из '
                 'перечня: ' + ', '.join(
                     f"<span class='mono'>{esc(r['file'])}:{esc(r['function'])}</span> (CCN {r['CCN']})"
                     for r in top_excl) + '.')
else:
    excl_note = ''
if cp_rows:
    if cp_app_ccn is not None and cp_app_ccn <= CCN_TH:
        cp_note = (f"В прикладном коде <span class='mono'>captive-portal</span> функций выше порога нет: "
                   f"максимальный CCN приложения — {cp_app_ccn}, а все {cp_vendor_warn} предупреждений "
                   f"относятся к <span class='mono'>vendor/</span>.")
    elif cp_app_ccn is not None:
        cp_note = (f"В прикладном коде <span class='mono'>captive-portal</span> максимальный CCN — "
                   f"{cp_app_ccn}; {cp_vendor_warn} предупреждений относятся к <span class='mono'>vendor/</span>.")
    else:
        cp_note = ("В <span class='mono'>captive-portal</span> прикладных функций нет: все строки "
                   f"выгрузки относятся к <span class='mono'>vendor/</span> ({cp_vendor_warn} предупреждений).")
else:
    cp_note = ''
note_artifacts = ' '.join(x for x in (excl_note, cp_note) if x)
note_scope = ('Прочерки в графах «Участков в перечне» — перечень по этим модулям не строился: '
              'в <span class="mono">+DIST.FUZZ</span> материалы фаззинг-тестирования для них '
              'не представлены, а набор сверки задают именно эти материалы. Отсутствие фаззинга '
              'по таким модулям несоответствием не является.'
              if any(m not in SCOPE for m in mod_stat) else '')


# ---------- таблица перечня: наличие фаззинга по файлу ----------
def fz_status(c):
    """«имеется» — файл входил в объект фаззинг-кампании; покрытие строк не учитывается."""
    if c['mod'] == 'pt-ngfw':
        # файл присутствует в отчёте GCC инструментированной сборки, по которой шла кампания
        return 'имеется' if c.get('cov_file_pct') is not None else 'нет'
    if c['mod'] == 'backend':
        # модуль целиком составляет сервис, поднятый для WuppieFuzz
        return 'имеется' if w.get('endpoints') else 'нет'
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

# ---------- 6.1: строки по артефактам, которые реально есть в facts.json ----------
art_rows = []
if nc.get('instances') or nc.get('corpus_entries') or nc.get('crashes') or nc.get('hangs'):
    art_rows.append(
        f"<tr><td><span class='mono'>фаззинг pt-ngfw</span> (AFL++)</td>"
        f"<td>статистика {nc['instances']} инстансов AFL++, корпус ({nc['corpus_entries']} входов), очередь, "
        f"краши ({nc['crashes']}) и зависания ({nc['hangs']}), отчёт GCC по инструментированной сборке</td></tr>")
if w.get('endpoints') or w['queue']['inputs'] or w['crashes']['inputs']:
    art_rows.append(
        f"<tr><td><span class='mono'>фаззинг backend</span> (WuppieFuzz)</td>"
        f"<td><span class='mono'>endpointcoverage</span> сессии: {w['endpoints']} эндпоинтов с методами "
        f"и кодами ответов; очередь ({fmt(w['queue']['inputs'])} входов); «краши» ({fmt(w['crashes']['inputs'])})</td></tr>")
if burp.get('requests') or burp.get('index_total_lines'):
    art_rows.append(
        f"<tr><td><span class='mono'>фаззинг captive-portal</span> (Burp)</td>"
        f"<td>экспорт Burp Intruder ({fmt(burp['requests'])} запросов с кодами ответов), материалы "
        f"инструментирования <span class='mono'>index.php</span> (<span class='mono'>cov.json</span>, "
        f"<span class='mono'>cover_unic.txt</span>)</td></tr>")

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
<title>Отчёт сверки: сложность кода {esc(PRODUCT)} ↔ фаззинг-тестирование</title><style>{CSS}</style></head><body>

<h1>Отчёт сверки: результаты оценки сложности исходного кода<br>
и материалы фаззинг-тестирования {esc(PRODUCT)}</h1>
<div class="sub">Требования ПОД.1 (усиление 4) и ДАО.2 (усиление 4) «Методики выявления уязвимостей» ·
версия изделия {esc(VERSION)} · отчёт составлен {today}</div>

<div class="sum">
<div class="row"><b>Источник исходных текстов:</b><span>{esc(SRC_NAME)} ({len(mod_stat)} пакетов, {fmt(sum(m['files'] for m in mod_stat.values()))} файлов)</span></div>
<div class="row"><b>Инструмент оценки сложности:</b><span>Lizard {esc(LIZ)} (пороги CCN&nbsp;&gt;&nbsp;{CCN_TH}, NLOC&nbsp;&gt;&nbsp;{NLOC_TH})</span></div>
<div class="row"><b>Функций в выгрузке:</b><span>{fmt(len(rows))} строк, {fmt(len(uniq))} уникальных</span></div>
<div class="row"><b>Предупреждений:</b><span>CCN&nbsp;&gt;&nbsp;{CCN_TH} — {fmt(sum(m['ccn_th'] for m in mod_stat.values()))} уникальных функций;
NLOC&nbsp;&gt;&nbsp;{NLOC_TH} — {fmt(sum(m['nloc_th'] for m in mod_stat.values()))}</span></div>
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
<tr><td>Архив исходных текстов</td><td class="mono">{esc(SRC_LABEL)}</td></tr>
<tr><td>Пакеты (модули)</td><td>{', '.join(f"<span class='mono'>{esc(m)}</span> ({esc(mod_info(m)[2])})" for m in sorted(mod_stat, key=lambda x: -mod_stat[x]['funcs']))}</td></tr>
<tr><td>Материалы фаззинга</td><td><span class="mono">+DIST.FUZZ</span>: {esc(FUZZ_LABEL)}</td></tr>
<tr><td>Требования</td><td>ПОД.1 (усиление 4), ДАО.2 (усиление 4) «Методики выявления уязвимостей»</td></tr>
<tr><td>Оценка сложности</td><td>Lizard {esc(LIZ)}, пороги методики CCN&nbsp;&gt;&nbsp;{CCN_TH} и NLOC&nbsp;&gt;&nbsp;{NLOC_TH};
выгрузка <span class="mono">report_{esc(report_date)}.csv</span>, инструментальный отчёт
<span class="mono">report_{esc(report_date)}.html</span></td></tr>
<tr><td>Нормализация</td><td>дедупликация по <span class="mono">(файл, функция, строка начала)</span>: {fmt(len(rows))} строк → {fmt(len(uniq))} уникальных функций
(дубли — вложенные функции сборок и единицы трансляции)</td></tr>
</table>

<h2>3. Результаты инструментальной оценки сложности</h2>
<table class="grid">
<tr><th>Модуль</th><th>Файлов</th><th>Функций</th>
<th>CCN&nbsp;&gt;&nbsp;{CCN_TH}</th><th>NLOC&nbsp;&gt;&nbsp;{NLOC_TH}</th><th>max CCN</th>
<th>Участков в перечне</th><th>P1</th><th>P2</th></tr>
{''.join(mod_rows)}
<tr><th>Итого</th><th class="n">{fmt(sum(m['files'] for m in mod_stat.values()))}</th>
<th class="n">{fmt(len(uniq))}</th><th class="n">{fmt(sum(m['ccn_th'] for m in mod_stat.values()))}</th>
<th class="n">{fmt(sum(m['nloc_th'] for m in mod_stat.values()))}</th><th class="n">—</th>
<th class="n">{tot['all']}</th><th class="n">{tot['P1']}</th><th class="n">{tot['P2']}</th></tr>
</table>
{f'<p class="note">{note_artifacts}</p>' if note_artifacts else ''}
{f'<p class="note">{note_scope}</p>' if note_scope else ''}

<h2>4. Оценка материалов разработчика по требованию ПОД.1 (усиление 4)</h2>
<table class="grid">
<tr><th style="width:34%">Что требует методика</th><th style="width:14%">Наличие</th><th>Комментарий</th></tr>
<tr><td>Перечень критичных участков кода (функции/файлы)</td><td><span class="ok">представлен</span></td>
<td>перечень содержится в результатах оценки сложности: <span class="mono">report_{esc(report_date)}.html</span> —
функции с превышением порогов, <span class="mono">report_{esc(report_date)}.csv</span> — все функции с CCN и NLOC;
отбор участков по этим отчётам воспроизводится однозначно</td></tr>
<tr><td>Обоснование выбора участков</td><td><span class="ok">представлено</span></td>
<td>обоснованием выбора служит задание порогов сложности: в перечень включены функции, у которых
CCN&nbsp;&gt;&nbsp;{CCN_TH} либо NLOC&nbsp;&gt;&nbsp;{NLOC_TH}</td></tr>
<tr><td>Описание методики оценки сложности</td><td><span class="ok">представлено</span></td>
<td>в отчётах указаны инструмент (Lizard {esc(LIZ)}), значения порогов CCN&nbsp;&gt;&nbsp;{CCN_TH} и NLOC&nbsp;&gt;&nbsp;{NLOC_TH}
и единица анализа — функция; выгрузка содержит CCN, NLOC, число параметров и токенов, поэтому
оценка сложности воспроизводится на тех же исходных текстах</td></tr>
<tr><td>Отчёты, на которые ссылается обоснование</td><td><span class="ok">представлены</span></td>
<td><span class="mono">report_{esc(report_date)}.html</span>, <span class="mono">report_{esc(report_date)}.csv</span>;
материалы фаззинг-тестирования приложены в <span class="mono">+DIST.FUZZ</span></td></tr>
</table>

<h2>5. Перечень критичных участков</h2>
<h3>5.1. Критерии отбора</h3>
<ul class="nc">
<li><b>Сложность:</b> CCN&nbsp;≥&nbsp;{CCN_TH + 1} (порог инструмента превышен). Приоритет <b>P1</b> —
CCN&nbsp;≥&nbsp;{P1_CCN} или NLOC&nbsp;≥&nbsp;{P1_NLOC}; <b>P2</b> — {CCN_TH + 1}…{P1_CCN - 1} при NLOC&nbsp;&lt;&nbsp;{P1_NLOC}.</li>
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
{''.join(art_rows)}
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
