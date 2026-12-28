---
name: pt-siem-correlation-rules
description: "Use when writing or reviewing PT SIEM correlation rules."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [SIEM, MaxPatrol, Correlation, XP, Positive-Technologies]
    related_skills: [stand-ftest, blocked-page-recovery]
---

# PT SIEM Correlation Rules (XP language)

MaxPatrol SIEM / MaxPatrol 10 correlation rules: `event` (key + filter) →
`rule` (sequence condition) → `init` / `on` → `emit`. Use this for authoring a
rule, changing its threshold, and reviewing a rule the user pasted.

User context: certification of PT products, so a rule is usually evidence in a
проверка protocol — the answer must state what was *checked* and what was not
run, in Russian, with the corrected rule delivered as a file.

## When to Use

- The user pastes an XP rule (any `event IAM_*` / `rule ...: ... timer|within`
  text) and asks to fix, tighten or explain it.
- A rule's threshold wording and its quantifier disagree ("after 3 attempts"
  vs `[4,]`).
- An incident does not appear, appears late, or duplicates, and the rule is
  the suspect.
- A new correlation rule is part of a проверка protocol and must be shipped
  with a change log.

## Support files

- `scripts/check_rule.py` — mechanical check: balance, `rule` line, quantifier
  notes, undefined `$`-vars in `on`, emit fields never filled.

## Procedure

1. Parse the rule into its blocks and read the sequence condition literally —
the whole detection semantics sits in the quantifier plus the time operator.
2. Read the quantifier literally. `[N,]` means **N and more**, never
"exactly N": a rule that must fire on the
3rd failed attempt is `[3,]`, and a rule left at `[4,]` fires on the 4th.
Off-by-one thresholds are the most common silent defect — verify the number
against the user's wording instead of trusting the existing value.
3. Choose the time operator deliberately. `within` registers the incident the
moment the condition is satisfied. `timer` registers it **only after the
window closes**, counted from the first event of the sequence — so
`Ev[3,] timer 1m` raises the incident ~1 minute after the first failure, not at
the third. For "alert after N attempts" prefer `[N] within <window>`; if the
rule keeps `timer`, state the delay explicitly in the answer rather than
implying instant detection.
4. Respect the sequence restrictions: `[N,]`, `[N,M]`, `[,M]`, `+`, `?`, `*`
cannot be applied to the last event of a sequence combined with `within`. A
single-event sequence therefore needs a fixed count (`[3] within 1m`) — do not
"fix" it to `[3,] within 1m`.
5. Audit field copying in `on`. Only fields assigned as `$x = x` exist in the
correlation event; referencing `$src.host` while the block copies only
`event_src.*` silently puts an empty component into `$alert.key` /
`$incident.aggregation.key` — the rule still fires, but aggregation and dedup
degrade. Check every `$name` on the right side of an assignment and confirm it
was assigned earlier in the block (or is a builtin such as
`$correlation_name`).
6. Remove dead statements: `$status = status` is pointless since `emit`
overwrites `$status` with a literal; `$subject` / `$action` / `$object` are
literals too. Keep the commented `#$category.high = ""` stubs — the user fills
them in later.
7. Check the rule name: in the KB it must be unique and start with a capital
Latin letter, so `test_5_8_1_1` formally violates the naming rule. Flag it
instead of renaming silently — the name is referenced from the test protocol.
8. Verify mechanically: `python3 scripts/check_rule.py <file.rule>` (balance,
rule line, quantifier, undefined `$`-vars in `on`, emit fields never filled).
No PTSIEMSDK GUI on this VM, so the rule is never executed here: say plainly
"syntax checked against the docs + mechanical check, not run" — never imply a
test run.
9. Deliver: corrected rule as a file, plus a change table (было / стало /
почему) and the semantics note that justifies the threshold. Keep the diff
minimal when the ask is "make it fire at N": threshold + the one real bug, not
a rewrite of the user's field list.

## Pitfalls

- Don't invent KB-specific values (`$incident.category`, `$labels`, `$id`,
  `$logon_auth_method`) that were absent from the source rule; suggest them as
  open questions, because an unknown enum value fails KB validation.
- `filter::NotFromCorrelator()` is load-bearing in every rule with `emit` —
  without it the rule consumes its own incidents and loops.
- Keys decide grouping: `key:` fields (e.g. `event_src.host,
  subject.account.name, src.ip`) split the stream, so a threshold means "N per
  host+account+source", not "N globally". Say which one the user is getting.
- Docs geolocate to an internal mirror that the page extractor refuses; read
  them in the real browser (the `blocked-page-recovery` skill has the trick).
