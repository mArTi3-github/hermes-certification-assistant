#!/usr/bin/env python3
"""Переводит находки Shannon на русский через OpenAI-совместимый шлюз LLM
и проставляет привязку к OWASP WSTG.

Вход:  findings_src.json (результат extract_findings.py)
Выход: findings_ru.json — те же находки, но с русскими текстовыми полями:

    meta.summary_ru, meta.title_ru  (сводка и заголовок отчёта)
    findings[].title, location, prerequisites, overview, impact,
                exploitation_steps, proof_of_impact, remediation  — по-русски
    findings[].wstg — массив ID из assets/wstg-checks.json

Гарантии:
  - состав находок и их ID/severity/class не меняются (сверяется);
  - блоки кода ```...``` в exploitation_steps и proof_of_impact должны совпасть с исходником
    посимвольно, иначе батч переспрашивается, а при повторе скрипт завершается ошибкой;
  - wstg-идентификаторы проверяются по каталогу;
  - результат пишется после каждого батча — оборванный прогон продолжается с места остановки;
  - текст, уже написанный по-русски (Shannon может следовать инструкции «report.guidance: язык —
    русский»), через LLM не переводится: поля остаются дословно из исходника, а у LLM запрашивается
    только привязка WSTG (`--no-auto-ru` отключает эту проверку и гонит всё через перевод).

Ключ берётся из переменной окружения (PTEST_LLM_API_KEY / SHANNON_AI_API_KEY / DEEPSEEK_API_KEY)
или из env-файла Hermes (--env-file, --api-key-var); в вывод не печатается.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

TRANSLATED_FIELDS = ["title", "location", "prerequisites", "overview", "impact",
                     "exploitation_steps", "proof_of_impact", "remediation"]
CODE_BLOCK_RE = re.compile(r"```[^\n]*\n.*?```", re.S)


def read_env_value(env_file: str, var: str) -> str:
    try:
        for line in open(env_file, encoding="utf-8", errors="replace"):
            line = line.strip()
            m = re.match(r"^(?:export\s+)?" + re.escape(var) + r"\s*=\s*(.*)$", line)
            if m:
                v = m.group(1).strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                return v
    except FileNotFoundError:
        pass
    return ""


def get_key(args) -> str:
    for var in (os.environ.get("PTEST_LLM_API_KEY"), os.environ.get("SHANNON_AI_API_KEY")):
        if var:
            return var.strip()
    val = os.environ.get(args.api_key_var, "").strip()
    if val:
        return val
    env_file = args.env_file or os.path.expanduser("~/.hermes/.env")
    val = read_env_value(env_file, args.api_key_var)
    if not val:
        raise SystemExit(f"не найден ключ: ни в окружении, ни {args.api_key_var} в {env_file}")
    return val


def code_blocks(text: str):
    """Множество (нормализованных) блоков кода для сверки неизменности PoC."""
    out = []
    for b in CODE_BLOCK_RE.findall(text or ""):
        out.append("\n".join(line.rstrip() for line in b.splitlines()).strip())
    return out


def blocks_equal(a: str, b: str) -> bool:
    return sorted(code_blocks(a)) == sorted(code_blocks(b))


def _strip_code(text: str) -> str:
    return CODE_BLOCK_RE.sub(" ", text or "")


def cyr_share(text: str):
    """(долякириллицы среди букв вне блоков кода, число букв)."""
    t = _strip_code(text)
    cyr = len(re.findall(r"[а-яА-ЯёЁ]", t))
    lat = len(re.findall(r"[A-Za-z]", t))
    total = cyr + lat
    return (cyr / total if total else 0.0), total


def already_russian(text: str, threshold: float = 0.5, min_letters: int = 40) -> bool:
    share, total = cyr_share(text)
    return total >= min_letters and share >= threshold


def finding_text(f: dict) -> str:
    return "\n".join(str(f.get(k) or "") for k in TRANSLATED_FIELDS)


def finding_is_russian(f: dict) -> bool:
    return already_russian(finding_text(f))


def call_llm(base_url: str, key: str, model: str, messages, timeout: int):
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {"model": model, "messages": messages, "max_tokens": 32768}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    })
    last_err = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            msg = body["choices"][0]["message"]["content"]
            if isinstance(msg, list):  # мультимодальный/структурированный ответ
                msg = "".join(p.get("text", "") for p in msg)
            return msg
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            last_err = f"HTTP {e.code}: {detail}"
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(5 * (attempt + 1))
                continue
            raise SystemExit(f"ошибка шлюза: {last_err}")
        except Exception as e:  # сеть/таймаут
            last_err = str(e)
            time.sleep(5 * (attempt + 1))
    raise SystemExit(f"шлюз недоступен после повторов: {last_err}")


def extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        i, j = text.find("{"), text.rfind("}")
        if i != -1 and j > i:
            return json.loads(text[i:j + 1])
        raise


def system_prompt(catalog):
    checks = "\n".join(f"- {c['id']}: {c['name']}" for c in catalog["checks"])
    return (
        "Ты — технический переводчик отчёта о тестировании на проникновение. "
        "Переводишь с английского на русский язык деловым, точным стилем, без добавления "
        "новых фактов, оценок и находок.\n\n"
        "Правила:\n"
        "1. Переводи только естественный текст (title, location, prerequisites, overview, impact, "
        "exploitation_steps, proof_of_impact, remediation); состав и смысл не меняй.\n"
        "2. Всё внутри блоков кода ```...```, а также команды, URL, пути, имена файлов, имена "
        "параметров, SQL/JSON/HTTP-тела, заголовки, идентификаторы (INJ-01, AUTH-05 и т.п.) "
        "оставляй БАЙТ-В-БАЙТ как в исходнике — переводи только текст вне блоков кода.\n"
        "3. Markdown-разметку сохраняй (заголовки, списки, жирный шрифт, блоки кода).\n"
        "4. Для каждой находки подбери 1–3 наиболее подходящих теста WSTG из каталога (поле wstg, "
        "только ID из каталога, например [\"WSTG-INPV-01\"]). Если соответствия нет — [].\n"
        "5. Ответ — строго один JSON-объект без пояснений: "
        "{\"findings\": [{...те же поля...}]}.\n\n"
        "Каталог WSTG:\n" + checks
    )


def translate_batch(base_url, key, model, timeout, src_findings, catalog, attempt=0):
    keep = ["id", "class", "severity", "owasp"] + TRANSLATED_FIELDS
    payload = {"findings": [{k: f.get(k, "") for k in keep} for f in src_findings]}
    user = (
        "Переведи значения полей на русский и верни JSON вида "
        "{\"findings\": [...]} с тем же порядком находок и теми же id/class/severity/owasp. "
        "Поля для перевода: " + ", ".join(TRANSLATED_FIELDS) + ".\n\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    if attempt:
        user += ("\n\nВНИМАНИЕ: в прошлом ответе блоки кода не совпали с исходником. "
                 "Не изменяй содержимое блоков ```...``` ни на символ.")
    raw = call_llm(base_url, key, model,
                   [{"role": "system", "content": system_prompt(catalog)},
                    {"role": "user", "content": user}], timeout)
    try:
        data = extract_json(raw)
    except Exception as e:
        raise ValueError(f"не удалось разобрать JSON ответа: {e}; начало: {raw[:200]!r}")
    out = data.get("findings") if isinstance(data, dict) else data
    if not isinstance(out, list) or len(out) != len(src_findings):
        raise ValueError(f"ожидалось находок {len(src_findings)}, получено {len(out) if isinstance(out, list) else type(out)}")
    by_id = {}
    for item in out:
        if not isinstance(item, dict) or not item.get("id"):
            raise ValueError("в ответе отсутствует id находки")
        by_id[str(item["id"])] = item
    valid_ids = {c["id"] for c in catalog["checks"]}
    result = {}
    for src in src_findings:
        item = by_id.get(src["id"])
        if not item:
            raise ValueError(f"нет находки {src['id']} в ответе")
        rec = {}
        for k in TRANSLATED_FIELDS:
            val = item.get(k, src.get(k, ""))
            if isinstance(val, list):
                val = "\n".join(str(v) for v in val)
            rec[k] = str(val).strip()
        for fld in ("exploitation_steps", "proof_of_impact"):
            if not blocks_equal(src.get(fld, ""), rec[fld]):
                raise ValueError(f"блоки кода разошлись в {src['id']}:{fld}")
        wstg = item.get("wstg") or []
        if isinstance(wstg, str):
            wstg = [wstg]
        rec["wstg"] = sorted({w for w in wstg if w in valid_ids})
        rec["_ru"] = True
        result[src["id"]] = rec
    return result


def wstg_only_batch(base_url, key, model, timeout, src_findings, catalog):
    """Текст находок уже по-русски: у LLM запрашивается только привязка WSTG."""
    checks = "\n".join(f"- {c['id']}: {c['name']}" for c in catalog["checks"])
    sys_prompt = (
        "Ты — эксперт по OWASP Web Security Testing Guide (WSTG). Тексты находок уже даны на русском, "
        "переводить ничего не нужно. Для каждой находки подбери 1–3 наиболее подходящих теста WSTG "
        "из каталога (только ID из каталога, например [\"WSTG-INPV-01\"]). Если соответствия нет — []. "
        "Ответ — строго один JSON-объект без пояснений: "
        "{\"findings\": [{\"id\": \"...\", \"wstg\": [\"WSTG-...\"]}]}.\n\nКаталог WSTG:\n" + checks
    )
    payload = {"findings": [{
        "id": f.get("id"), "class": f.get("class"), "severity": f.get("severity"),
        "title": str(f.get("title") or ""),
        "overview": str(f.get("overview") or "")[:3000],
        "impact": str(f.get("impact") or "")[:1500],
    } for f in src_findings]}
    raw = call_llm(base_url, key, model,
                   [{"role": "system", "content": sys_prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], timeout)
    try:
        data = extract_json(raw)
    except Exception as e:
        raise ValueError(f"не удалось разобрать JSON ответа: {e}; начало: {raw[:200]!r}")
    out = data.get("findings") if isinstance(data, dict) else data
    if not isinstance(out, list):
        raise ValueError("ожидался список findings")
    by_id = {str(item.get("id")): item for item in out if isinstance(item, dict) and item.get("id")}
    valid_ids = {c["id"] for c in catalog["checks"]}
    result = {}
    for src in src_findings:
        item = by_id.get(str(src["id"]))
        if item is None:
            raise ValueError(f"нет находки {src['id']} в ответе")
        wstg = item.get("wstg") or []
        if isinstance(wstg, str):
            wstg = [wstg]
        rec = {k: str(src.get(k) or "").strip() for k in TRANSLATED_FIELDS}
        rec["wstg"] = sorted({w for w in wstg if w in valid_ids})
        rec["_ru"] = True
        result[src["id"]] = rec
    return result


def wstg_only_safe(base_url, key, model, timeout, src_findings, catalog):
    try:
        return wstg_only_batch(base_url, key, model, timeout, src_findings, catalog)
    except ValueError:
        if len(src_findings) > 1:
            merged = {}
            for f in src_findings:
                merged.update(wstg_only_safe(base_url, key, model, timeout, [f], catalog))
            return merged
        raise


def translate_batch_safe(base_url, key, model, timeout, src_findings, catalog):
    last = None
    for attempt in (0, 1):
        try:
            return translate_batch(base_url, key, model, timeout, src_findings, catalog, attempt)
        except ValueError as e:
            last = e
    if len(src_findings) > 1:
        merged = {}
        for f in src_findings:
            merged.update(translate_batch_safe(base_url, key, model, timeout, [f], catalog))
        return merged
    raise SystemExit(f"перевод не удался для {src_findings[0]['id']}: {last}")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="findings_src.json")
    ap.add_argument("-o", "--out", required=True, help="findings_ru.json")
    ap.add_argument("--base-url", default=os.environ.get("PTEST_LLM_BASE_URL", ""))
    ap.add_argument("--model", default=os.environ.get("PTEST_LLM_MODEL", ""))
    ap.add_argument("--env-file", default=os.environ.get("PTEST_ENV_FILE", ""))
    ap.add_argument("--api-key-var", default=os.environ.get("PTEST_API_KEY_VAR", "DEEPSEEK_API_KEY"))
    ap.add_argument("--wstg-catalog", default=os.path.join(here, "..", "assets", "wstg-checks.json"))
    ap.add_argument("--batch", type=int, default=4, help="находок на один запрос к LLM")
    ap.add_argument("--limit", type=int, default=0, help="перевести только первые N непереведённых")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--retranslate", action="store_true", help="игнорировать уже переведённые находки")
    ap.add_argument("--no-auto-ru", action="store_true",
                    help="не определять уже русский текст: всё гнать через LLM-перевод даже если поля на русском")
    ap.add_argument("--shard", default="", help="часть k/n (1..n): делить работу между параллельными запусками")
    ap.add_argument("--merge", nargs="+", default=None,
                    help="склеить частичные результаты (findings_ru.part*.json) в -o и выйти")
    args = ap.parse_args()

    if args.merge:
        merged = None
        for path in args.merge:
            d = json.load(open(path, encoding="utf-8"))
            if merged is None:
                merged = d
                continue
            by_id = {f["id"]: f for f in merged.get("findings", [])}
            for f in d.get("findings", []):
                if f.get("_ru"):
                    by_id[f["id"]] = f
            merged["findings"] = [by_id[k] for k in [x["id"] for x in d.get("findings", [])]]
            if d["meta"].get("summary_ru") and not merged["meta"].get("summary_ru"):
                merged["meta"]["summary_ru"] = d["meta"]["summary_ru"]
        if not merged:
            raise SystemExit("нечего склеивать")
        ru = sum(1 for f in merged["findings"] if f.get("_ru"))
        merged["meta"]["translated"] = ru == len(merged["findings"])
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=2)
        print(f"склеено: {args.out}; переведено {ru} из {len(merged['findings'])} находок")
        return

    if not args.base_url or not args.model:
        raise SystemExit("задайте --base-url и --model (или PTEST_LLM_BASE_URL / PTEST_LLM_MODEL)")
    key = get_key(args)
    catalog = json.load(open(args.wstg_catalog, encoding="utf-8"))
    src = json.load(open(args.src, encoding="utf-8"))
    src_hash = hashlib.sha256(json.dumps(src["findings"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    result = {"meta": dict(src["meta"]),
              "_src_sha256": src_hash,
              "findings": []}
    done = {}
    if os.path.exists(args.out) and not args.retranslate:
        try:
            old = json.load(open(args.out, encoding="utf-8"))
            if old.get("_src_sha256") == src_hash:
                result = old
                done = {f["id"]: f for f in old.get("findings", []) if f.get("_ru")}
                print(f"продолжаю: уже переведено {len(done)} из {len(src['findings'])}")
            else:
                print("вход изменился — начинаю заново")
        except Exception as e:
            print(f"старый результат не читается ({e}) — начинаю заново")

    auto_ru = not args.no_auto_ru
    # сводка отчёта (executive summary) — один отдельный запрос (или без него, если уже по-русски)
    if src["meta"].get("summary_en") and not result["meta"].get("summary_ru"):
        if auto_ru and already_russian(src["meta"]["summary_en"], min_letters=60):
            result["meta"]["summary_ru"] = src["meta"]["summary_en"].strip()
            print("сводка уже на русском — запрос к LLM не нужен")
        else:
            raw = call_llm(args.base_url, key, args.model, [
                {"role": "system", "content": "Переведи сводку отчёта о тестировании на проникновение "
                                              "на русский язык. Сохрани все числа, идентификаторы находок "
                                              "и названия эндпоинтов. Ответ — только переведённый текст."},
                {"role": "user", "content": src["meta"]["summary_en"]},
            ], args.timeout)
            result["meta"]["summary_ru"] = raw.strip()
            print("сводка переведена")

    pending = [f for f in src["findings"] if f["id"] not in done]
    if auto_ru:
        already = [f["id"] for f in pending if finding_is_russian(f)]
        if already:
            print(f"уже по-русски (LLM только для WSTG): {len(already)} находок — {', '.join(already[:8])}"
                  + (" …" if len(already) > 8 else ""))
    if args.limit:
        pending = pending[:args.limit]
    if args.shard:
        try:
            k, n = (int(x) for x in args.shard.split("/"))
            assert 1 <= k <= n and n >= 1
        except Exception:
            raise SystemExit("--shard задаётся как k/n, например --shard 2/4")
        pending = [f for i, f in enumerate(pending) if i % n == k - 1]
    print(f"к переводу: {len(pending)} находок (батч {args.batch})")

    def save():
        findings_out = []
        for f in src["findings"]:
            if f["id"] in done:
                rec = dict(f)
                rec.update(done[f["id"]])
            else:
                rec = dict(f)
            findings_out.append(rec)
        result["findings"] = findings_out
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, args.out)

    for i in range(0, len(pending), args.batch):
        batch = pending[i:i + args.batch]
        t0 = time.time()
        ru_part = [f for f in batch if auto_ru and finding_is_russian(f)] if auto_ru else []
        en_part = [f for f in batch if f["id"] not in {x["id"] for x in ru_part}]
        got = {}
        if en_part:
            got.update(translate_batch_safe(args.base_url, key, args.model, args.timeout, en_part, catalog))
        if ru_part:
            try:
                got.update(wstg_only_safe(args.base_url, key, args.model, args.timeout, ru_part, catalog))
            except ValueError as e:
                print(f"WSTG-запрос не удался ({e}) — перевожу батч обычным путём")
                got.update(translate_batch_safe(args.base_url, key, args.model, args.timeout, ru_part, catalog))
        for fid, rec in got.items():
            done[fid] = rec
        save()
        ids = ", ".join(f["id"] for f in batch)
        tag = f", из них уже по-русски: {len(ru_part)}" if ru_part else ""
        print(f"[{min(i + args.batch, len(pending))}/{len(pending)}] {ids} — {time.time() - t0:.1f} с{tag}")
    save()
    if not args.limit:
        result["meta"]["translated"] = True
        save()
    print(f"готово: {args.out}; переведено находок {len(done)}")


if __name__ == "__main__":
    main()
