#!/usr/bin/env python3
"""Сверка таблиц HTML-отчёта: число ячеек в строке равно числу заголовков.

Зачем: генератор отчёта нередко выводит <td> безусловно, а <th> — только в одной из
версий (публичной или внутренней). Внешне это выглядит как «столбец без заголовка»
и замечается только тем, кто помнит, что там было; проверка ловит это сразу и по всем
таблицам, включая те, что на десять колонок.

usage: check-html-tables.py REPORT.html [REPORT2.html ...]
выход: 0 — несоответствий нет, 1 — есть (список печатается).
"""
import re
import sys


def tables(src):
    return re.findall(r"<table\b.*?</table>", src, re.S)


def main(paths):
    if any(p in ("-h", "--help") for p in paths):
        print(__doc__.strip())
        return 0
    if not paths:
        print(__doc__.strip())
        return 2
    bad = 0
    for path in paths:
        with open(path, encoding="utf-8") as f:
            src = f.read()
        tabs = tables(src)
        local = 0
        for i, tab in enumerate(tabs, 1):
            rows = re.findall(r"<tr\b.*?</tr>", tab, re.S)
            if not rows:
                continue
            head = len(re.findall(r"<th\b", rows[0]))
            if head == 0:
                print(f"{path}: таблица {i}: нет строки заголовков (<th>)")
                local += 1
            for j, row in enumerate(rows[1:], 2):
                cells = len(re.findall(r"<td\b", row))
                if cells != head:
                    print(f"{path}: таблица {i}, строка {j}: th={head}, td={cells}")
                    local += 1
        print(f"{path}: таблиц {len(tabs)}, несоответствий {local}")
        bad += local
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
