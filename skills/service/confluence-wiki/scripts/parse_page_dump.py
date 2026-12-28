#!/usr/bin/env python3
"""Разбор выгрузки Confluence из MCP wiki-management-system в читаемый текст.

Вход: файл, куда инструмент сохранил результат get_page_by_id (spillover-архив
Hermes или перенаправленный вывод). Формат — repr Python-словаря с одинарными
кавычками, телом страницы в body.export_view.value (HTML) и, возможно, обёрткой
<mcp-result-metadata>...</mcp-result-metadata> после словаря.

Выход: <файл>.txt с текстом страницы; таблицы развёрнуты в строки, ячейки
разделены « | ». Печатаются заголовок, размеры HTML и текста.

Запуск: python3 parse_page_dump.py <файл-выгрузки> [-o out.txt]
"""
import argparse
import ast
import re
import sys
from html.parser import HTMLParser

BLOCK_TAGS = ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "br", "table", "ul", "ol")
SKIP_TAGS = ("script", "style")


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag in BLOCK_TAGS:
            self.out.append("\n")
        if tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def extract_dict(raw: str) -> dict:
    start = raw.find("{'id':")
    if start < 0:
        raise SystemExit("не найдено начало словаря «{'id':» — файл не похож на выгрузку MCP")
    stop = raw.find("<mcp-result-metadata>")
    end = raw.rfind("}", 0, stop if stop > 0 else len(raw))
    return ast.literal_eval(raw[start:end + 1])


def html_to_text(html: str) -> str:
    parser = TextExtractor()
    parser.feed(html)
    text = "".join(parser.out)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dump", help="файл с результатом get_page_by_id")
    ap.add_argument("-o", "--out", help="путь итогового .txt (по умолчанию <dump>.txt)")
    args = ap.parse_args()

    with open(args.dump, encoding="utf-8") as f:
        raw = f.read()
    data = extract_dict(raw)
    body = (data.get("body") or {}).get("export_view", {}).get("value")
    if not body:
        raise SystemExit("в словаре нет body.export_view.value — проверь, что это выгрузка страницы, а не поиска")
    text = html_to_text(body)
    out = args.out or args.dump + ".txt"
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"title: {data.get('title')} | id: {data.get('id')}")
    print(f"HTML: {len(body)} симв. -> текст: {len(text)} симв., строк: {text.count(chr(10)) + 1}")
    print(f"сохранено: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
