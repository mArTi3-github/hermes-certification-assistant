#!/usr/bin/env python3
"""Сборка HTML отчёта из Markdown с сохранением стиля уже существующей страницы.

Зачем: отчёт разработчика в комплекте часто уже имеет собственную вёрстку
(`report.html` с инлайновым `<style>`, шапкой `dl.meta`, боковым оглавлением
`nav.toc`). Правка такого HTML руками расходится с MD при следующей пересборке,
а генератор проверяющего даёт чужой вид. Скрипт берёт `<style>` из прежней
страницы и собирает страницу заново из Markdown: шапка из первых строк
`**Метка:** значение`, оглавление из заголовков `##`/`###`, тело — markdown,
вердиктные ячейки («Соответствует…») красятся в `v-good`/`v-warn`.

Использование:
    python3 md_to_package_html.py report.md report.html \
        --css-from old_report.html --kicker "…" --footer "…"
    python3 md_to_package_html.py report-internal.md report-internal.html \
        --css-from old_report.html --kicker "…" --footer "…"

Требуется модуль markdown (extensions: tables, fenced_code, toc).
"""
import argparse
import html as htmlmod
import re
import sys

import markdown


def extract_style(path: str) -> str:
    src = open(path, encoding="utf-8").read()
    m = re.search(r"<style[^>]*>.*?</style>", src, re.S)
    if not m:
        sys.exit(f"в {path} нет блока <style>: укажите файл со стилями отчёта")
    return m.group(0)


def inline(text: str) -> str:
    return markdown.markdown(text).removeprefix("<p>").removesuffix("</p>")


def toc_html(tokens) -> str:
    out = ["<ul>"]
    for t in tokens:
        if t["level"] > 3:
            continue
        out.append(f'<li><a href="#{t["id"]}">{t["html"]}</a>')
        if t.get("children"):
            out.append(toc_html(t["children"]))
        out.append("</li>")
    out.append("</ul>")
    return "\n".join(out)


def paint(m):
    attrs, inner = m.group(1), m.group(2)
    txt = re.sub(r"<[^>]+>", "", inner).strip()
    cls = None
    if txt.startswith("Соответствует частично"):
        cls = "v-warn"
    elif txt.startswith("Соответствует"):
        cls = "v-good"
    elif txt.startswith("Не соответствует"):
        cls = "v-bad"
    elif txt.startswith("Не применимо"):
        cls = "v-mixed"
    if not cls:
        return m.group(0)
    if "class=" in attrs:
        attrs = re.sub(r'class="([^"]*)"', lambda x: f'class="{x.group(1)} {cls}"', attrs)
    else:
        attrs += f' class="{cls}"'
    return f"<td{attrs}>{inner}</td>"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("out")
    ap.add_argument("--css-from", required=True, help="страница, из которой берётся <style>")
    ap.add_argument("--kicker", default="")
    ap.add_argument("--footer", default="")
    a = ap.parse_args()

    style = extract_style(a.css_from)
    lines = open(a.md, encoding="utf-8").read().split("\n")
    title = lines[0].lstrip("# ").strip()
    meta, i = [], 1
    while i < len(lines) and not lines[i].startswith("## "):
        m = re.match(r"^\*\*(.+?):\*\*\s*(.*)$", lines[i])
        if m:
            meta.append((m.group(1), m.group(2).strip()))
        i += 1

    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc"])
    body = md.convert("\n".join(lines[i:]))
    body = re.sub(r"<td([^>]*)>(.*?)</td>", paint, body, flags=re.S)
    meta_html = "".join(f"<dt>{k}</dt><dd>{inline(v)}</dd>" for k, v in meta)

    page = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{htmlmod.escape(title)}</title>
{style}
</head>
<body>
<div class="page">
  <header class="doc">
    <p class="kicker">{htmlmod.escape(a.kicker)}</p>
    <h1>{htmlmod.escape(title)}</h1>
    <dl class="meta">{meta_html}</dl>
  </header>
  <div class="wrap">
    <nav class="toc"><h2>Содержание</h2><div class="toc">
{toc_html(md.toc_tokens)}
</div>
</nav>
    <main>{body}</main>
  </div>
  <footer>{a.footer}</footer>
</div>
</body>
</html>
"""
    open(a.out, "w", encoding="utf-8").write(page)
    print(f"written: {a.out} {len(page)} chars")


if __name__ == "__main__":
    main()
