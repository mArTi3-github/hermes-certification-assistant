#!/usr/bin/env python3
"""Сбор фактов фаззинг-материалов NGFW для сверки с перечнем участков (v2).

Пути: SRC_WORK — рабочая папка разбора (JSON, см. scripts/paths.py),
SRC_FUZZ_DIR — распакованные материалы +DIST.FUZZ.
"""
import os, csv, json, collections, pathlib, subprocess

import paths

FZ = pathlib.Path(os.environ.get('SRC_FUZZ_DIR', '.'))
OUT = paths.analysis_dir()
res = {}

# ---------- 1. GCC/gcovr: ngfw-core-cert (pt-ngfw) ----------
files = json.load(open(OUT / 'gcovr_files.json'))
cov = {}
for f in files:
    p = f['file']
    for pref in ('buildDir/x86_clang_generic/', 'buildDir/x86_clang_generic_x86_64/'):
        if p.startswith(pref):
            p = p[len(pref):]
    cov.setdefault(p, f)
res['gcovr'] = {
    'files': len(files),
    'lines_exec': 20146, 'lines_total': 79947, 'lines_pct': 25.2,
    'func_exec': 5263, 'func_total': 25323, 'func_pct': 20.9,
    'branch_exec': 8852, 'branch_total': 88874, 'branch_pct': 10.0,
    'files_with_zero': sum(1 for f in cov.values() if (f['line_pct'] or 0) == 0),
}
json.dump(cov, open(OUT / 'cov_map.json', 'w'), ensure_ascii=False)

# ---------- 2. Перечень + статус фаззинга ----------
cands = json.load(open(OUT / 'candidates.json'))

# числа для оснований берутся из артефактов, а не вписываются руками
eps = json.load(open(OUT / 'wuppie_endpoints.json'))
W_TOT = len(eps)
W_HIT = sum(1 for e in eps if any(m['hit'] for m in e['methods']))
_cj = json.load(open(FZ / 'captive-portal/results/coverage/after 2hr/cov.json'))
CP_LINES = sum(1 for r in _cj if r.get('c'))
CP_TOTAL = len(_cj)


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
        c['basis'] = ('покрытие кода не измерялось; REST-эндпоинты охвачены %d/%d (WuppieFuzz)'
                      % (W_HIT, W_TOT))
    elif m == 'captive-portal':
        c['cov_file_pct'] = None
        c['fuzz'] = 'нет'
        c['basis'] = ('инструментирован index.php: исполнено %d из %d строк; '
                      'участков выше порога в прикладном коде нет' % (CP_LINES, CP_TOTAL))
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
eps = json.load(open(OUT / 'wuppie_endpoints.json'))
gw = FZ / 'gw'
res['wuppie'] = {
    'endpoints': len(eps),
    'hit': sum(1 for e in eps if any(m['hit'] for m in e['methods'])),
    'miss': sum(1 for e in eps if not any(m['hit'] for m in e['methods'])),
    'methods': sum(len(e['methods']) for e in eps),
    'methods_hit': sum(1 for e in eps for m in e['methods'] if m['hit']),
}
for d in ('crashes', 'queue'):
    ent = list((gw / d).iterdir())
    meta = [x for x in ent if x.name.endswith('.metadata')]
    inp = [x for x in ent if not x.name.endswith('.metadata')]
    sizes = collections.Counter(x.stat().st_size for x in inp)
    res['wuppie'][d] = {'inputs': len(inp), 'meta': len(meta),
                        'one_byte': sizes.get(1, 0),
                        'gt4': sum(v for k, v in sizes.items() if k > 4)}

# ---------- 4. AFL++: ngfw-core-cert (pt-ngfw) ----------
nc = FZ / 'ngfw-core-cert'
inst = {}
for st in sorted((nc / 'misc').glob('LA*/fuzzer_stats')):
    kv = {}
    for line in st.read_text(errors='replace').splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            kv[k.strip()] = v.strip()
    inst[st.parent.name] = {k: kv.get(k) for k in (
        'run_time', 'execs_done', 'execs_per_sec', 'corpus_count', 'stability',
        'bitmap_cvg', 'saved_crashes', 'saved_hangs', 'edges_found', 'cycles_done')}
res['afl'] = inst
res['ngfw_core'] = {
    'crashes': len([p for p in (nc / 'crashes').iterdir() if p.is_file()]),
    'hangs': len([p for p in (nc / 'hangs').iterdir() if p.is_file()]),
    'corpus_entries': len([x for x in subprocess.run(
        ['tar', 'tzf', str(nc / 'corpus.tar.gz')], capture_output=True, text=True
    ).stdout.split() if not x.endswith('/')]),
    'instances': len(inst),
    'execs_total': sum(int(v['execs_done']) for v in inst.values() if v['execs_done']),
    'run_time_max': max(int(v['run_time']) for v in inst.values() if v['run_time']),
    'harness_in_sources': 'bin/test/apps/fuzz/test-fuzz — в исходниках отсутствует',
    'custom_mutator': '/tgt/libafl_custom_mutator.so, AFL_CUSTOM_MUTATOR_ONLY=1',
}

# ---------- 5. Burp / captive-portal ----------
rows = list(csv.DictReader(open(FZ / 'captive-portal/results/report', encoding='utf-8',
                                errors='replace'), delimiter='\t'))
st = collections.Counter()
for r in rows:
    vals = list(r.values())
    stt = vals[-6] if len(vals) >= 6 else ''
    st[stt if stt in ('200', '500') else 'other'] += 1
c2 = sorted({int(x) for x in (FZ / 'captive-portal/results/coverage/after 2hr/cover_unic.txt')
             .read_text().split() if x.strip().isdigit()})
c1 = sorted({int(x) for x in (FZ / 'captive-portal/results/coverage/after 100000/cover_unic.txt')
             .read_text().split() if x.strip().isdigit()})
cj = json.load(open(FZ / 'captive-portal/results/coverage/after 2hr/cov.json'))
res['burp'] = {'requests': len(rows), 'st_200': st['200'], 'st_500': st['500'],
               'other': st['other'],
               'covered_2hr': len(c2), 'covered_100k': len(c1),
               'php_code_lines': sum(1 for r in cj if r.get('c')),
               'index_total_lines': len(cj)}

json.dump(res, open(OUT / 'facts.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps({k: res[k] for k in ('gcovr', 'total', 'per_module', 'wuppie',
                                      'ngfw_core', 'burp')}, ensure_ascii=False, indent=1))
print('\nAFL по инстансам:')
for k, v in res['afl'].items():
    print(' ', k, 'execs', v['execs_done'], 'exec/s', v['execs_per_sec'],
          'bitmap', v['bitmap_cvg'], 'stab', v['stability'], 'corpus', v['corpus_count'],
          'crash', v['saved_crashes'], 'hang', v['saved_hangs'])
