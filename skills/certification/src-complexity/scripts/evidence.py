#!/usr/bin/env python3
"""Сбор фактов фаззинг-материалов для сверки с перечнем участков.

Пути: SRC_WORK — рабочая папка разбора (JSON, см. scripts/paths.py),
SRC_FUZZ_DIR — распакованные материалы +DIST.FUZZ.
Все числа считаются по артефактам; отсутствующий артефакт даёт нулевые/пустые
значения в facts.json, а не падение прогона.
"""
import os, csv, json, collections, pathlib, subprocess

import paths

FZ = pathlib.Path(os.environ.get('SRC_FUZZ_DIR', '.'))
OUT = paths.analysis_dir()
res = {}


def load(name, required=False):
    p = OUT / name
    if not p.exists():
        if required:
            raise SystemExit(
                f'[x] нет {p.name} в {OUT} — сначала выполните предыдущий шаг разбора '
                f'(порядок — references/fuzz-reconciliation.md, «Порядок сверки»)')
        return None
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def triple(value):
    """Строка «exec / excl / total» → (exec, total); (None, None), если не разобрана."""
    parts = [x.strip() for x in str(value or '').split('/')]
    if len(parts) == 3 and parts[0].isdigit() and parts[2].isdigit():
        return int(parts[0]), int(parts[2])
    return None, None


def aggregate(files, key):
    """Сумма исполненных/всего строк (функций, ветвей) по файлам и процент."""
    ex_sum = tot_sum = 0
    seen = False
    for f in files:
        ex, tot = triple(f.get(key))
        if ex is None:
            continue
        ex_sum += ex
        tot_sum += tot
        seen = True
    if not seen or not tot_sum:
        return None, None, None
    return ex_sum, tot_sum, round(100.0 * ex_sum / tot_sum, 1)


def regular_files(path):
    return [p for p in path.iterdir() if p.is_file()] if path.is_dir() else []


# ---------- 1. GCC/gcovr ----------
files = load('gcovr_files.json', required=True)
cov = {}
for f in files:
    p = f['file']
    for pref in ('buildDir/x86_clang_generic/', 'buildDir/x86_clang_generic_x86_64/'):
        if p.startswith(pref):
            p = p[len(pref):]
    cov.setdefault(p, f)
le, lt, lp = aggregate(files, 'lines')
fe, ft, fp = aggregate(files, 'func')
be, bt, bp = aggregate(files, 'branch')
res['gcovr'] = {
    'files': len(files),
    'lines_exec': le, 'lines_total': lt, 'lines_pct': lp,
    'func_exec': fe, 'func_total': ft, 'func_pct': fp,
    'branch_exec': be, 'branch_total': bt, 'branch_pct': bp,
    'files_with_zero': sum(1 for f in cov.values() if (f['line_pct'] or 0) == 0),
}
json.dump(cov, open(OUT / 'cov_map.json', 'w'), ensure_ascii=False)

# ---------- 2. Перечень + статус фаззинга ----------
cands = load('candidates.json', required=True)

# числа для оснований берутся из артефактов, а не вписываются руками
eps = load('wuppie_endpoints.json') or []
W_TOT = len(eps)
W_HIT = sum(1 for e in eps if any(m['hit'] for m in e['methods']))

cp_cov = FZ / 'captive-portal/results/coverage/after 2hr/cov.json'
if cp_cov.exists():
    with open(cp_cov, encoding='utf-8') as f:
        _cj = json.load(f)
    CP_LINES = sum(1 for r in _cj if r.get('c'))
    CP_TOTAL = len(_cj)
else:
    CP_LINES = CP_TOTAL = None


def pt_cov(path):
    f = cov.get(path[len('src/pt-ngfw/'):])
    return None if not f else round(f['line_pct'] or 0.0, 1)


for c in cands:
    m = c['mod']
    if m == 'pt-ngfw':
        p = pt_cov(c['file'])
        c['cov_file_pct'] = p
        c['fuzz'] = 'частично' if (p or 0) > 0 else 'нет'
        if p is None:
            c['basis'] = 'файла нет в отчёте GCC — исполнение не измерялось'
        elif p == 0:
            c['basis'] = 'файл не исполнялся (0 % строк в отчёте GCC)'
        else:
            c['basis'] = 'покрытие файла %.1f %% строк (GCC, прогон фаззера)' % p
    elif m == 'backend':
        c['cov_file_pct'] = None
        c['fuzz'] = 'нет'
        if W_TOT:
            c['basis'] = ('покрытие кода не измерялось; REST-эндпоинты охвачены %d/%d (WuppieFuzz)'
                          % (W_HIT, W_TOT))
        else:
            c['basis'] = 'покрытие кода не измерялось; эндпоинтов WuppieFuzz в артефактах нет'
    elif m == 'captive-portal':
        c['cov_file_pct'] = None
        c['fuzz'] = 'нет'
        if CP_TOTAL is not None:
            c['basis'] = ('инструментирован index.php: исполнено %d из %d строк; '
                          'участков выше порога в прикладном коде нет' % (CP_LINES, CP_TOTAL))
        else:
            c['basis'] = ('покрытие кода не измерялось; '
                          'инструментированный файл в артефактах не найден')
    else:
        c['cov_file_pct'] = None
        c['fuzz'] = 'нет'
        c['basis'] = 'материалы фаззинга по модулю не представлены'

json.dump(cands, open(OUT / 'candidates_fuzz.json', 'w'), ensure_ascii=False, indent=1)

agg = collections.defaultdict(collections.Counter)
for c in cands:
    a = agg[c['mod']]
    a['total'] += 1
    a[c['prio']] += 1
    a['fz_' + c['fuzz']] += 1
    if c.get('cov_file_pct') is not None and c['cov_file_pct'] > 0:
        a['cov_gt0'] += 1
    elif c.get('cov_file_pct') == 0:
        a['cov_zero'] += 1
    else:
        a['cov_na'] += 1
res['per_module'] = {m: dict(v) for m, v in agg.items()}
res['total'] = {'all': len(cands),
                'P1': sum(1 for c in cands if c['prio'] == 'P1'),
                'P2': sum(1 for c in cands if c['prio'] == 'P2'),
                'fuzz_partial': sum(1 for c in cands if c['fuzz'] == 'частично'),
                'fuzz_none': sum(1 for c in cands if c['fuzz'] == 'нет')}

# ---------- 3. WuppieFuzz: gateway-ms-API (backend) ----------
gw = FZ / 'gw'
res['wuppie'] = {
    'endpoints': len(eps),
    'hit': sum(1 for e in eps if any(m['hit'] for m in e['methods'])),
    'miss': sum(1 for e in eps if not any(m['hit'] for m in e['methods'])),
    'methods': sum(len(e['methods']) for e in eps),
    'methods_hit': sum(1 for e in eps for m in e['methods'] if m['hit']),
}
for d in ('crashes', 'queue'):
    ent = regular_files(gw / d)
    meta = [x for x in ent if x.name.endswith('.metadata')]
    inp = [x for x in ent if not x.name.endswith('.metadata')]
    sizes = collections.Counter(x.stat().st_size for x in inp)
    res['wuppie'][d] = {'inputs': len(inp), 'meta': len(meta),
                        'one_byte': sizes.get(1, 0),
                        'gt4': sum(v for k, v in sizes.items() if k > 4)}

# ---------- 4. AFL++: ngfw-core-cert (pt-ngfw) ----------
nc = FZ / 'ngfw-core-cert'
inst = {}
misc = nc / 'misc'
for st in sorted(misc.glob('LA*/fuzzer_stats')) if misc.is_dir() else []:
    kv = {}
    for line in st.read_text(errors='replace').splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            kv[k.strip()] = v.strip()
    inst[st.parent.name] = {k: kv.get(k) for k in (
        'run_time', 'execs_done', 'execs_per_sec', 'corpus_count', 'stability',
        'bitmap_cvg', 'saved_crashes', 'saved_hangs', 'edges_found', 'cycles_done')}
corpus_entries = 0
corpus = nc / 'corpus.tar.gz'
if corpus.exists():
    corpus_entries = len([x for x in subprocess.run(
        ['tar', 'tzf', str(corpus)], capture_output=True, text=True
    ).stdout.split() if not x.endswith('/')])


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


res['afl'] = inst
res['ngfw_core'] = {
    'crashes': len(regular_files(nc / 'crashes')),
    'hangs': len(regular_files(nc / 'hangs')),
    'corpus_entries': corpus_entries,
    'instances': len(inst),
    'execs_total': sum(_int(v['execs_done']) for v in inst.values()),
    'run_time_max': max((_int(v['run_time']) for v in inst.values()), default=0),
}

# ---------- 5. Burp / captive-portal ----------
cp = FZ / 'captive-portal'
st = collections.Counter()
n_rows = 0
report = cp / 'results/report'
if report.exists():
    with open(report, encoding='utf-8', errors='replace') as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    n_rows = len(rows)
    for r in rows:
        vals = list(r.values())
        stt = vals[-6] if len(vals) >= 6 else ''
        st[stt if stt in ('200', '500') else 'other'] += 1


def _covered(path):
    if not path.exists():
        return 0
    return len(sorted({int(x) for x in path.read_text(errors='replace').split()
                       if x.strip().isdigit()}))


res['burp'] = {'requests': n_rows, 'st_200': st['200'], 'st_500': st['500'],
               'other': st['other'],
               'covered_2hr': _covered(cp / 'results/coverage/after 2hr/cover_unic.txt'),
               'covered_100k': _covered(cp / 'results/coverage/after 100000/cover_unic.txt'),
               'php_code_lines': CP_LINES or 0,
               'index_total_lines': CP_TOTAL or 0}

json.dump(res, open(OUT / 'facts.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps({k: res[k] for k in ('gcovr', 'total', 'per_module', 'wuppie',
                                      'ngfw_core', 'burp')}, ensure_ascii=False, indent=1))
print('\nAFL по инстансам:')
for k, v in res['afl'].items():
    print(' ', k, 'execs', v['execs_done'], 'exec/s', v['execs_per_sec'],
          'bitmap', v['bitmap_cvg'], 'stab', v['stability'], 'corpus', v['corpus_count'],
          'crash', v['saved_crashes'], 'hang', v['saved_hangs'])
