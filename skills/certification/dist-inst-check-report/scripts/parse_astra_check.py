#!/usr/bin/env python3
"""Разбор отчётов astra-int-check и сравнение «до/после установки».

Формат отчёта:
  Проверка целостности файлов <дата> на хосте <host>
  Файлы, целостность которых не нарушена:
  ###Файл<TAB>...<TAB>Контрольная сумма
  <path>\t<hash>
  <пустая строка>
  Файлы, целостность которых нарушена:
  ###Файл<TAB>...<TAB>Контрольная сумма<TAB><TAB>Фактическая контрольная сумма
  <path>\t<expected>\t<actual>
  <пустая строка>
  Отсутствующие файлы:
  <path>

Запуск:
    python3 parse_astra_check.py before.txt after.txt compare.json

compare.json: счётчики секций, переходы состояний, появившиеся/исчезнувшие файлы,
изменения эталонных и фактических сумм.
"""
import json
import sys
from pathlib import Path


def parse(path: Path) -> dict:
    ok, bad, missing = {}, {}, []
    section = None
    header = None
    with path.open(encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            if line.startswith("Проверка целостности файлов"):
                header = line
                continue
            if line.startswith("Файлы, целостность которых не нарушена"):
                section = "ok"
                continue
            if line.startswith("Файлы, целостность которых нарушена"):
                section = "bad"
                continue
            if line.startswith("Отсутствующие файлы"):
                section = "missing"
                continue
            if line.startswith("###Файл"):
                continue
            if section == "ok":
                parts = line.split("\t")
                if len(parts) != 2:
                    raise ValueError(f"{path.name}: неожиданная строка в ok: {line!r}")
                ok[parts[0]] = parts[1]
            elif section == "bad":
                parts = line.split("\t")
                if len(parts) != 3:
                    raise ValueError(f"{path.name}: неожиданная строка в bad: {line!r}")
                bad[parts[0]] = (parts[1], parts[2])
            elif section == "missing":
                missing.append(line)
            else:
                raise ValueError(f"{path.name}: строка вне секции: {line!r}")
    return {"header": header, "ok": ok, "bad": bad, "missing": missing}


def main(before_p: str, after_p: str, out_p: str) -> None:
    b = parse(Path(before_p))
    a = parse(Path(after_p))

    b_all = set(b["ok"]) | set(b["bad"]) | set(b["missing"])
    a_all = set(a["ok"]) | set(a["bad"]) | set(a["missing"])

    bad_both = sorted(set(b["bad"]) & set(a["bad"]))
    report = {
        "before": {
            "header": b["header"],
            "counts": {"ok": len(b["ok"]), "bad": len(b["bad"]), "missing": len(b["missing"])},
        },
        "after": {
            "header": a["header"],
            "counts": {"ok": len(a["ok"]), "bad": len(a["bad"]), "missing": len(a["missing"])},
        },
        "transitions": {
            "ok_to_bad": sorted(set(b["ok"]) & set(a["bad"])),
            "bad_to_ok": sorted(set(b["bad"]) & set(a["ok"])),
            "bad_both": len(bad_both),
            "bad_both_actual_changed": sorted(p for p in bad_both if b["bad"][p][1] != a["bad"][p][1]),
            "ok_both_hash_changed": sorted(
                p for p in (set(b["ok"]) & set(a["ok"])) if b["ok"][p] != a["ok"][p]
            ),
            "only_in_before": sorted(b_all - a_all),
            "only_in_after": sorted(a_all - b_all),
            "missing_added": sorted(set(a["missing"]) - set(b["missing"])),
            "missing_gone": sorted(set(b["missing"]) - set(a["missing"])),
        },
    }
    Path(out_p).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        k: (len(v) if isinstance(v, list) else v) for k, v in report["transitions"].items()
    }
    print(json.dumps(
        {"before": report["before"]["counts"], "after": report["after"]["counts"],
         "transitions": summary},
        ensure_ascii=False, indent=2,
    ))


if __name__ == "__main__":
    main(*sys.argv[1:4])
