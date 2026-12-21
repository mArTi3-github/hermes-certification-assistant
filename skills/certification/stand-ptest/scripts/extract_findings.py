#!/usr/bin/env python3
"""Извлекает находки из Markdown-отчёта Shannon в структурированный JSON.

Вход:  каталог воркспейса Shannon (~/.shannon/workspaces/<имя>) с Security-Assessment-Report.md
       (или прямая ссылка на .md-файл).
Выход: JSON {"meta": {...}, "findings": [{id, class, severity, title, owasp, location,
       auth_state, status, prerequisites, overview, impact, exploitation_steps,
       proof_of_impact, remediation}]}.

Скрипт не переводит и не меняет содержание — только разбирает разметку Markdown,
пропуская содержимое блоков кода (в них бывают строки, похожие на заголовки).
"""
import argparse
import json
import os
import re
import sys

CLASS_ORDER = ["injection", "xss", "authentication", "authorization", "ssrf"]


def class_of(vid: str) -> str:
    p = vid.split("-")[0].upper()
    return {
        "INJ": "injection",
        "XSS": "xss",
        "AUTH": "authentication",
        "AUTHZ": "authorization",
        "SSRF": "ssrf",
    }.get(p, p.lower())


def find_report(ws: str) -> str:
    if os.path.isfile(ws):
        return ws
    for name in ("Security-Assessment-Report.md",):
        p = os.path.join(ws, name)
        if os.path.isfile(p):
            return p
    cands = [f for f in os.listdir(ws) if f.lower().endswith(".md") and "report" in f.lower()]
    if cands:
        return os.path.join(ws, sorted(cands)[0])
    raise SystemExit(f"не найден Security-Assessment-Report.md в {ws}")


def parse(md_path: str):
    lines = open(md_path, encoding="utf-8", errors="replace").read().splitlines()
    n = len(lines)

    # --- метаданные из шапки отчёта (вне кода) ---
    in_code = False
    meta = {}
    summary_lines = []
    i = 0
    while i < n:
        line = lines[i]
        if line.strip().startswith("```"):
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue
        m = re.match(r"^- ([^:]+):\s*(.*)$", line.strip())
        if m and m.group(1) in ("Target", "Assessment Date", "Scope", "Exploitation",
                                 "Assessment Status", "Model"):
            meta[m.group(1).lower().replace(" ", "_")] = m.group(2).strip()
        if line.startswith("## Executive Summary"):
            j = i + 1
            buf = []
            while j < n and not lines[j].startswith("## "):
                buf.append(lines[j])
                j += 1
            summary_lines = [x for x in buf if x.strip() and not x.strip().startswith("- ")]
            i = j
            continue
        i += 1
    meta["summary_en"] = " ".join(x.strip() for x in summary_lines).strip()
    meta["report_path"] = os.path.abspath(md_path)

    # --- находки: заголовки "### <ID>: <title>" вне блоков кода ---
    in_code = False
    headings = []
    for idx, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"^###\s+([A-Z][A-Z0-9]{1,6}-\d{1,3}):\s+(.*\S)\s*$", line)
        if m:
            headings.append((idx, m.group(1), m.group(2).strip()))

    findings = []
    section_re = re.compile(r"^\*\*([A-Za-z][A-Za-z ]{1,40}):\*\*\s*(.*)$")

    for hi, (start, vid, title) in enumerate(headings):
        end = headings[hi + 1][0] if hi + 1 < len(headings) else n
        # не заходить в следующий раздел верхнего уровня (# ...), если до следующей находки далеко
        in_code = False
        end_lim = end
        for k in range(start + 1, end):
            s = lines[k].strip()
            if s.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            if re.match(r"^#\s+\S", lines[k]):
                end_lim = k
                break
        block = lines[start + 1:end_lim]

        sections = {}
        cur_name = None
        cur_lines = []
        for ln in block:
            sm = section_re.match(ln.strip()) if not ln.strip().startswith("```") else None
            if sm and sm.group(1).strip() in (
                "Summary", "Overview", "Impact", "Exploitation Steps",
                "Proof of Impact", "Remediation",
            ):
                if cur_name:
                    sections[cur_name] = "\n".join(cur_lines).strip()
                cur_name = sm.group(1).strip()
                cur_lines = [sm.group(2)] if sm.group(2).strip() else []
            else:
                if cur_name:
                    cur_lines.append(ln)
        if cur_name:
            sections[cur_name] = "\n".join(cur_lines).strip()

        summary = {}
        for ln in sections.get("Summary", "").splitlines():
            bm = re.match(r"^-\s+\*\*([^*]+):\*\*\s*(.*)$", ln.strip())
            if bm:
                summary[bm.group(1).strip().lower()] = bm.group(2).strip()

        sev = (summary.get("severity") or "").strip().lower()
        if sev not in ("critical", "high", "medium", "low"):
            sev = {"критический": "critical", "высокий": "high", "средний": "medium",
                   "низкий": "low"}.get(sev, sev or "unknown")

        findings.append({
            "id": vid,
            "class": class_of(vid),
            "severity": sev,
            "title": title,
            "owasp": summary.get("owasp", ""),
            "location": summary.get("vulnerable location", ""),
            "auth_state": summary.get("auth state", ""),
            "status": summary.get("status", ""),
            "prerequisites": summary.get("prerequisites", ""),
            "overview": sections.get("Overview", ""),
            "impact": sections.get("Impact", ""),
            "exploitation_steps": sections.get("Exploitation Steps", ""),
            "proof_of_impact": sections.get("Proof of Impact", ""),
            "remediation": sections.get("Remediation", ""),
        })
    return meta, findings


def check_against_collectors(ws: str, findings):
    """Сверяет множество ID с *_exploit_collector_renumbered.json в .shannon/deliverables."""
    if not os.path.isdir(ws):
        return None
    ddir = os.path.join(ws, ".shannon", "deliverables")
    if not os.path.isdir(ddir):
        return None
    collector_ids = set()
    for fn in sorted(os.listdir(ddir)):
        if fn.endswith("_exploit_collector_renumbered.json"):
            try:
                data = json.load(open(os.path.join(ddir, fn), encoding="utf-8"))
            except Exception:
                continue
            for item in data:
                vid = item.get("vulnerability_id") or item.get("id")
                if vid:
                    collector_ids.add(str(vid))
    if not collector_ids:
        return None
    md_ids = {f["id"] for f in findings}
    return {
        "collector_ids": len(collector_ids),
        "md_ids": len(md_ids),
        "only_in_md": sorted(md_ids - collector_ids),
        "only_in_collector": sorted(collector_ids - md_ids),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace", help="каталог воркспейса Shannon или путь к .md")
    ap.add_argument("-o", "--out", default=None, help="куда записать JSON (по умолчанию stdout)")
    ap.add_argument("--allow-mismatch", action="store_true",
                    help="не падать, если ID в MD и в collector-файлах расходятся")
    args = ap.parse_args()

    md = find_report(args.workspace)
    ws = args.workspace if os.path.isdir(args.workspace) else os.path.dirname(md)
    meta, findings = parse(md)

    if not findings:
        print("находки не найдены — проверьте, что отчёт Shannon в формате exploitation evidence", file=sys.stderr)
        sys.exit(3)

    findings.sort(key=lambda f: (CLASS_ORDER.index(f["class"]) if f["class"] in CLASS_ORDER else 99,
                                 f["id"]))
    meta["counts"] = {}
    for f in findings:
        meta["counts"].setdefault(f["severity"], 0)
        meta["counts"][f["severity"]] += 1
    meta["finding_count"] = len(findings)

    mismatch = check_against_collectors(ws, findings)
    if mismatch and (mismatch["only_in_md"] or mismatch["only_in_collector"]):
        print("ВНИМАНИЕ: ID в Markdown и collector-файлах расходятся: "
              f"только в MD {mismatch['only_in_md']}, только в collector {mismatch['only_in_collector']}",
              file=sys.stderr)
        if not args.allow_mismatch:
            sys.exit(4)
    meta["collector_check"] = mismatch

    out = {"meta": meta, "findings": findings}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"записано: {args.out}; находок {len(findings)}; "
              + ", ".join(f"{k}={v}" for k, v in sorted(meta['counts'].items())))
    else:
        print(text)


if __name__ == "__main__":
    main()
