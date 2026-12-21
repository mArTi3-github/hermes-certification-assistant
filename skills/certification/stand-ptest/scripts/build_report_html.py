#!/usr/bin/env python3
"""Собирает самотоятельный HTML-отчёт на русском из findings_ru.json.

Разделы:
  1. Титул, сводка (карточки по критичности, таблица класс × критичность, ключевые находки).
  2. Объём, методика и ограничения.
  3. Находки по классам: описание, предусловия, воздействие, шаги эксплуатации,
     доказательства (PoC), меры устранения, привязка к OWASP/WSTG.
  4. Приложение А — таблица недостатков по форме таблицы 6 методики ФСТЭК.
  5. Приложение Б — матрица WSTG (покрытие ИИ-агентом Shannon и привязка находок).

Скрипт не обращается к сети и не использует внешних ресурсов (CSS встроен).
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys

SEV_ORDER = ["critical", "high", "medium", "low"]
SEV_RU = {"critical": "Критический", "high": "Высокий", "medium": "Средний", "low": "Низкий"}
CLASS_RU = {
    "injection": "Инъекции",
    "xss": "Межсайтовый скриптинг (XSS)",
    "authentication": "Аутентификация",
    "authorization": "Авторизация",
    "ssrf": "SSRF (подделка серверных запросов)",
}
CLASS_ORDER = ["injection", "xss", "authentication", "authorization", "ssrf"]
CAT_RU = {
    "IDNT": "Управление учётными записями (WSTG-IDNT)",
    "ATHN": "Аутентификация (WSTG-ATHN)",
    "ATHZ": "Авторизация (WSTG-ATHZ)",
    "INPV": "Инъекции (WSTG-INPV)",
    "CLNT": "Клиентская часть (WSTG-CLNT)",
    "SESS": "Управление сессиями (WSTG-SESS)",
    "CRYP": "Криптография (WSTG-CRYP)",
}
CAT_ORDER = ["IDNT", "ATHN", "ATHZ", "INPV", "CLNT", "SESS", "CRYP"]
AUTH_RU = {
    "unauthenticated": "Без аутентификации",
    "authenticated": "Аутентифицированный пользователь",
    "authenticated as customer": "Аутентифицированный пользователь (клиент)",
    "authenticated as admin": "Аутентифицированный администратор",
}
STATUS_RU = {
    "exploited": "Эксплуатация подтверждена (PoC)",
    "confirmed": "Подтверждено",
}


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


def md_inline(s: str) -> str:
    """Инлайн-markdown -> HTML (после экранирования)."""
    s = esc(s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", s)
    return s


def md_to_html(text: str) -> str:
    """Минимальный безопасный рендер Markdown: код-блоки, абзацы, списки, заголовки, таблицы."""
    if not text:
        return ""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out, i, n = [], 0, len(lines)
    while i < n:
        line = lines[i]
        st = line.strip()
        if st.startswith("```"):
            lang = st[3:].strip()
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1  # закрывающий ```
            code = "\n".join(buf)
            cls = f' class="lang-{esc(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{esc(code)}</code></pre>")
            continue
        if not st:
            i += 1
            continue
        hm = re.match(r"^(#{1,4})\s+(.*)$", st)
        if hm:
            lvl = min(6, len(hm.group(1)) + 2)
            out.append(f"<h{lvl}>{md_inline(hm.group(2))}</h{lvl}>")
            i += 1
            continue
        # таблица markdown: строка с | и следующая разделительная
        if "|" in st and i + 1 < n and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            rows = [st]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(lines[i].strip())
                i += 1
            hdr = [c.strip() for c in rows[0].strip("|").split("|")]
            body = [[c.strip() for c in r.strip("|").split("|")] for r in rows[1:]]
            t = ["<table><thead><tr>" + "".join(f"<th>{md_inline(c)}</th>" for c in hdr) + "</tr></thead><tbody>"]
            for r in body:
                t.append("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            continue
        if re.match(r"^[-*]\s+", st):
            items = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]))
                i += 1
            out.append("<ul>" + "".join(f"<li>{md_inline(x)}</li>" for x in items) + "</ul>")
            continue
        if re.match(r"^\d+[.)]\s+", st):
            items = []
            while i < n and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]))
                i += 1
            out.append("<ol>" + "".join(f"<li>{md_inline(x)}</li>" for x in items) + "</ol>")
            continue
        if st.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>" + md_inline(" ".join(buf)) + "</blockquote>")
            continue
        # абзац: до пустой строки или до явного начала другого блока
        buf = [st]
        i += 1
        while i < n and lines[i].strip() and not lines[i].strip().startswith("```") \
                and not re.match(r"^(#{1,4}\s|\s*[-*]\s|\s*\d+[.)]\s|>)", lines[i].strip()):
            buf.append(lines[i].strip())
            i += 1
        out.append("<p>" + md_inline(" ".join(buf)) + "</p>")
    return "\n".join(out)


def plain_text(md: str, limit: int = 0) -> str:
    """Markdown -> плоский текст (для ячеек таблицы)."""
    if not md:
        return ""
    s = re.sub(r"```.*?```", " ", str(md), flags=re.S)
    s = re.sub(r"[`*_#>]+", "", s)
    s = re.sub(r"^\s*[-*]\s+", "", s, flags=re.M)
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip() + "…"
    return s


CSS = """
:root { --fg:#1c2430; --muted:#5a6774; --line:#d8dfe7; --bg:#ffffff; --soft:#f5f7fa;
        --crit:#b3261e; --high:#c8641a; --med:#8a6d00; --low:#2f6f3e; --acc:#1f4e79; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
       font-family:-apple-system,"Segoe UI",Roboto,"DejaVu Sans",Arial,sans-serif;
       font-size:15px; line-height:1.55; }
.wrap { max-width:1120px; margin:0 auto; padding:28px 28px 60px; }
h1 { font-size:27px; margin:0 0 6px; color:var(--acc); }
h2 { font-size:21px; margin:36px 0 12px; padding-bottom:6px; border-bottom:2px solid var(--acc); color:var(--acc); }
h3 { font-size:18px; margin:0 0 8px; }
h4 { font-size:16px; margin:14px 0 4px; }
.sub { color:var(--muted); font-size:14px; margin-bottom:18px; }
.meta { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:8px 22px;
        background:var(--soft); border:1px solid var(--line); border-radius:8px; padding:14px 18px; margin:14px 0 22px; }
.meta div b { color:var(--muted); font-weight:600; }
.cards { display:flex; flex-wrap:wrap; gap:10px; margin:14px 0 18px; }
.card { flex:1 1 130px; border:1px solid var(--line); border-radius:8px; padding:10px 14px; background:var(--soft); }
.card .n { font-size:26px; font-weight:700; display:block; line-height:1.2; }
.card .l { font-size:13px; color:var(--muted); }
.card.critical { border-left:5px solid var(--crit); } .card.critical .n { color:var(--crit); }
.card.high { border-left:5px solid var(--high); } .card.high .n { color:var(--high); }
.card.medium { border-left:5px solid var(--med); } .card.medium .n { color:var(--med); }
.card.low { border-left:5px solid var(--low); } .card.low .n { color:var(--low); }
table { border-collapse:collapse; width:100%; margin:10px 0 18px; font-size:13.5px; }
th, td { border:1px solid var(--line); padding:6px 9px; vertical-align:top; text-align:left; word-break:break-word; }
th { background:#eef2f7; font-weight:600; }
tr.sev-critical td.sev { color:var(--crit); font-weight:600; }
tr.sev-high td.sev { color:var(--high); font-weight:600; }
tr.sev-medium td.sev { color:var(--med); font-weight:600; }
tr.sev-low td.sev { color:var(--low); font-weight:600; }
.toc { background:var(--soft); border:1px solid var(--line); border-radius:8px; padding:12px 18px; margin:16px 0 26px; }
.toc ul { margin:4px 0 8px; padding-left:20px; } .toc a { color:var(--acc); text-decoration:none; }
.toc a:hover { text-decoration:underline; }
.finding { border:1px solid var(--line); border-radius:8px; padding:18px 20px; margin:18px 0 24px;
           page-break-inside:avoid; }
.finding .head { display:flex; flex-wrap:wrap; align-items:baseline; gap:10px; margin-bottom:6px; }
.badge { display:inline-block; padding:2px 9px; border-radius:10px; font-size:12px; font-weight:700; color:#fff; white-space:nowrap; }
.badge.critical { background:var(--crit); } .badge.high { background:var(--high); }
.badge.medium { background:var(--med); } .badge.low { background:var(--low); }
.fmeta { font-size:13px; color:var(--muted); margin:0 0 10px; }
.fmeta b { color:var(--fg); font-weight:600; }
.finding h4 { color:var(--acc); border-bottom:1px solid var(--line); padding-bottom:2px; }
pre { background:#f2f5f8; border:1px solid var(--line); border-radius:6px; padding:10px 12px;
      overflow-x:auto; font-size:12.5px; line-height:1.45; white-space:pre-wrap; word-break:break-word; }
code { font-family:"DejaVu Sans Mono",Consolas,monospace; font-size:12.5px; background:#f2f5f8; padding:1px 4px; border-radius:3px; }
pre code { background:none; padding:0; }
blockquote { margin:8px 0; padding:6px 12px; border-left:3px solid var(--line); color:var(--muted); }
.note { background:#fff8e6; border:1px solid #e8d38a; border-radius:6px; padding:10px 14px; font-size:13.5px; margin:12px 0; }
.small { font-size:12.5px; color:var(--muted); }
.anchor { scroll-margin-top:16px; }
.ok { color:var(--low); } .warn { color:var(--high); }
@media print {
  .wrap { max-width:none; padding:0; }
  h2 { page-break-after:avoid; } .finding, tr { page-break-inside:avoid; }
  .toc { display:none; }
  a { color:inherit; text-decoration:none; }
}
"""


def badge(sev: str) -> str:
    ru = SEV_RU.get(sev, sev or "—")
    return f'<span class="badge {esc(sev)}">{esc(ru)}</span>'


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("findings", help="findings_ru.json (после translate_findings.py)")
    ap.add_argument("-o", "--out", required=True, help="куда записать HTML")
    ap.add_argument("--wstg-catalog", default=os.path.join(here, "..", "assets", "wstg-checks.json"))
    ap.add_argument("--title", default="Отчёт о тестировании на проникновение")
    ap.add_argument("--shannon-version", default="3.7.0")
    ap.add_argument("--product", default="", help="название продукта (для титула)")
    ap.add_argument("--version", dest="product_version", default="", help="версия продукта")
    args = ap.parse_args()

    data = json.load(open(args.findings, encoding="utf-8"))
    meta = data.get("meta", {})
    findings = data.get("findings", [])
    catalog = json.load(open(args.wstg_catalog, encoding="utf-8"))
    checks_by_id = {c["id"]: c for c in catalog["checks"]}

    if not findings:
        print("в findings_ru.json нет находок", file=sys.stderr)
        sys.exit(2)
    missing_ru = [f["id"] for f in findings if not f.get("title")]
    if missing_ru:
        print(f"ВНИМАНИЕ: у {len(missing_ru)} находок нет русского title (перевод не завершён?): {missing_ru[:5]}", file=sys.stderr)

    counts = {s: sum(1 for f in findings if f.get("severity") == s) for s in SEV_ORDER}
    other = sum(1 for f in findings if f.get("severity") not in SEV_ORDER)
    classes_present = [c for c in CLASS_ORDER if any(f.get("class") == c for f in findings)]
    for c in sorted({f.get("class") for f in findings}):
        if c not in CLASS_ORDER:
            classes_present.append(c)

    product = args.product or "веб-приложение"
    if args.product_version:
        product += f" {args.product_version}"
    target = meta.get("target", "")
    date_str = meta.get("assessment_date", "")
    today = dt.date.today().isoformat()

    # ---------- титул и сводка ----------
    h = []
    h.append("<!DOCTYPE html>")
    h.append('<html lang="ru"><head><meta charset="utf-8">')
    h.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    h.append(f"<title>{esc(args.title)} — {esc(product)}</title>")
    h.append(f"<style>{CSS}</style></head><body><div class=\"wrap\">")

    h.append(f'<h1>{esc(args.title)}</h1>')
    h.append(f'<div class="sub">Объект оценки: <b>{esc(product)}</b>'
             + (f' · стенд: <code>{esc(target)}</code>' if target else "")
             + "</div>")
    h.append('<div class="meta">')
    h.append(f"<div><b>Инструмент:</b> Shannon {esc(args.shannon_version)} (KeygraphHQ, OSS, AGPL-3.0)</div>")
    if meta.get("model"):
        h.append(f"<div><b>Модель ИИ:</b> <code>{esc(meta.get('model'))}</code></div>")
    if date_str:
        h.append(f"<div><b>Дата тестирования:</b> {esc(date_str)}</div>")
    h.append(f"<div><b>Дата отчёта:</b> {esc(today)}</div>")
    if meta.get("scope"):
        h.append(f"<div><b>Классы проверок:</b> {esc(meta.get('scope'))}</div>")
    h.append(f"<div><b>Находок:</b> {len(findings)} (все — с подтверждающей эксплуатацией)</div>")
    h.append("</div>")

    # оглавление
    h.append('<div class="toc"><b>Содержание</b><ul>')
    h.append('<li><a href="#summary">Краткая сводка</a></li>')
    h.append('<li><a href="#scope">Объём, методика и ограничения</a></li>')
    h.append('<li><a href="#findings">Находки</a><ul>')
    for c in classes_present:
        fid = f"class-{c}"
        h.append(f'<li><a href="#{fid}">{esc(CLASS_RU.get(c, c))}</a> '
                 f'<span class="small">({sum(1 for f in findings if f.get("class") == c)})</span></li>')
    h.append("</ul></li>")
    h.append('<li><a href="#appendix-a">Приложение А. Таблица недостатков (форма таблицы 6 методики)</a></li>')
    h.append('<li><a href="#appendix-b">Приложение Б. Матрица OWASP WSTG</a></li>')
    h.append("</ul></div>")

    # сводка
    h.append('<h2 id="summary" class="anchor">Краткая сводка</h2>')
    h.append('<div class="cards">')
    for s in SEV_ORDER:
        if counts[s] or s in ("critical", "high"):
            h.append(f'<div class="card {s}"><span class="n">{counts[s]}</span>'
                     f'<span class="l">{SEV_RU[s]}</span></div>')
    h.append(f'<div class="card"><span class="n">{len(findings)}</span><span class="l">Всего находок</span></div>')
    h.append("</div>")
    if meta.get("summary_ru"):
        h.append(f'<p>{md_inline(meta["summary_ru"])}</p>')
    elif meta.get("summary_en"):
        h.append('<div class="note">Сводка ещё не переведена — текстовый перевод (meta.summary_ru) '
                 'отсутствует в JSON.</div>')

    # таблица класс × критичность
    h.append("<h3>Распределение находок по классам и критичности</h3>")
    h.append("<table><thead><tr><th>Класс</th>" + "".join(f"<th>{SEV_RU[s]}</th>" for s in SEV_ORDER)
             + "<th>Всего</th></tr></thead><tbody>")
    for c in classes_present:
        row = [f for f in findings if f.get("class") == c]
        h.append(f"<tr><td>{esc(CLASS_RU.get(c, c))}</td>"
                 + "".join(f"<td>{sum(1 for f in row if f.get('severity') == s)}</td>" for s in SEV_ORDER)
                 + f"<td><b>{len(row)}</b></td></tr>")
    h.append("<tr><td><b>Итого</b></td>"
             + "".join(f"<td><b>{counts[s]}</b></td>" for s in SEV_ORDER)
             + f"<td><b>{len(findings)}</b></td></tr></tbody></table>")

    crit = [f for f in findings if f.get("severity") == "critical"]
    if crit:
        h.append("<h3>Критические находки</h3><ul>")
        for f in crit:
            h.append(f'<li><a href="#{esc(f["id"])}"><b>{esc(f["id"])}</b></a> — '
                     f'{md_inline(f.get("title", ""))}</li>')
        h.append("</ul>")

    # объём и ограничения
    h.append('<h2 id="scope" class="anchor">Объём, методика и ограничения</h2>')
    h.append("<p>Тестирование выполнено автоматическим ИИ-пентестером <b>Shannon</b> "
             f"({esc(args.shannon_version)}, открытая OSS-версия KeygraphHQ) на предоставленном стенде "
             "с исходными кодами объекта оценки (режим «белого ящика») и подтверждением находок "
             "эксплуатацией по живому приложению. Находка включается в отчёт только при наличии "
             "воспроизводимого доказательства эксплуатации (принцип «no exploit — no report»).</p>")
    h.append("<p><b>Покрываемые классы (OSS-версия):</b> " + esc(meta.get("scope") or
             "аутентификация, авторизация, инъекции, XSS, SSRF") + ".</p>")
    h.append('<div class="note"><b>Ограничения:</b> OSS-версия Shannon проверяет пять классов '
             'уязвимостей и не заменяет полный ручной пентест по OWASP WSTG: бизнес-логика, '
             'конфигурация, заимствованные компоненты и иные классы в объём автоматической проверки '
             'не входят. Результаты ИИ-анализа требуют верификации специалистом; отчёт является '
             'материалом разработчика по п. 2.3 д) методики выявления уязвимостей и НДВ. '
             'Полный комплект свидетельств (журналы работы, конфигурации запуска, артефакты) '
             'хранится в воркспейсе Shannon.</div>')

    # находки
    h.append('<h2 id="findings" class="anchor">Находки</h2>')
    for c in classes_present:
        cname = CLASS_RU.get(c, c)
        h.append(f'<h3 id="class-{esc(c)}" class="anchor">{esc(cname)}</h3>')
        for f in [x for x in findings if x.get("class") == c]:
            fid = esc(f["id"])
            sev = f.get("severity", "")
            h.append(f'<section class="finding" id="{fid}">')
            h.append(f'<div class="head">{badge(sev)}<h3>{esc(f["id"])}. {md_inline(f.get("title", ""))}</h3></div>')
            md = []
            if f.get("location"):
                md.append(f"<b>Расположение:</b> {md_inline(f['location'])}")
            if f.get("owasp"):
                md.append(f"<b>OWASP:</b> {esc(f['owasp'])}")
            if f.get("auth_state"):
                a = str(f["auth_state"]).strip()
                md.append(f"<b>Состояние аутентификации:</b> {esc(AUTH_RU.get(a.lower(), a))}")
            if f.get("status"):
                s = str(f["status"]).strip()
                md.append(f"<b>Статус:</b> {esc(STATUS_RU.get(s.lower(), s))}")
            if f.get("wstg"):
                links = []
                for wid in f["wstg"]:
                    nm = checks_by_id.get(wid, {}).get("name", "")
                    links.append(f'<code title="{esc(nm)}">{esc(wid)}</code>')
                md.append("<b>WSTG:</b> " + ", ".join(links))
            if md:
                h.append('<div class="fmeta">' + " · ".join(md) + "</div>")
            blocks = [
                ("Описание", "overview"),
                ("Предусловия", "prerequisites"),
                ("Воздействие", "impact"),
                ("Шаги эксплуатации", "exploitation_steps"),
                ("Доказательства (PoC)", "proof_of_impact"),
                ("Меры устранения", "remediation"),
            ]
            for title, key in blocks:
                val = f.get(key, "")
                if val and str(val).strip():
                    h.append(f"<h4>{title}</h4>")
                    h.append(md_to_html(str(val)))
            h.append("</section>")

    # приложение А: таблица 6
    h.append('<h2 id="appendix-a" class="anchor">Приложение А. Таблица недостатков '
             '(по форме таблицы 6 методики)</h2>')
    h.append('<p class="small">Форма столбцов соответствует таблице 6 «Методики выявления уязвимостей '
             'и недекларированных возможностей в программном обеспечении». '
             'Графа «Вердикт испытательной лаборатории» в материалах разработчика не заполняется; '
             'графа «Принятые разработчиком меры» отражает рекомендации отчёта и подлежит '
             'уточнению разработчиком по факту устранения.</p>')
    h.append("<table><thead><tr>"
             "<th>№ п/п</th><th>Наименование недостатка</th><th>Наименование компонента ОО</th>"
             "<th>Принятые разработчиком меры по устранению недостатка</th>"
             "<th>Вердикт испытательной лаборатории о корректности устранения недостатка</th>"
             "</tr></thead><tbody>")
    for i, f in enumerate(findings, 1):
        title = f"{f['id']}. {plain_text(f.get('title', ''))}"
        comp = plain_text(f.get("location", ""), 180) or "—"
        remark = plain_text(f.get("remediation", ""), 420) or "—"
        h.append(f"<tr><td>{i}</td><td>{esc(title)}</td><td>{esc(comp)}</td>"
                 f"<td>{esc(remark)}</td><td>—</td></tr>")
    h.append("</tbody></table>")

    # приложение Б: WSTG
    h.append('<h2 id="appendix-b" class="anchor">Приложение Б. Матрица OWASP WSTG</h2>')
    h.append('<p class="small">Сопоставление выполнено с каталогом проверок OWASP WSTG и носит '
             'справочный характер: «Проверяется Shannon» означает, что область входит в один из пяти '
             'классов OSS-версии, а не подтверждение полноты ручной проверки WSTG. '
             'Статус «Выявлено» указывает ID находок данного отчёта.</p>')
    mapped = {}
    for f in findings:
        for wid in f.get("wstg") or []:
            mapped.setdefault(wid, []).append(f["id"])
    by_cat = {c: [] for c in CAT_ORDER}
    for chk in catalog["checks"]:
        by_cat.setdefault(chk["cat"], []).append(chk)
    cov_ru = {"covered": "Проверяется Shannon", "partial": "Частично (класс агента)", "out": "Вне покрытия OSS"}
    h.append("<table><thead><tr><th>ID</th><th>Проверка WSTG</th>"
             "<th>Покрытие ИИ-агентом</th><th>Находки</th></tr></thead><tbody>")
    for cat in CAT_ORDER + sorted(c for c in by_cat if c not in CAT_ORDER):
        items = by_cat.get(cat) or []
        if not items:
            continue
        h.append(f'<tr><td colspan="4"><b>{esc(CAT_RU.get(cat, cat))}</b></td></tr>')
        for chk in items:
            links = mapped.get(chk["id"], [])
            if links:
                st = f'<b>Выявлено:</b> ' + ", ".join(f'<a href="#{esc(x)}">{esc(x)}</a>' for x in links)
                cls = "ok"
            else:
                st = esc(cov_ru.get(chk.get("shannon", "out"), chk.get("shannon", "")))
                cls = "small"
            h.append(f'<tr><td><code>{esc(chk["id"])}</code></td><td>{esc(chk["name"])}</td>'
                     f'<td class="{cls}">{st}</td>'
                     f'<td>{"—" if not links else esc(", ".join(links))}</td></tr>')
    h.append("</tbody></table>")

    h.append('<p class="small">Отчёт сформирован автоматически скриптом '
             'build_report_html.py из результатов Shannon; дата формирования '
             f'{esc(today)}.</p>')
    h.append("</div></body></html>")

    out_html = "\n".join(h)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(out_html)
    print(f"записано: {args.out} ({len(out_html)} байт); находок {len(findings)}; "
          + ", ".join(f"{SEV_RU[s].lower()}={counts[s]}" for s in SEV_ORDER))


if __name__ == "__main__":
    main()
