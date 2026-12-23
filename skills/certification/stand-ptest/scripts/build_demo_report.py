#!/usr/bin/env python3
"""Пошаговый HTML-отчёт «воспроизведение находки в браузере» из JSON-спецификации шагов.

Зачем: показать (заказчику/проверяющему) как находка воспроизводится руками в браузере —
шаг за шагом, с payload, скриншотами и подтверждением последствий. HTML самодостаточный:
CSS встроен, скриншоты в base64, внешних ресурсов нет.

Спецификация (--spec, JSON):
{
  "title": "...",
  "subtitle": "...",
  "chips": ["Critical · CWE-79", "стенд ...", "роли: ..."],
  "intro_html": "<p>...HTML...</p>",          // необязательно: что демонстрируется
  "steps": [
    {"n": "0", "title": "...", "text": "<p>HTML</p>", "img": "00-start.png",
     "cap": "подпись к скриншоту", "code": "<payload>", "codecap": "подпись к коду"}
  ],
  "outro_html": "<h2>...</h2>..."               // необязательно: проверки API, уборка
}

Поля text/intro_html/outro_html вставляются как HTML (экранируйте данные сами);
поле code экранируется скриптом. Скриншоты берутся из каталога --shots по имени файла.

Запуск:
  /usr/bin/python3 scripts/build_demo_report.py --spec steps.json --shots <каталог> \
      --out output/<продукт>_<находка>_browser_demo.html
"""
import argparse
import base64
import html
import json
import sys
from pathlib import Path

CSS = """
:root { --fg:#1a2332; --mut:#5b6b7f; --line:#dde4ec; --card:#ffffff; --bg:#f4f6f9;
        --acc:#0f62fe; --crit:#b3261e; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
       font:15px/1.6 -apple-system,'Segoe UI',Roboto,'PT Sans',Arial,sans-serif; }
.wrap { max-width:1080px; margin:0 auto; padding:32px 20px 64px; }
header.hero { background:linear-gradient(135deg,#101828,#1f2c44); color:#fff; border-radius:14px;
              padding:28px 30px; margin-bottom:28px; }
header.hero h1 { margin:0 0 10px; font-size:26px; line-height:1.3; }
header.hero .sub { color:#c6d2e3; font-size:14px; }
.chips { margin-top:14px; display:flex; flex-wrap:wrap; gap:8px; }
.chip { background:rgba(255,255,255,.12); border:1px solid rgba(255,255,255,.22);
        border-radius:20px; padding:3px 12px; font-size:12.5px; color:#e8eef7; }
h2 { font-size:20px; margin:34px 0 12px; padding-top:10px; border-top:1px solid var(--line); }
h2:first-of-type { border-top:0; margin-top:8px; }
.step { background:var(--card); border:1px solid var(--line); border-radius:12px;
        padding:20px 22px; margin:18px 0; }
.step h3 { margin:0 0 10px; font-size:17px; }
.stepnum { background:var(--acc); color:#fff; border-radius:6px; padding:2px 9px;
           font-size:13px; margin-right:6px; vertical-align:2px; }
figure.shot { margin:14px 0 4px; }
figure.shot img { width:100%; border:1px solid var(--line); border-radius:8px; display:block; }
figcaption { font-size:12.5px; color:var(--mut); margin-top:6px; }
figure.code { margin:12px 0; }
figure.code pre { background:#0e1726; color:#d7e3f4; border-radius:8px; padding:12px 14px;
                  overflow-x:auto; font-size:12.5px; line-height:1.5; }
.codecap { font-size:12.5px; color:var(--mut); margin-bottom:4px; }
.callout { border-left:4px solid var(--acc); background:#eaf1ff; border-radius:0 10px 10px 0;
           padding:12px 16px; margin:14px 0; }
.callout.warn { border-color:var(--crit); background:#fdeceb; }
.callout.ok { border-color:#1e7d32; background:#e9f5ec; }
table { border-collapse:collapse; width:100%; background:var(--card); font-size:14px; }
th,td { border:1px solid var(--line); padding:8px 12px; text-align:left; vertical-align:top; }
th { background:#eef2f7; }
code { background:#eceff4; border-radius:4px; padding:1px 5px; font-size:13px;
       font-family:'JetBrains Mono',Consolas,Menlo,monospace; }
pre code { background:none; padding:0; }
footer { color:var(--mut); font-size:12.5px; margin-top:36px; }
"""


def img64(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def code_block(text: str, cap: str = "") -> str:
    inner = f'<div class="codecap">{html.escape(cap)}</div>' if cap else ""
    return f'<figure class="code">{inner}<pre><code>{html.escape(text)}</code></pre></figure>'


def build(spec: dict, shots: Path) -> str:
    chips = "".join(f'<span class="chip">{html.escape(str(c))}</span>' for c in spec.get("chips", []))
    steps_html = []
    for s in spec["steps"]:
        n = html.escape(str(s["n"]))
        parts = [f'<section class="step" id="step{n}">',
                 f'<h3><span class="stepnum">Шаг {n}</span> {html.escape(s["title"])}</h3>',
                 s.get("text", "")]
        if s.get("code"):
            parts.append(code_block(s["code"], s.get("codecap", "")))
        if s.get("img"):
            parts.append(f'<figure class="shot"><img src="{img64(shots / s["img"])}" alt="Шаг {n}">'
                         f'<figcaption>{html.escape(s.get("cap", ""))}</figcaption></figure>')
        parts.append('</section>')
        steps_html.append("\n".join(parts))

    title = html.escape(spec.get("title", "Отчёт о воспроизведении находки"))
    subtitle = html.escape(spec.get("subtitle", ""))
    intro = spec.get("intro_html", "")
    outro = spec.get("outro_html", "")
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header class="hero">
  <h1>{title}</h1>
  <div class="sub">{subtitle}</div>
  <div class="chips">{chips}</div>
</header>
{intro}
{''.join(steps_html)}
{outro}
</div>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="Пошаговый HTML-отчёт воспроизведения находки")
    ap.add_argument("--spec", required=True, help="JSON со шагами (title, chips, steps, ...)")
    ap.add_argument("--shots", required=True, help="каталог со скриншотами (имена из шагов)")
    ap.add_argument("--out", required=True, help="куда записать HTML")
    a = ap.parse_args()

    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    shots = Path(a.shots)
    if not shots.is_dir():
        sys.exit(f"нет каталога скриншотов: {shots}")
    missing = [s["img"] for s in spec.get("steps", []) if s.get("img") and not (shots / s["img"]).exists()]
    if missing:
        sys.exit(f"отсутствуют скриншоты: {missing}")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(spec, shots), encoding="utf-8")
    print(f"OK {out} {out.stat().st_size} байт, шагов: {len(spec.get('steps', []))}")


if __name__ == "__main__":
    main()
