#!/usr/bin/env python3
"""Mechanical sanity checks for a PT SIEM XP correlation rule file.

Usage: python3 check_rule.py <file.rule>

Checks that need no PTSIEMSDK:
  * brace / paren / bracket balance outside comments and string literals
  * the `rule` directive line, its quantifier and its name casing
  * `$`-variables used on the right-hand side of an assignment inside an `on`
    block that were never assigned there -> silently empty fields in the
    correlation event (broken alert.key / aggregation key)
  * `$`-variables used in `emit` that no `on` block fills

Exit code 1 when a hard problem is found, 0 otherwise. Notes are printed for
semantic traps (open-ended quantifier, timer delay) that need human review.
"""
import re
import sys

BUILTINS = {"correlation_name"}


def strip_noise(text: str) -> str:
    """Drop comments and blank string contents so counting is meaningful."""
    out = []
    for line in text.splitlines():
        line = re.sub(r'"[^"]*"', '""', line)
        out.append(line.split("#", 1)[0])
    return "\n".join(out)


def block(code: str, head: str):
    """Return the body of `<head> { ... }` (no nested braces inside these blocks)."""
    m = re.search(head + r"\s*\{(.*?)\n\s*\}", code, re.S)
    return m.group(1) if m else None


def main(path: str) -> int:
    raw = open(path, encoding="utf-8").read()
    code = strip_noise(raw)
    problems, notes = [], []

    for opening, closing in (("{", "}"), ("(", ")"), ("[", "]")):
        if code.count(opening) != code.count(closing):
            problems.append(
                f"unbalanced {opening}{closing}: {code.count(opening)} vs {code.count(closing)}"
            )

    rules = re.findall(r"^\s*rule\s+([A-Za-z0-9_.]+)\s*:\s*(.+)$", code, re.M)
    if not rules:
        problems.append("no `rule` directive found")
    for name, cond in rules:
        cond = cond.strip()
        print(f"rule: {name}: {cond}")
        if not name[:1].isupper():
            problems.append(
                f"rule name '{name}' must start with a capital letter (KB naming rule)"
            )
        q = re.search(r"\[([^\]]*)\]", cond)
        if q:
            lo, sep, hi = q.group(1).partition(",")
            if lo and sep and not hi.strip():
                notes.append(f"[{q.group(1)}] = {lo} or more (open-ended), not exactly {lo}")
            elif lo and sep:
                notes.append(f"[{q.group(1)}] = from {lo} to {hi.strip()}")
            elif lo:
                notes.append(f"[{lo}] = exactly {lo}")
        if "within" in cond and q and q.group(1).rstrip().endswith(","):
            problems.append(
                "quantifier [N,] cannot mark the last event of a sequence with `within` "
                "- use a fixed count such as [3]"
            )
        if "timer" in cond and "within" not in cond:
            notes.append(
                "`timer` registers the incident only AFTER the window closes; `within` fires immediately"
            )

    on_bodies = re.findall(r"on\s+[A-Za-z0-9_.]+\s*\{(.*?)\n\s*\}", code, re.S)
    if not on_bodies:
        notes.append("no `on` block found - nothing to audit for field copying")
    assigned = set()
    for body in on_bodies:
        for line in body.splitlines():
            lhs = re.match(r"\s*\$([A-Za-z0-9_.]+)\s*=", line)
            if lhs:
                assigned.add(lhs.group(1))
        for line in body.splitlines():
            if "=" not in line:
                continue
            rhs = line.split("=", 1)[1]
            for var in re.findall(r"\$([A-Za-z0-9_.]+)", rhs):
                if var not in assigned:
                    problems.append(
                        f"$({var}) used before assignment in an `on` block -> empty field"
                    )

    emit = block(code, "emit")
    if emit:
        emit_assigned = set()  # emit fills its own literals: $importance before $incident.severity
        for line in emit.splitlines():
            lhs = re.match(r"\s*\$([A-Za-z0-9_.]+)\s*=", line)
            if not lhs:
                continue
            rhs = line.split("=", 1)[1]
            for var in re.findall(r"\$([A-Za-z0-9_.]+)", rhs):
                if var not in assigned and var not in emit_assigned and var not in BUILTINS:
                    problems.append(f"emit uses ${var} which no `on` block fills")
            emit_assigned.add(lhs.group(1))
    else:
        notes.append("no `emit` block found")

    for n in dict.fromkeys(notes):
        print(f"note: {n}")
    for p in dict.fromkeys(problems):
        print(f"PROBLEM: {p}")
    print("OK" if not problems else f"{len(set(problems))} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
