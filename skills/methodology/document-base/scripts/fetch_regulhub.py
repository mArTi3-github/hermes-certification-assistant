#!/usr/bin/env python3
"""Сбор PDF с регуляторного хаба (regulhub.kaspersky.ru) для документов из реестра.

Шаг 1 — discovery: собирает ссылки /decree/ со страниц регуляторов.
Шаг 2 — fetch: по каждой ссылке скачивает PDF-кандидатов, извлекает текст,
          выбирает файл, где встречаются номер и год документа, и складывает
          <out>/<slug>/{doc.txt,meta.json}.

Использование:
    python3 fetch_regulhub.py discover links.json
    python3 fetch_regulhub.py fetch links.json out_dir report.json

Дальше .txt заводится в базу: kb add <out>/<slug>/doc.txt --id … --version …
"""
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from html import unescape
from pathlib import Path

BASE = "https://regulhub.kaspersky.ru"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
REGULATOR_PAGES = [
    "/regulators/gosudarstvennye-regulyatory/fstek",
    "/regulators/gosudarstvennye-regulyatory/fsb",
    "/regulators/postanovleniya-pravitelstva-rf/",
    "/regulators/ukazy-prezidenta-rf/",
    "/regulators/zakony-rf/",
]


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def discover(target: Path) -> None:
    links = []
    for page in REGULATOR_PAGES:
        try:
            html = get(BASE + page).decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            print(f"пропуск {page}: {exc}", file=sys.stderr)
            continue
        links += [unescape(m) for m in re.findall(r'href="(/decree/[^"#?]+)"', html)]
    links = sorted(set(links))
    target.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ссылок /decree/: {len(links)}")


def page_meta(html: str) -> dict:
    plain = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", plain)))
    cite = re.search(r"((?:Приказ|Постановление|Указ|Федеральный закон|Положение)[^.]{0,160}?"
                     r"№\s*[\d/]+[^.]{0,80}?от\s+\d{1,2}\s+[а-яё]+\s+\d{4})", text, re.I)
    title = re.search(r"«([^»]{20,300})»", text)
    changes = re.search(r"Информация о последних изменяющих документах\s*(.{0,400})", text)
    return {
        # ВНИМАНИЕ: cite с карточки — дата редакции/изменения, а не дата документа.
        "cite_on_page": cite.group(1) if cite else "",
        "title": title.group(1) if title else "",
        "changes": changes.group(1)[:300] if changes else "",
        "pdfs": sorted(set(re.findall(r'https://regulhub\.kaspersky\.ru/upload/[^"]+\.pdf', html))),
    }


def pdftext(path: Path) -> str:
    return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True,
                          text=True).stdout


def pick(pdfs: list[str], number: str, year: str, tmpdir: Path):
    """Возвращает (pdf, текст) для файла, где есть номер и год документа."""
    fallback = None
    for url in pdfs[:5]:
        try:
            data = get(url)
        except Exception:  # noqa: BLE001
            continue
        if len(data) < 20000:
            continue
        f = tmpdir / (hashlib.sha256(url.encode()).hexdigest()[:8] + ".pdf")
        f.write_bytes(data)
        text = pdftext(f)
        if not text.strip():
            continue
        hit = (not number or number in text) and (not year or year in text)
        if hit and len(text) > 3000:
            return f, text
        if fallback is None or len(text) > len(fallback[1]):
            fallback = (f, text)
    return fallback if fallback else (None, "")


def fetch(links_file: Path, out: Path, report_file: Path) -> None:
    slugs = json.loads(links_file.read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    report = []
    for link in slugs:
        slug = link.rsplit("/", 1)[-1]
        num = re.sub(r"\D", "", slug) or ""
        m_year = re.search(r"-(20\d\d)$", slug)
        year = m_year.group(1) if m_year else ""
        try:
            meta = page_meta(get(BASE + link).decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            report.append({"slug": slug, "error": str(exc)})
            continue
        d = out / slug
        d.mkdir(exist_ok=True)
        pdf, text = pick(meta["pdfs"], num, year, d)
        if pdf:
            (d / "doc.txt").write_text(text, encoding="utf-8")
            meta.update(chosen=pdf.name, chars=len(text))
            (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        report.append({"slug": slug, "chars": len(text), "cite_on_page": meta["cite_on_page"],
                       "pdfs": len(meta["pdfs"]), "changes": bool(meta["changes"])})
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in report:
        print(f"{r['slug']:24} {r.get('chars', 0):>7} симв.  {r.get('cite_on_page', '')[:60]}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    if sys.argv[1] == "discover":
        discover(Path(sys.argv[2]))
    else:
        fetch(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
