#!/usr/bin/env python3
"""Читает .xlsx на stdlib (zip + XML) и печатает все листы как TSV.

Нужен потому, что openpyxl на рабочей машине может отсутствовать, а PyPI — быть
недоступен, а read_file на больших отчётах обрезает вывод и теряет строки.

    python3 xlsx_dump.py report.xlsx > dump.tsv
    awk -F'\t' 'NR>1 {print $3}' dump.tsv | sort | uniq -c   # например, категории
"""
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'


def col_idx(ref: str) -> int:
    m = re.match(r'([A-Z]+)', ref)
    letters = m.group(1) if m else 'A'
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_workbook(path: str):
    z = zipfile.ZipFile(path)
    shared = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall(f'{{{NS}}}si'):
            shared.append(''.join(t.text or '' for t in si.iter(f'{{{NS}}}t')))

    for name in sorted(n for n in z.namelist() if n.startswith('xl/worksheets/sheet')):
        root = ET.fromstring(z.read(name))
        rows = []
        for row in root.iter(f'{{{NS}}}row'):
            cells = {}
            for c in row.findall(f'{{{NS}}}c'):
                kind = c.get('t')
                v = c.find(f'{{{NS}}}v')
                inline = c.find(f'{{{NS}}}is')
                if kind == 's' and v is not None and v.text is not None:
                    val = shared[int(v.text)]
                elif kind == 'inlineStr' and inline is not None:
                    val = ''.join(t.text or '' for t in inline.iter(f'{{{NS}}}t'))
                elif v is not None:
                    val = v.text or ''
                else:
                    val = ''
                cells[col_idx(c.get('r', 'A1'))] = val
            if cells:
                rows.append([cells.get(i, '') for i in range(max(cells) + 1)])
        yield name, rows


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    for path in sys.argv[1:]:
        for sheet, rows in read_workbook(path):
            width = max((len(r) for r in rows), default=0)
            print(f'### {path} :: {sheet}: {len(rows)} rows x {width} cols')
            for i, r in enumerate(rows, 1):
                print(i, '\t'.join(str(x).replace('\n', '\\n') for x in r), sep='\t')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
