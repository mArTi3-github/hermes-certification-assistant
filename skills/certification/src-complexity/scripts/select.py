#!/usr/bin/env python3
"""Отбор критичных участков кода (ПОД.1 усиление 4) из выгрузки Lizard.

Пути: SRC_OUT — <SRC.COMPLEXITY>/output с report_<дата>.csv, SRC_WORK — рабочая
папка разбора (JSON и candidates.json). Подробности — scripts/paths.py.
"""
import os, csv, json, collections, pathlib

import paths

OUT = paths.out_dir()
REPORT_DATE = os.environ.get('SRC_REPORT_DATE', '')
if not REPORT_DATE:
    raise SystemExit('[x] не задан SRC_REPORT_DATE=YYYYMMDD — имя выгрузки Lizard '
                     'в каталоге выдачи')
CSV = OUT / f'report_{REPORT_DATE}.csv'
if not CSV.exists():
    raise SystemExit(f'[x] нет выгрузки Lizard: {CSV}')
AN = paths.analysis_dir()

# пороги и границы P1 — те же, что у прогона Lizard (шаг 0 скилла)
CCN_TH = int(os.environ.get('SRC_CCN', 15))
NLOC_TH = int(os.environ.get('SRC_NLOC', 50))
P1_CCN = int(os.environ.get('SRC_P1_CCN', 26))
P1_NLOC = int(os.environ.get('SRC_P1_NLOC', 100))
# модули для сверки: набор задают материалы фаззинга (+DIST.FUZZ), пусто — все модули выгрузки
MODULES = [m.strip() for m in os.environ.get('SRC_MODULES', '').split(',') if m.strip()]

EXCL = ('/vendor/', '/node_modules/', '/third_party/', '/thirdparty/', '/build/',
        '/dist/', '/static/', '/docs/', '/doc/', '/test/', '/tests/', '/spec/',
        '/generated/', '/mock', 'min.js', '_test.go', '.pb.go', '_mock.go',
        '/moc_', '/tools/', '/.git/', '/contrib/', '/examples/', '/fuzz/',
        '/frr/tests/', '/redhat/', '/debian/', '/snapcraft/')

# вычислители, формирователи вывода, CLI/vty, служебный код
NEG = ('show', 'vty', 'cli', 'cmd', 'debug', 'print', 'dump', 'display', 'doc',
       'write', 'output', 'format', 'fmt', 'to_json', 'snprint', 'log', 'trace',
       'sort', 'hash', 'thread', 'timer', 'fsm', 'schedule', 'callback',
       'encode', 'serialize', 'announce', 'send_', 'to_string', 'to_str',
       'operator<<', 'usage', 'help', 'version', 'name', '_cmp', 'cmp_',
       'compare', 'lookup', 'size', 'length', 'count', 'free', 'init_',
       'unparse', 'tochar', 'basename', 'list_', '_list', 'tostring', 'dplane')

# формирователи исходящих сообщений: для C/C++ модулей (frr, pt-ngfw) это не разбор
BUILDER = ('attribute', 'assemble', 'generate', 'build', 'make_', 'compose')

# сильные признаки разбора входных данных
POS_STRONG = ('parse', 'decode', 'decode_', 'recv', 'receive', 'pkt', 'packet',
              'attr', 'tlv', 'nlri', 'capab', 'hello', 'pdu', 'msg',
              'reassemb', 'segment', 'frag', 'stream', 'unpack', 'read_',
              'valid', 'sanitiz', 'normaliz', 'filter', 'handle', 'handler')

MOD = {
    'pt-ngfw': dict(group='Г1', pos=(
        'parser', 'proto', 'codec', 'decode', 'analyz', 'app_protocol',
        'l4_processor', 'session', 'tcp/', 'udp/', 'ipsec', 'esp_', 'http', 'dns',
        'tls', 'modbus', 'iec104', 'smtp', 'ftp', 'pop3', 'imap', 'sip', 'dcerpc',
        'net/', 'packet', 'reassembler', 'slow_proto', 'transform', 'control/configurators')),
    'frr': dict(group='Г1', pos=(
        'bgpd', 'ospfd', 'ospf6d', 'isisd', 'ripd', 'ripngd', 'pimd', 'ldpd',
        'babeld', 'pbrd', 'nhrpd', 'eigrpd', 'bfdd', 'zebra', 'mgmtd', 'pathd',
        'pceplib'), pos_strong=True),
    'backend': dict(group='Г2', pos=(
        'api', 'rest', 'handler', 'http', 'grpc', 'parser', 'valid',
        'filter', 'import', 'logc', 'resolver', 'worker', 'notif',
        'mapping', 'service', 'query', 'search', 'auth', 'session')),
    'captive-portal': dict(group='Г3', pos=('',), all_code=True),
    'frontend': dict(group='Г3', pos=(
        'valid', 'normaliz', 'pars', 'url', 'query', 'request', 'client',
        'serial', 'convert', 'transform', 'schema'), pos_strong=True),
    'ngfw_acco_agent': dict(group='Г2', pos=('',), all_code=True),
}


def module(path):
    parts = path.split('/')
    return parts[1] if len(parts) > 2 and parts[0] == 'src' else '?'


def excluded(path):
    p = '/' + path.lower()
    return any(e in p for e in EXCL)


def negative(fn, mod):
    f = fn.lower()
    if 'packet' in f:
        f = f.replace('packet', 'pk')
    if any(n in f for n in NEG):
        return True
    if mod in ('frr', 'pt-ngfw') and not any(k in f for k in ('parse', 'decode', 'valid')):
        if any(b in f for b in BUILDER):
            return True
    return False


def selects(mod, path, fn):
    rule = MOD.get(mod)
    if not rule:
        return False, ''
    hay = (path + ' ' + fn).lower()
    f = fn.lower()
    if rule.get('all_code'):
        return True, 'весь прикладной код модуля'
    if rule.get('pos_strong'):
        if any(p in f for p in POS_STRONG) and any(p in hay for p in rule['pos']):
            return True, 'имя функции — разбор/обработка входных данных'
        return False, ''
    if any(p in hay for p in rule['pos']):
        return True, 'каталог/имя функции — обработка внешних данных'
    return False, ''


def main():
    rows = list(csv.DictReader(open(CSV, encoding='utf-8')))
    seen, uniq = set(), []
    for r in rows:
        k = (r['file'], r['function'], int(r['start']))
        if k in seen:
            continue
        seen.add(k)
        r['CCN'] = int(r['CCN']); r['NLOC'] = int(r['NLOC'])
        r['mod'] = module(r['file'])
        uniq.append(r)

    per = collections.defaultdict(lambda: collections.Counter())
    cands = []
    for r in uniq:
        m = r['mod']
        if MODULES and m not in MODULES:
            continue
        per[m]['all'] += 1
        if r['CCN'] <= CCN_TH:
            continue
        per[m]['over'] += 1
        if excluded(r['file']):
            per[m]['excl'] += 1
            continue
        if negative(r['function'], m):
            per[m]['neg'] += 1
            continue
        ok, why = selects(m, r['file'], r['function'])
        if not ok:
            per[m]['nopos'] += 1
            continue
        c = dict(r)
        c['group'] = MOD[m]['group']
        c['why'] = why
        c['prio'] = 'P1' if (r['CCN'] >= P1_CCN or r['NLOC'] >= P1_NLOC) else 'P2'
        cands.append(c)

    cands.sort(key=lambda r: (r['mod'], -r['CCN'], -r['NLOC']))
    AN.mkdir(parents=True, exist_ok=True)
    json.dump(cands, open(AN / 'candidates.json', 'w'),
              ensure_ascii=False, indent=1)
    print('уникальных функций: %d | CCN>%d: %d | NLOC>%d: %d' % (
        len(uniq), CCN_TH, sum(1 for r in uniq if r['CCN'] > CCN_TH),
        NLOC_TH, sum(1 for r in uniq if r['NLOC'] > NLOC_TH)))
    print('модули сверки: %s' % (', '.join(MODULES) if MODULES else 'все из выгрузки'))
    if MODULES:
        missing = [m for m in MODULES if m not in per]
        if missing:
            print('[!] модули из SRC_MODULES без функций в выгрузке: %s — '
                  'сверять нечем, это несоответствие' % ', '.join(missing))
    print('\n%-16s %8s %8s %6s %5s %7s %9s' % ('модуль', 'функций',
                                               'CCN>%d' % CCN_TH,
                                               'искл', 'нег', 'внеправ', 'перечень'))
    for m in sorted(per, key=lambda x: -per[x]['all']):
        d = per[m]
        print('%-16s %8d %8d %6d %5d %7d %9d' % (m, d['all'], d['over'], d['excl'],
                                                 d['neg'], d['nopos'],
                                                 sum(1 for c in cands if c['mod'] == m)))
    print('\nперечень: %d (P1 %d / P2 %d)' % (
        len(cands), sum(c['prio'] == 'P1' for c in cands),
        sum(c['prio'] == 'P2' for c in cands)))
    print('\nтоп-5 по каждому модулю:')
    for m in sorted(per, key=lambda x: -per[x]['all']):
        print('--', m)
        for c in [x for x in cands if x['mod'] == m][:5]:
            print('   %4d/%-4d %s :: %s' % (c['CCN'], c['NLOC'], c['file'], c['function']))


if __name__ == '__main__':
    main()
