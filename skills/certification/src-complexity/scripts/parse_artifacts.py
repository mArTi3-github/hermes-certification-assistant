#!/usr/bin/env python3
"""Разбор артефактов фаззинга в JSON для сверки с перечнем участков.

    SRC_WORK=~/…/scratch/<задача> SRC_FUZZ_DIR=<распакованные +DIST.FUZZ> \
        python3 parse_artifacts.py

Пишет в каталог JSON разбора (SRC_WORK/analysis, см. scripts/paths.py):
  gcovr_files.json      — файлы отчёта GCC (gcovr): имя, %, Exec/Excl/Total
  wuppie_endpoints.json — эндпоинты WuppieFuzz: путь, метод, hit/miss/extra

Ожидаемые пути внутри SRC_FUZZ_DIR (подстроить под поставку):
  ngfw-core-cert/report.html                      — gcovr-отчёт
  gateway/sess/<сессия>/endpointcoverage/index.html — WuppieFuzz
"""
import html
import json
import os
import pathlib
import re

import paths

FZ = pathlib.Path(os.environ.get('SRC_FUZZ_DIR', '.'))
OUT = paths.analysis_dir()

GCOVR = FZ / 'ngfw-core-cert/report.html'


def parse_gcovr(path):
    t = path.read_text(encoding='utf-8', errors='replace')
    files = []
    for seg in t.split('<div class="Box-row Box-row--focus-gray py-2 d-flex">')[1:]:
        m = re.search(r'width-fit">\s*([^<]+?)\s*</span>', seg)
        if not m:
            continue
        name = html.unescape(m.group(1)).strip()
        pcts = re.findall(r'title="Exec / Excl / Total">([\d ]+/\s*\d+\s*/\s*\d+)</span>', seg)
        pct = re.findall(r'<span>([\d.]+)%</span>', seg)
        files.append({'file': name, 'line_pct': float(pct[0]) if pct else None,
                      'lines': pcts[0] if pcts else '',
                      'func': pcts[1] if len(pcts) > 1 else '',
                      'branch': pcts[2] if len(pcts) > 2 else ''})
    return files


def parse_wuppie(path):
    t = path.read_text(encoding='utf-8', errors='replace')
    eps = []
    for b in t.split('<div class="endpoint_path">')[1:]:
        path_ = html.unescape(re.split(r'<', b, maxsplit=1)[0]).strip()
        methods = []
        for meth, body in re.findall(r'<div>([A-Z]+)<ul>(.*?)</ul>', b, re.S):
            codes = [{'st': c[0], 'code': html.unescape(c[1]).strip()}
                     for c in re.findall(r'class="c-(hit|miss|extra)">[^<]*?([\dA-Za-z]+)</a>', body)]
            methods.append({'method': meth, 'hit': 'c-hit' in body,
                            'miss': 'c-miss' in body, 'extra': 'c-extra' in body,
                            'codes': codes})
        eps.append({'path': path_, 'methods': methods})
    return eps


def main():
    if GCOVR.exists():
        files = parse_gcovr(GCOVR)
        json.dump(files, open(OUT / 'gcovr_files.json', 'w'), ensure_ascii=False)
        print('gcovr: %d файлов' % len(files))
    else:
        print('gcovr-отчёт не найден:', GCOVR)

    cand = sorted(FZ.glob('gateway/sess/*/endpointcoverage/index.html')) or \
        sorted(FZ.glob('**/endpointcoverage/index.html'))
    if cand:
        eps = parse_wuppie(cand[0])
        json.dump(eps, open(OUT / 'wuppie_endpoints.json', 'w'), ensure_ascii=False, indent=1)
        hit = sum(1 for e in eps if any(m['hit'] for m in e['methods']))
        print('wuppie: %d эндпоинтов, с попаданием %d (%s)' % (len(eps), hit, cand[0].parent.parent.name))
    else:
        print('endpointcoverage не найден')


if __name__ == '__main__':
    main()
