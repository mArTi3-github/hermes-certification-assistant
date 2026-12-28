#!/usr/bin/env python3
"""Сверка вёрстки README профиля без GitHub (stdlib; pandoc — если есть в PATH).

    python3 verify_readme_layout.py <README.md> [--labels "Описание,Вход,Выход,Алгоритм работы,Пример промпта"]

Что проверяет:
  * якоря `](#…)` по slug-правилу GitHub (уровень заголовка на slug не влияет);
  * существование файлов относительных ссылок;
  * одинаковое число колонок в строках markdown-таблиц;
  * раздел «Скиллы профиля»: число `---` между скиллами, пустые строки вокруг них,
    у каждой метки-подписи нет точки в конце, порядок меток внутри подраздела скилла;
    метка «Пример промпта» необязательна (у служебных скиллов поля может не быть);
  * рендер pandoc gfm (если pandoc установлен): `<hr />` столько же, `<h4>` в разделе нет.

Коды возврата: 0 — замечаний нет; 1 — есть список в stdout; 2 — файл не найден.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_LABELS = ["Описание", "Вход", "Выход", "Алгоритм работы", "Пример промпта"]
OPTIONAL_LABELS = {"Пример промпта"}
SECTION_TITLE = "Скиллы профиля"
SKILL_HEADING = re.compile(r"^### ([a-z0-9-]+(?:/[a-z0-9-]+)+)\s*$")


def slug(text: str) -> str:
    """Slug GitHub: нижний регистр, пунктуация выкинута, пробелы → дефис."""
    out = "".join(ch for ch in text.strip().lower() if ch.isalnum() or ch in " _-")
    return out.replace(" ", "-")


def check_anchors(lines: list[str], issues: list[str]) -> None:
    slugs: dict[str, int] = {}
    for line in lines:
        m = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if m:
            key = slug(m.group(1))
            slugs[key] = slugs.get(key, 0) + 1
    for key, count in slugs.items():
        if count > 1:
            issues.append(f"дубль slug заголовка: #{key} ({count} раза)")
    text = "\n".join(lines)
    anchors = re.findall(r"\]\(#([^)\s]+)\)", text)
    missing = sorted({a for a in anchors if a not in slugs})
    for a in missing:
        issues.append(f"якорь #{a} не находит заголовок")
    print(f"якорей: {len(anchors)}, заголовков: {len(slugs)}, не разрешилось: {len(missing)}")


def check_relative_links(lines: list[str], base: Path, issues: list[str]) -> None:
    text = "\n".join(lines)
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    rel = [l for l in links if not l.startswith(("http://", "https://", "mailto:", "#"))]
    bad = 0
    for link in rel:
        target = link.split("#", 1)[0]
        if target and not (base / target).exists():
            issues.append(f"относительная ссылка не существует: {link}")
            bad += 1
    print(f"относительных ссылок: {len(rel)}, битых: {bad}")


def check_tables(lines: list[str], issues: list[str]) -> None:
    i = 0
    tables = 0
    while i < len(lines):
        if lines[i].startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1]):
            tables += 1
            cols = lines[i].count("|")
            j = i
            while j < len(lines) and lines[j].startswith("|"):
                if lines[j].count("|") != cols:
                    issues.append(f"строка {j + 1}: колонок {lines[j].count('|') - 1}, в шапке {cols - 1}")
                j += 1
            i = j
        else:
            i += 1
    print(f"таблиц: {tables}")


def check_skill_section(lines: list[str], labels: list[str], issues: list[str]) -> int:
    start = next((i for i, l in enumerate(lines) if l.strip() == f"## {SECTION_TITLE}"), None)
    if start is None:
        issues.append(f"раздел «## {SECTION_TITLE}» не найден")
        return 0
    # Конец раздела — `## `, внутри которого (до следующего `## `) нет ни одного заголовка
    # скилла `### <категория>/<имя>`. Между `## Категория` и первым скиллом может быть
    # вводный текст или таблица (`### Карта «проверка → скилл»`), поэтому смотреть только на
    # соседнюю непустую строку нельзя.
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if not lines[j].startswith("## "):
            continue
        k = j + 1
        has_skill = False
        while k < len(lines) and not lines[k].startswith("## "):
            if SKILL_HEADING.match(lines[k]):
                has_skill = True
                break
            k += 1
        if has_skill:
            continue  # это заголовок категории внутри раздела
        end = j
        break
    section = lines[start + 1:end]

    categories = 0
    skills = 0
    rules = 0
    blocks: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for idx, line in enumerate(section):
        if line.startswith("## "):
            categories += 1
            current = None
            continue
        m = SKILL_HEADING.match(line)
        if m:
            skills += 1
            current = (m.group(1), [])
            blocks.append(current)
            continue
        if line.strip() == "---":
            rules += 1
            before = section[idx - 1] if idx > 0 else ""
            after = section[idx + 1] if idx + 1 < len(section) else ""
            if before.strip() or after.strip():
                issues.append(f"раздел, строка {start + idx + 2}: вокруг `---` нужны пустые строки")
            continue
        if current is not None:
            current[1].append(line)
        if re.match(r"^\*\*[^*]+\.\*\*", line.strip()):
            issues.append(f"раздел, строка {start + idx + 2}: метка с точкой в конце: {line.strip()[:60]}")

    expected_rules = max(skills - categories, 0)
    print(f"раздел: категорий {categories}, скиллов {skills}, `---` {rules} (ожидалось {expected_rules})")
    if rules != expected_rules:
        issues.append(f"`---` в разделе: {rules}, ожидалось {expected_rules} (по одному между соседями в категории)")

    for name, body in blocks:
        positions = []
        for label in labels:
            try:
                positions.append(body.index(f"**{label}**"))
            except ValueError:
                if label not in OPTIONAL_LABELS:
                    issues.append(f"{name}: нет метки **{label}**")
                positions.append(-1)
        found = [p for p in positions if p >= 0]
        if found != sorted(found):
            issues.append(f"{name}: порядок меток нарушен (ожидается {' → '.join(labels)})")
    return expected_rules


def check_pandoc(path: Path, expected_rules: int, issues: list[str]) -> None:
    exe = shutil.which("pandoc")
    if not exe:
        print("pandoc: не установлен, рендер пропущен")
        return
    res = subprocess.run([exe, "-f", "gfm", "-t", "html", str(path)], capture_output=True, text=True)
    if res.returncode:
        issues.append(f"pandoc упал: {res.stderr.strip()[:200]}")
        return
    html = res.stdout
    hrs = html.count("<hr />")
    h4 = html.count("<h4")
    print(f"pandoc: <hr /> {hrs} (ожидалось {expected_rules}), <h4> {h4}")
    if hrs != expected_rules:
        issues.append(f"pandoc: <hr /> {hrs}, ожидалось {expected_rules}")
    if h4:
        issues.append(f"pandoc: в документе {h4} заголовков <h4> — скиллы должны быть ###")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("readme", nargs="?", default="README.md")
    parser.add_argument("--labels", default=",".join(DEFAULT_LABELS))
    args = parser.parse_args()
    path = Path(args.readme)
    if not path.exists():
        print(f"файл не найден: {path}", file=sys.stderr)
        return 2
    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    lines = path.read_text(encoding="utf-8").split("\n")
    issues: list[str] = []
    check_anchors(lines, issues)
    check_relative_links(lines, path.parent, issues)
    check_tables(lines, issues)
    expected_rules = check_skill_section(lines, labels, issues)
    check_pandoc(path, expected_rules, issues)
    if issues:
        print(f"замечаний: {len(issues)}")
        for item in issues:
            print(" - " + item)
        return 1
    print("замечаний нет")
    return 0


if __name__ == "__main__":
    sys.exit(main())
