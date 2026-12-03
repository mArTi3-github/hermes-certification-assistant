#!/usr/bin/python3
"""kb — единая база документов профиля hermes-certification-assistant.

Канон: KB_ROOT/manifest.yaml + тексты в KB_CORPUS (в репозитории профиля — `docs/`,
локальная база по умолчанию — `corpus/`). Проекция: `kb.db` рядом с базой (или KB_DB),
пересобирается командой `kb reindex` из .txt и манифеста.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import date, datetime
from pathlib import Path
from typing import NoReturn

import yaml

KB_ROOT = Path(os.environ.get("KB_ROOT", str(Path.home() / "work" / "kb"))).expanduser()
MANIFEST = KB_ROOT / "manifest.yaml"
def _db_path() -> Path:
    """Индекс: рядом с базой, если туда можно писать; иначе в кеше пользователя.

    База документов может лежать на шаре только для чтения — тогда индекс
    собирается локально (`kb reindex`) и запросы идут по нему.
    """
    explicit = os.environ.get("KB_DB")
    if explicit:
        return Path(explicit).expanduser()
    if os.access(KB_ROOT, os.W_OK):
        return KB_ROOT / "kb.db"
    cache = Path.home() / ".cache" / "kb"
    cache.mkdir(parents=True, exist_ok=True)
    tag = hashlib.sha1(str(KB_ROOT).encode("utf-8")).hexdigest()[:12]
    return cache / f"{tag}.db"


DB = _db_path()
def _corpus_dir() -> Path:
    """Каталог с текстами документов: KB_CORPUS относительно KB_ROOT.

    По умолчанию `corpus/`. В репозитории профиля корпус лежит в `docs/`
    (`KB_CORPUS=docs`), чтобы документы были видны рядом с остальными файлами;
    пустое значение означает «скоупы прямо в KB_ROOT».
    """
    rel = (os.environ.get("KB_CORPUS") or "corpus").strip().strip("/")
    return KB_ROOT if rel in ("", ".") else KB_ROOT / rel


CORPUS = _corpus_dir()

SCOPES = ("npa", "gost", "method", "internal", "product")
STATUSES = ("действует", "проект", "утратил силу", "не определён")
RELS = ("amended_by", "supersedes", "superseded_by", "related")

ORG_CODES = {
    "фстэк": "fstec", "фстэк россии": "fstec", "фсб": "fsb", "фсб россии": "fsb",
    "минцифры": "mintsifry", "минцифры россии": "mintsifry", "минкомсвязь": "minsvyaz",
    "росстандарт": "rosstandart", "правительство": "gov", "правительство рф": "gov",
    "президент": "president", "роскомнадзор": "roskomnadzor", "минобороны": "mil",
    "гост": "gost", "росstandart": "rosstandart",
}
_TRANSLIT = dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o",
     "p", "r", "s", "t", "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"],
))

CLAUSE_RE = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){0,4})\.?\s+(\S.*)$")
DATE_PREFIX = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{2,4}(\D|$)")
HEAD_RE = re.compile(
    r"^\s*(?:[IVXLC]{1,6}\.\s+\S|РАЗДЕЛ\b|Раздел\b|Глава\b|ГЛАВА\b|Статья\b|ПРИЛОЖЕНИЕ\b|Приложение\b)"
)


# ---------------------------------------------------------------- утилиты

def die(msg: str, code: int = 2) -> NoReturn:
    print(f"kb: {msg}", file=sys.stderr)
    sys.exit(code)


def today() -> str:
    return date.today().isoformat()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def slug(text: str) -> str:
    out = []
    for ch in text.lower().strip():
        if ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch.isalnum():
            out.append(ch)
        else:
            out.append("-")
    return re.sub(r"-{2,}", "-", "".join(out)).strip("-")


def org_code(org: str) -> str:
    key = re.sub(r"\s+", " ", org.lower().strip())
    if key in ORG_CODES:
        return ORG_CODES[key]
    head = key.split()[0]
    return ORG_CODES.get(head) or slug(org)


TOKENS_FILE = KB_ROOT / "tokens.yaml"
REGISTRY_FILE = KB_ROOT / "registry.yaml"


def load_registry() -> dict:
    if not REGISTRY_FILE.exists():
        return {"version": 1, "documents": {}}
    data = yaml.safe_load(REGISTRY_FILE.read_text(encoding="utf-8")) or {}
    data.setdefault("documents", {})
    return data


def save_registry(reg: dict) -> None:
    REGISTRY_FILE.write_text(yaml.safe_dump(reg, allow_unicode=True, sort_keys=True), encoding="utf-8")


def cmd_plan(args) -> None:
    """Реестр нужных документов: что заведено людьми, но текста ещё нет."""
    reg = load_registry()
    action = args.plan_action or "list"
    docs = reg["documents"]

    if action == "import":
        src = Path(args.file).expanduser()
        if not src.exists():
            die(f"нет файла {src}")
        raw = src.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.lstrip().startswith("[") else yaml.safe_load(raw)
        if isinstance(data, dict):
            data = data.get("documents") or list(data.values())
        added = kept = 0
        for rec in data:
            doc_id = rec.get("id") or die("в записи нет id")
            if doc_id in docs:
                kept += 1
                continue
            docs[doc_id] = {"kind": rec.get("kind", ""), "number": str(rec.get("number", "")),
                            "date": rec.get("date", ""), "org": rec.get("org", ""),
                            "scope": rec.get("scope", "npa"), "title": rec.get("title", ""),
                            "added_at": date.today().isoformat()}
            if rec.get("note"):
                docs[doc_id]["note"] = rec["note"]
            added += 1
        save_registry(reg)
        print(f"в реестр добавлено: {added}; уже было: {kept}; всего в реестре: {len(docs)}")
        return

    manifest = load_manifest()
    rows = []
    for doc_id, rec in sorted(docs.items()):
        loaded = doc_id in manifest["documents"]
        if args.missing and loaded:
            continue
        rows.append([doc_id, f"{rec.get('kind','')} {rec.get('number','')}".strip(), rec.get("date", ""),
                     rec.get("org", ""), "в базе" if loaded else "нужен текст",
                     rec.get("title", "")[:60]])
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return
    if not rows:
        print("реестр пуст")
        return
    print(table(rows, ["id", "вид/номер", "дата", "орган", "статус", "заголовок"]))
    got = sum(1 for r in rows if r[4] == "в базе")
    print(f"\nзаписей: {len(rows)}; в базе: {got}; нужен текст: {len(rows) - got}")


def load_tokens() -> list[dict]:
    if not TOKENS_FILE.exists():
        return []
    data = yaml.safe_load(TOKENS_FILE.read_text(encoding="utf-8")) or {}
    return data.get("tokens") or []


def save_tokens(tokens: list[dict]) -> None:
    TOKENS_FILE.write_text(yaml.safe_dump({"tokens": tokens}, allow_unicode=True, sort_keys=False),
                           encoding="utf-8")


def token_scopes(token: str):
    """'all' — все скоупы; список — разрешённые; None — доступа нет."""
    toks = load_tokens()
    if not toks:
        return "all"
    h = hashlib.sha256(token.encode("utf-8")).hexdigest()
    for t in toks:
        if t.get("hash") == h:
            return t.get("scopes") or "all"
    return None


def scope_of(doc_id: str, manifest: dict | None = None) -> str:
    manifest = manifest or load_manifest()
    return (manifest["documents"].get(doc_id) or {}).get("scope", "")


def cmd_token(args) -> None:
    toks = load_tokens()
    if args.token_action in (None, "list"):
        if not toks:
            print("персональных токенов нет — сервер принимает общий --token")
            return
        body = [[t.get("label", ""), ", ".join(t.get("scopes") or ["все"]), t.get("created", "")]
                for t in toks]
        print(table(body, ["метка", "скоупы", "создан"]))
        return
    if args.token_action == "add":
        if not args.label:
            die("нужна метка: --label «Иван (ГОСТы)»")
        secret = secrets.token_urlsafe(24)
        toks.append({"label": args.label, "hash": hashlib.sha256(secret.encode()).hexdigest(),
                     "scopes": args.scope or [], "created": date.today().isoformat()})
        save_tokens(toks)
        print(f"токен для «{args.label}» создан. Показывается один раз:\n\n  {secret}\n")
        print(f"скоупы: {', '.join(args.scope) if args.scope else 'все'}")
        return
    if args.token_action == "rm":
        keep = [t for t in toks if t.get("label") != args.label]
        if len(keep) == len(toks):
            die(f"нет токена с меткой «{args.label}»")
        save_tokens(keep)
        print(f"токен «{args.label}» удалён")


def load_manifest() -> dict:
    if not MANIFEST.exists():
        return {"version": 1, "documents": {}}
    data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8")) or {}
    data.setdefault("version", 1)
    data.setdefault("documents", {})
    return data


def save_manifest(data: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8"
    )


BOILER = re.compile(
    r"(КонсультантПлюс|Страница\s+\d+\s+из\s+\d+|Дата сохранения:|надежная правовая поддержка|"
    r"Документ предоставлен|www\.consultant\.ru|Система ГАРАНТ|^ГАРАНТ:|^КонсультантПлюс:|"
    r"\.{5,}|^\s*\d*\s*$)"
)


def clean_text(text: str) -> str:
    """Убирает колонтитулы и повторяющиеся строки (шапки страниц, «страница N из M»)."""
    lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in text.splitlines()]
    counts: dict[str, int] = {}
    for ln in lines:
        key = ln.strip()
        if key:
            counts[key] = counts.get(key, 0) + 1
    out = []
    for ln in lines:
        s = ln.strip()
        if s and BOILER.search(s):
            continue
        if s and len(s) < 120 and counts.get(s, 0) >= 4:
            continue
        out.append(ln)
    joined = "\n".join(out)
    return re.sub(r"\n{4,}", "\n\n\n", joined)


def text_quality(text: str) -> float:
    """Доля кириллицы среди непробельных символов.

    Битый ToUnicode в PDF даёт служебные символы вместо букв: у годных документов
    показатель 79-96 %, у битых — ниже 1 %.
    """
    scrubbed = re.sub(r"\s", "", text)
    if not scrubbed:
        return 0.0
    return len(re.findall(r"[А-Яа-яЁё]", text)) / len(scrubbed)


def convert(src: Path, out_txt: Path) -> int:
    """Конвертирует документ в .txt. Возвращает длину извлечённого текста."""
    suffix = src.suffix.lower()
    text = ""
    if suffix in (".txt", ".md"):
        text = src.read_text(encoding="utf-8", errors="replace")
    elif suffix == ".pdf":
        with open(out_txt, "w", encoding="utf-8") as fh:
            subprocess.run(["pdftotext", "-layout", str(src), "-"], stdout=fh,
                           stderr=subprocess.DEVNULL, check=False)
        text = out_txt.read_text(encoding="utf-8", errors="replace") if out_txt.exists() else ""
    else:
        tmp = out_txt.parent / "_conv"
        tmp.mkdir(exist_ok=True)
        subprocess.run(["soffice", "--headless", "--convert-to", "txt:Text",
                        "--outdir", str(tmp), str(src)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        made = list(tmp.glob("*.txt"))
        if made:
            text = made[0].read_text(encoding="utf-8", errors="replace")
            made[0].unlink()
        shutil.rmtree(tmp, ignore_errors=True)
    text = text.replace("\r\n", "\n").replace("\x0c", "\n")
    text = clean_text(text)
    out_txt.write_text(text, encoding="utf-8")
    return len(re.sub(r"\s", "", text))


_ENDINGS = tuple(sorted(
    "иями ями ами ого его ому ему ой ей ою ею ов ев ий ый ая ое ые ие ых их ую юю им ым ом ем"
    " ах ях ам ям ии ия ию а я ы и у ю е о ь".split(), key=len, reverse=True))


def stem(word: str) -> str:
    """Грубая основа слова для поиска: снимает падежные окончания."""
    w = word.lower().replace("ё", "е").strip("-")
    if len(w) <= 5:
        return w
    for end in _ENDINGS:
        if w.endswith(end) and len(w) - len(end) >= 5:
            return w[: -len(end)]
    return w


def stem_text(text: str) -> str:
    return " ".join(stem(t) for t in re.findall(r"[\w\-]+", text, flags=re.UNICODE))


def chunk_text(text: str) -> list[dict]:
    lines = text.splitlines()
    chunks: list[dict] = []
    cur: dict | None = None
    heading = ""
    just_heading = False

    def flush():
        nonlocal cur
        if cur and cur["text"].strip():
            chunks.append(cur)
        cur = None

    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            if cur:
                cur["text"] += "\n"
            continue
        m = CLAUSE_RE.match(line)
        if m and not DATE_PREFIX.match(m.group(1)):
            num = m.group(1)
            if cur and cur["clause"] == num:
                cur["text"] += "\n" + s
                cur["line_end"] = i
                continue
            flush()
            cur = {"clause": num, "heading": heading[:160], "line_start": i, "line_end": i, "text": s}
            just_heading = False
            continue
        if HEAD_RE.match(line) and len(s) < 140:
            heading = s
            flush()
            just_heading = True
            continue
        if cur is None and just_heading and len(s) < 200:
            heading = f"{heading} {s}".strip()
            just_heading = False
            continue
        just_heading = False
        if cur is None:
            cur = {"clause": "0", "heading": heading[:160], "line_start": i, "line_end": i, "text": s}
        else:
            cur["text"] += "\n" + s
            cur["line_end"] = i
    flush()
    return split_big(chunks)


def split_big(chunks: list[dict], limit: int = 3000) -> list[dict]:
    out: list[dict] = []
    for c in chunks:
        if len(c["text"]) <= limit:
            out.append(c)
            continue
        parts, buf = [], ""
        for para in c["text"].split("\n"):
            if len(buf) + len(para) > limit and buf:
                parts.append(buf)
                buf = para
            else:
                buf = f"{buf}\n{para}" if buf else para
        if buf:
            parts.append(buf)
        for k, p in enumerate(parts, 1):
            out.append({**c, "clause": f"{c['clause']} ч.{k}", "text": p})
    return out


# ---------------------------------------------------------------- база

def db_connect(create: bool = True) -> sqlite3.Connection:
    if not DB.exists() and not create:
        die(f"нет индекса ({DB}) — выполните `kb reindex` (для базы только для чтения "
            f"он соберётся в ~/.cache/kb)")
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        create table if not exists documents(
            id text primary key, title text, kind text, org text, number text,
            doc_date text, scope text, status text, current_version text);
        create table if not exists versions(
            doc_id text, version text, file_rel text, txt_rel text, sha256 text,
            retrieved_at text, source_type text, source_url text, note text,
            text_extracted integer, current integer, indexed_sha text,
            primary key(doc_id, version));
        create table if not exists chunks(
            id integer primary key, doc_id text, version text, clause text,
            heading text, line_start integer, line_end integer, nchars integer, text text);
        create virtual table if not exists chunks_fts using fts5(
            doc_id unindexed, version unindexed, clause unindexed, line_start unindexed,
            chunk_id unindexed, body, body_s, tokenize="unicode61 remove_diacritics 2");
        create table if not exists relations(doc_id text, rel text, target text);
        """
    )
    conn.commit()


def doc_title(meta: dict) -> str:
    return meta.get("title") or f"{meta.get('kind','')} {meta.get('number','')}".strip()


def index_doc(conn: sqlite3.Connection, doc_id: str, meta: dict) -> int:
    init_db(conn)
    tt = doc_title(meta)
    conn.execute("delete from chunks where doc_id=?", (doc_id,))
    conn.execute("delete from chunks_fts where doc_id=?", (doc_id,))
    conn.execute("delete from versions where doc_id=?", (doc_id,))
    conn.execute("delete from documents where id=?", (doc_id,))
    conn.execute("delete from relations where doc_id=?", (doc_id,))
    conn.execute(
        "insert into documents values(?,?,?,?,?,?,?,?,?)",
        (doc_id, meta.get("title", ""), meta.get("kind", ""), meta.get("org", ""),
         str(meta.get("number", "")), str(meta.get("date", "")), meta.get("scope", "npa"),
         meta.get("status", "не определён"), meta.get("current_version", "")),
    )
    total = 0
    for v in meta.get("versions", []):
        txt_rel = v.get("txt") or ""
        txt_path = KB_ROOT / txt_rel if txt_rel else None
        text = txt_path.read_text(encoding="utf-8", errors="replace") if txt_path and txt_path.exists() else ""
        extracted = 1 if (len(re.sub(r"\s", "", text)) >= 200 and text_quality(text) >= 0.7) else 0
        conn.execute(
            "insert into versions values(?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, str(v.get("version", "")), v.get("file", ""), txt_rel, v.get("sha256", ""),
             v.get("retrieved_at", ""), (v.get("source") or {}).get("type", ""),
             (v.get("source") or {}).get("url", ""), (v.get("source") or {}).get("note", ""),
             extracted, 1 if v.get("current") else 0, v.get("sha256", "") if extracted else ""),
        )
        if not extracted:
            continue
        for ch in chunk_text(text):
            body = f"{tt} | п.{ch['clause']} | {ch['heading']}\n{ch['text']}".strip()
            cur = conn.execute(
                "insert into chunks(doc_id,version,clause,heading,line_start,line_end,nchars,text)"
                " values(?,?,?,?,?,?,?,?)",
                (doc_id, str(v.get("version", "")), ch["clause"], ch["heading"],
                 ch["line_start"], ch["line_end"], len(ch["text"]), ch["text"]),
            )
            cid = cur.lastrowid
            conn.execute(
                "insert into chunks_fts(doc_id,version,clause,line_start,chunk_id,body,body_s)"
                " values(?,?,?,?,?,?,?)",
                (doc_id, str(v.get("version", "")), ch["clause"], ch["line_start"],
                 cid, body, stem_text(body)),
            )
            total += 1
    for rel, targets in (meta.get("relations") or {}).items():
        for t in targets or []:
            conn.execute("insert into relations values(?,?,?)", (doc_id, rel, str(t)))
    conn.commit()
    return total


# ---------------------------------------------------------------- вывод

def w(s: str) -> int:
    """Ширина строки для русского текста в терминале."""
    return len(s)


def table(rows: list[list[str]], headers: list[str]) -> str:
    widths = [max(w(h), *(w(r[i]) for r in rows)) if rows else w(h) for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep = "  ".join("-" * widths[i] for i in range(len(headers)))
    body = ["  ".join(r[i].ljust(widths[i]) for i in range(len(headers))) for r in rows]
    return "\n".join([line, sep, *body])


# ---------------------------------------------------------------- команды

def cmd_init(args) -> int:
    for scope in SCOPES:
        (CORPUS / scope).mkdir(parents=True, exist_ok=True)
    if not MANIFEST.exists():
        save_manifest({"version": 1, "documents": {}})
    conn = db_connect()
    init_db(conn)
    print(f"база готова: {KB_ROOT}")
    print(f"  манифест: {MANIFEST}")
    print(f"  индекс:   {DB}")
    return 0


def cmd_add(args) -> int:
    src = Path(args.file).expanduser()
    if not src.exists():
        die(f"нет файла: {src}")
    manifest = load_manifest()
    docs = manifest["documents"]

    org = args.org or ""
    if not org:
        die("нужен --org")
    org_key = org_code(org)
    version = args.version or args.date
    if not (args.number and args.date and version):
        die("нужны --number и --date (или --version)")
    doc_id = args.id or f"{org_key}-{args.number}-{args.date}"
    scope = args.scope if args.scope in SCOPES else "npa"

    meta = docs.get(doc_id)
    if meta is None:
        missing = [f for f in ("title", "kind", "number", "date") if not getattr(args, f)]
        if missing:
            die(f"новый документ: не заданы {', '.join('--' + m for m in missing)}")
        meta = {
            "title": args.title, "kind": args.kind, "org": org,
            "number": str(args.number), "date": args.date, "scope": scope,
            "status": args.status or "не определён",
            "relations": {r: [] for r in RELS},
            "versions": [], "current_version": version,
        }
        docs[doc_id] = meta
    else:
        for key in ("title", "kind", "org", "number", "date", "status"):
            new = getattr(args, key, None)
            if new:
                meta[key] = str(new)

    if not os.access(KB_ROOT, os.W_OK):
        die(f"база {KB_ROOT} только для чтения: документы добавляются на машине-владельце, "
            f"здесь доступен поиск после `kb reindex`")
    dest_dir = CORPUS / meta.get("scope", scope) / doc_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{version}{src.suffix.lower()}"
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    txt = dest_dir / f"{version}.txt"
    extracted = convert(dest, txt)
    raw = txt.read_text(encoding="utf-8", errors="replace") if txt.exists() else ""
    quality = text_quality(raw)
    if quality < 0.7 and extracted >= 200:
        print(f"ВНИМАНИЕ: текст нечитаем (кириллицы {quality*100:.1f}%) — битый текстовый слой; "
              f"документ сохранён, но в индекс не пойдёт. Нужен OCR или другой файл.", file=sys.stderr)

    entry = {
        "version": version,
        "file": str(dest.relative_to(KB_ROOT)),
        "txt": str(txt.relative_to(KB_ROOT)),
        "sha256": sha256(dest),
        "txt_sha256": sha256(txt) if txt.exists() else "",
        "retrieved_at": args.retrieved or today(),
        "source": {"type": args.source_type or "manual",
                   "url": args.source_url or "", "note": args.note or ""},
        "current": True,
        "text_extracted": bool(extracted >= 200 and quality >= 0.7),
    }
    versions = [v for v in meta["versions"] if str(v.get("version")) != version]
    for v in versions:
        v["current"] = False
    versions.append(entry)
    versions.sort(key=lambda v: str(v.get("version")))
    meta["versions"] = versions
    cur_ver = str(meta.get("current_version") or "")
    if args.current or not cur_ver or version > cur_ver:
        meta["current_version"] = version
    for v in meta["versions"]:
        v["current"] = str(v["version"]) == str(meta["current_version"])
    save_manifest(manifest)

    conn = db_connect()
    n = index_doc(conn, doc_id, meta)
    print(f"{doc_id}  версия {version}: {extracted} символов текста, {n} пунктов в индексе")
    if extracted < 200:
        print("ВНИМАНИЕ: текст не извлечён (скан?). Документ в базе есть, цитировать нечего — "
              "нужен .docx/.doc или OCR.", file=sys.stderr)
    return 0


def cmd_reindex(args) -> int:
    manifest = load_manifest()
    conn = db_connect()
    init_db(conn)
    targets = [args.doc] if args.doc else list(manifest["documents"])
    total_docs = total_chunks = 0
    for doc_id in targets:
        meta = manifest["documents"].get(doc_id)
        if not meta:
            print(f"kb: нет документа {doc_id} в манифесте", file=sys.stderr)
            continue
        n = index_doc(conn, doc_id, meta)
        total_docs += 1
        total_chunks += n
    print(f"переиндексировано документов: {total_docs}, пунктов: {total_chunks}")
    return 0


LEXICON = KB_ROOT / "lexicon.yaml"


def load_lexicon() -> dict[str, set[str]]:
    """Синонимы: термин (основа) → набор основ из той же группы."""
    if not LEXICON.exists():
        return {}
    data = yaml.safe_load(LEXICON.read_text(encoding="utf-8")) or {}
    groups = data.get("groups") or {}
    index: dict[str, set[str]] = {}
    for terms in groups.values():
        stems = set()
        for t in terms or []:
            for tok in re.split(r"[\s\-–—/]+", str(t)):
                if len(tok) >= 2:
                    stems.add(stem(tok))
        for s in stems:
            index.setdefault(s, set()).update(stems)
    return index


def build_query(q: str, exact: bool = False, expand: bool = True) -> str:
    q = q.strip()
    if '"' in q:
        return q
    lexicon = load_lexicon() if expand else {}
    out = []
    for tok in re.split(r"[\s\-–—]+", q):
        tok = tok.strip(".,;:()«»\"'")
        if not tok:
            continue
        if re.fullmatch(r"\d+(\.\d+)*", tok):
            out.append(f'"{tok}"')
            continue
        if exact:
            out.append(f"{tok}*" if len(tok) >= 6 else tok)
            continue
        s = stem(tok)
        variants = lexicon.get(s) if s in lexicon else None
        if variants:
            alts = " OR ".join(f"{v}*" for v in sorted(variants))
            out.append(f"({alts})")
        else:
            out.append(f"{s}*" if len(s) >= 5 else s)
    return " AND ".join(out) if out else '""'


def query_stems(q: str) -> set[str]:
    return {stem(t) for t in re.split(r"[\s\-–—]+", q) if len(t) > 3}


def make_snippet(text: str, stems: set[str], width: int = 220) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if stems:
        for m in re.finditer(r"[\w\-]+", flat, flags=re.UNICODE):
            if stem(m.group(0)) in stems:
                start = max(0, m.start() - 70)
                end = min(len(flat), start + width)
                head = "…" if start > 0 else ""
                tail = "…" if end < len(flat) else ""
                return f"{head}{flat[start:end]}{tail}"
    return flat[:width] + ("…" if len(flat) > width else "")


def cmd_find(args) -> int:
    if KB_URL:
        return _remote_find(args)
    conn = db_connect(create=False)
    match = build_query(args.query, exact=args.exact)
    column = "body" if args.exact else "body_s"
    match = f"{{{column}}} : ({match})"
    where, params = ["chunks_fts match ?"], [match]
    if args.scope:
        where.append("d.scope = ?")
        params.append(args.scope)
    if args.status:
        where.append("d.status = ?")
        params.append(args.status)
    if not args.any_status:
        where.append("d.status != 'утратил силу'")
    where.append("v.current = 1")
    sql = f"""
        select f.doc_id, f.version, f.clause, f.line_start,
               c.text as ctext, c.heading as cheading,
               bm25(chunks_fts) as score, d.title, d.kind, d.number, d.doc_date, d.status
        from chunks_fts f
        join documents d on d.id = f.doc_id
        join versions v on v.doc_id = f.doc_id and v.version = f.version
        join chunks c on c.id = f.chunk_id
        where {' and '.join(where)}
        order by score limit ?
    """
    try:
        rows = conn.execute(sql, (*params, args.limit * 4)).fetchall()
    except sqlite3.OperationalError as exc:
        die(f"запрос не разобран ({exc}); попробуйте короче или в кавычках")
    stems = query_stems(args.query)
    seen: dict[str, int] = {}
    picked = []
    for r in rows:
        if seen.get(r["doc_id"], 0) >= args.per_doc:
            continue
        seen[r["doc_id"]] = seen.get(r["doc_id"], 0) + 1
        picked.append(r)
        if len(picked) >= args.limit:
            break
    if args.json:
        out = []
        for r in picked:
            item = dict(r)
            item["snippet"] = make_snippet(r["ctext"], stems)
            out.append(item)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    if not picked:
        print("ничего не найдено")
        return 1
    for r in picked:
        print(f"{r['doc_id']}  п.{r['clause']}  [{r['version']}]")
        print(f"  {r['kind']} {r['number']} от {r['doc_date']} — {r['status']}"
              + (f" · {r['cheading']}" if r["cheading"] else ""))
        print(f"  стр. {r['line_start']}: {make_snippet(r['ctext'], stems)}")
        print()
    print(f"найдено фрагментов: {len(picked)}; за точным текстом — kb get <doc_id> --clause N")
    return 0


def cmd_docs(args) -> int:
    """В каких документах встречается термин — без чтения текстов."""
    if KB_URL:
        return _remote_docs(args)
    conn = db_connect(create=False)
    match = f"{{body_s}} : ({build_query(args.query, exact=args.exact)})"
    where, params = ["chunks_fts match ?"], [match]
    if args.scope:
        where.append("d.scope = ?")
        params.append(args.scope)
    if args.status:
        where.append("d.status = ?")
        params.append(args.status)
    if not args.any_status:
        where.append("d.status != 'утратил силу'")
    where.append("v.current = 1")
    sql = f"""
        select f.doc_id, count(*) as hits, group_concat(distinct f.clause) as clauses,
               d.title, d.kind, d.number, d.doc_date, d.status, d.scope
        from chunks_fts f
        join documents d on d.id = f.doc_id
        join versions v on v.doc_id = f.doc_id and v.version = f.version
        where {' and '.join(where)}
        group by f.doc_id
        order by hits desc
    """
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as exc:
        die(f"запрос не разобран ({exc}); попробуйте короче или в кавычках")
    total_sql = f"""
        select count(*) c from documents d join versions v
          on v.doc_id = d.id and v.current = 1
        where 1=1
          {"and d.scope = ?" if args.scope else ""}
          {"and d.status != 'утратил силу'" if not args.any_status else ""}
    """
    total = conn.execute(total_sql, ([args.scope] if args.scope else [])).fetchone()["c"]
    if args.json:
        print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=1))
        return 0 if rows else 1
    if not rows:
        print(f"ни в одном из {total} документов нет такого термина")
        return 1
    table_rows = []
    for r in rows:
        clauses = str(r["clauses"] or "").split(",")[:8]
        table_rows.append([
            str(r["hits"]),
            r["doc_id"],
            f"{r['kind']} {r['number']}".strip(),
            r["status"],
            ", ".join(clauses) + ("…" if len(str(r["clauses"] or "").split(",")) > 8 else ""),
        ])
    print(table(table_rows, ["вхожд.", "документ", "вид/номер", "статус", "пункты"]))
    print(f"\nдокументов с совпадениями: {len(rows)} из {total}; "
          f"подробности — kb find \"{args.query}\" --per-doc 3")
    return 0


def current_version(meta: dict) -> str:
    cur = meta.get("current_version")
    if cur:
        return str(cur)
    return str(meta["versions"][-1]["version"]) if meta.get("versions") else ""


def cmd_get(args) -> int:
    if KB_URL:
        return _remote_get(args)
    manifest = load_manifest()
    meta = manifest["documents"].get(args.doc_id)
    if not meta:
        candidates = [d for d in manifest["documents"] if args.doc_id.lower() in d.lower()]
        if candidates:
            die(f"нет такого id. Похожие: {', '.join(candidates[:5])}")
        die(f"нет такого id: {args.doc_id} (см. kb list)")
    version = args.version or current_version(meta)
    entry = next((v for v in meta["versions"] if str(v["version"]) == str(version)), None)
    if not entry:
        die(f"нет версии {version}; есть: {', '.join(str(v['version']) for v in meta['versions'])}")
    if not entry.get("txt"):
        die(f"{args.doc_id}@{version}: текста нет (скан или битый текстовый слой) — цитировать нечего")
    txt = KB_ROOT / entry.get("txt", "")
    if not txt.exists():
        die(f"нет файла текста: {txt}")
    if args.clause:
        conn = db_connect(create=False)
        rows = conn.execute(
            "select text, line_start, line_end from chunks where doc_id=? and version=? and clause=?"
            " order by id",
            (args.doc_id, str(version), str(args.clause)),
        ).fetchall()
        if not rows:
            have = [r["clause"] for r in conn.execute(
                "select clause from chunks where doc_id=? and version=? order by id",
                (args.doc_id, str(version))).fetchall()]
            die(f"нет пункта {args.clause}. Есть: {', '.join(have)}")
        if args.json:
            addr = str(txt.relative_to(KB_ROOT))
            print(json.dumps([dict(r) | {"doc_id": args.doc_id, "version": str(version), "addr": addr}
                              for r in rows], ensure_ascii=False, indent=1))
            return 0
        rel = txt.relative_to(KB_ROOT)
        if len(rows) > 1:
            print(f"# номер {args.clause} встречается {len(rows)} раз (пункт и приложение) — показаны все")
        for r in rows:
            print(f"# {args.doc_id} п.{args.clause} [{version}]  {rel}:{r['line_start']}-{r['line_end']}")
            print(r["text"])
            print()
        return 0
    lines = txt.read_text(encoding="utf-8", errors="replace").splitlines()
    a, b = 1, len(lines)
    if args.lines:
        try:
            a_s, b_s = args.lines.split(":")
            a, b = int(a_s), int(b_s)
        except ValueError:
            die("--lines ждёт формат 12:40")
    print(f"# {args.doc_id} [{version}] строки {a}-{b} из {len(lines)}")
    print("\n".join(f"{i}|{lines[i-1]}" for i in range(a, min(b, len(lines)) + 1)))
    return 0


def cmd_doc(args) -> int:
    if KB_URL:
        return _remote_doc(args)
    manifest = load_manifest()
    meta = manifest["documents"].get(args.doc_id)
    if not meta:
        die(f"нет такого id: {args.doc_id}")
    if args.json:
        print(json.dumps({args.doc_id: meta}, ensure_ascii=False, indent=1))
        return 0
    print(f"{meta.get('title','')}")
    print(f"  id: {args.doc_id}   вид: {meta.get('kind','')}   номер/дата: {meta.get('number','')} / {meta.get('date','')}")
    print(f"  орган: {meta.get('org','')}   скоуп: {meta.get('scope','')}   статус: {meta.get('status','')}")
    print(f"  текущая версия: {current_version(meta)}")
    for v in meta.get("versions", []):
        src = v.get("source") or {}
        mark = "*" if v.get("current") else " "
        print(f"   {mark} {v.get('version'):<12} {v.get('retrieved_at','')}  текст: {'да' if v.get('text_extracted') else 'НЕТ'}"
              f"  источник: {src.get('type','')} {src.get('url','')}")
    rels = meta.get("relations") or {}
    link = {k: v for k, v in rels.items() if v}
    if link:
        print("  связи:")
        for k, v in link.items():
            print(f"   {k}: {', '.join(map(str, v))}")
    return 0


def cmd_list(args) -> int:
    if KB_URL:
        return _remote_list(args)
    manifest = load_manifest()
    rows = []
    stale_days = args.stale if isinstance(args.stale, int) else 180
    for doc_id, meta in sorted(manifest["documents"].items()):
        if args.scope and meta.get("scope") != args.scope:
            continue
        if args.status and meta.get("status") != args.status:
            continue
        ver = current_version(meta)
        entry = next((v for v in meta["versions"] if str(v["version"]) == str(ver)), {})
        retrieved = str(entry.get("retrieved_at") or "")
        if args.stale:
            try:
                age = (date.today() - date.fromisoformat(retrieved)).days
            except ValueError:
                age = 9999
            if age < stale_days:
                continue
        rows.append([
            doc_id,
            f"{meta.get('kind','')} {meta.get('number','')}".strip(),
            str(meta.get("date", "")),
            meta.get("org", "")[:24],
            meta.get("status", ""),
            ver,
            "нет" if not entry.get("text_extracted") else retrieved,
            (meta.get("title") or "")[:70],
        ])
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    if not rows:
        print("в базе нет документов по фильтру")
        return 0
    print(table(rows, ["id", "вид/номер", "дата", "орган", "статус", "версия", "получен", "заголовок"]))
    print(f"\nвсего: {len(rows)}")
    return 0


def cmd_rel(args) -> int:
    if args.rel not in RELS:
        die(f"связь должна быть одной из: {', '.join(RELS)}")
    manifest = load_manifest()
    for doc_id in (args.doc_id, args.target):
        if doc_id not in manifest["documents"]:
            die(f"нет документа {doc_id}")
    rels = manifest["documents"][args.doc_id].setdefault("relations", {r: [] for r in RELS})
    if args.target not in rels.setdefault(args.rel, []):
        rels[args.rel].append(args.target)
    save_manifest(manifest)
    cmd_reindex(argparse.Namespace(doc=args.doc_id))
    print(f"{args.doc_id} --{args.rel}--> {args.target}")
    return 0


def cmd_status(args) -> int:
    if args.status not in STATUSES:
        die(f"статус должен быть одним из: {', '.join(STATUSES)}")
    manifest = load_manifest()
    meta = manifest["documents"].get(args.doc_id)
    if not meta:
        die(f"нет документа {args.doc_id}")
    meta["status"] = args.status
    save_manifest(manifest)
    cmd_reindex(argparse.Namespace(doc=args.doc_id))
    print(f"{args.doc_id}: статус «{args.status}»")
    return 0


def cmd_check(args) -> int:
    manifest = load_manifest()
    problems = []
    for doc_id, meta in sorted(manifest["documents"].items()):
        for v in meta.get("versions", []):
            f = KB_ROOT / (v.get("file") or "")
            t = KB_ROOT / (v.get("txt") or "")
            tag = f"{doc_id}@{v.get('version')}"
            # `file` может отсутствовать: в опубликованной базе лежат только .txt,
            # исходный PDF/DOCX остаётся на машине-владельце.
            if v.get("file"):
                if not f.exists():
                    problems.append(f"{tag}: нет файла {f}")
                    continue
                if v.get("sha256") and sha256(f) != v["sha256"]:
                    problems.append(f"{tag}: файл изменён после добавления (hash не совпадает)")
            if not v.get("txt"):
                problems.append(f"{tag}: текста нет (скан или битый текстовый слой) — цитировать нельзя")
                continue
            if not t.exists():
                problems.append(f"{tag}: нет .txt")
            elif v.get("txt_sha256") and sha256(t) != v["txt_sha256"]:
                problems.append(f"{tag}: .txt изменён в обход kb (hash не совпадает)")
            elif not v.get("text_extracted", True):
                problems.append(f"{tag}: текст не извлечён (скан) — цитировать нельзя")
    conn = db_connect(create=False) if DB.exists() else None
    if conn is None:
        problems.append("нет kb.db — выполните `kb reindex`")
    else:
        indexed = {r["doc_id"]: r["n"] for r in conn.execute(
            "select doc_id, count(*) n from chunks group by doc_id")}
        for doc_id, meta in manifest["documents"].items():
            if doc_id not in indexed and any(v.get("text_extracted") for v in meta.get("versions", [])):
                problems.append(f"{doc_id}: в индексе нет пунктов — `kb reindex --doc {doc_id}`")
    if problems:
        print("проблемы:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("ок: манифест, диск и индекс согласованы")
    return 0


def cmd_stats(args) -> int:
    manifest = load_manifest()
    conn = db_connect(create=False) if DB.exists() else None
    rows = []
    for scope in SCOPES:
        docs = [d for d, m in manifest["documents"].items() if m.get("scope") == scope]
        chunks = conn.execute("select count(*) c from chunks where doc_id in (%s)" %
                              ",".join("?" * len(docs)), docs).fetchone()["c"] if docs and conn else 0
        rows.append([scope, str(len(docs)), str(chunks)])
    print(table(rows, ["скоуп", "документов", "пунктов"]))
    if conn:
        tot = conn.execute("select count(*) c from chunks").fetchone()["c"]
        print(f"\nвсего пунктов в индексе: {tot}")
    return 0



# ---------------------------------------------------------------- удалённая база

KB_URL = os.environ.get("KB_URL", "").rstrip("/")
KB_TOKEN = os.environ.get("KB_TOKEN", "")
REMOTE_CMDS = {"list", "docs", "find", "get", "doc", "export"}


def remote(cmd: str, **params) -> dict:
    qs = {"cmd": cmd}
    for k, v in params.items():
        if v is None or v is False:
            continue
        qs[k] = "1" if v is True else str(v)
    url = f"{KB_URL}/kb?" + urllib.parse.urlencode(qs)
    headers = {"X-KB-Token": KB_TOKEN} if KB_TOKEN else {}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        die(f"сервер базы ответил {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}")
    except (urllib.error.URLError, OSError) as exc:
        die(f"нет связи с базой {KB_URL}: {exc}")


def _remote_find(args) -> int:
    data = remote("find", q=args.query, limit=args.limit, per_doc=args.per_doc, scope=args.scope,
                  status=args.status, any_status=args.any_status, exact=args.exact)
    rows = data.get("rows") or []
    if not rows:
        print("ничего не найдено")
        return 1
    for r in rows:
        print(f"{r['doc_id']}  п.{r['clause']}  [{r['version']}]")
        print(f"  {r['kind']} {r['number']} от {r['doc_date']} — {r['status']}"
              + (f" · {r['cheading']}" if r.get("cheading") else ""))
        print(f"  стр. {r['line_start']}: {r.get('snippet', '')}")
        print()
    print(f"найдено фрагментов: {len(rows)} (база: {KB_URL})")
    return 0


def _remote_docs(args) -> int:
    data = remote("docs", q=args.query, scope=args.scope, status=args.status,
                  any_status=args.any_status, exact=args.exact)
    rows, total = data.get("rows") or [], data.get("total", 0)
    if not rows:
        print(f"ни в одном из {total} документов нет такого термина")
        return 1
    body = []
    for r in rows:
        clauses = str(r.get("clauses") or "").split(",")[:8]
        body.append([str(r["hits"]), r["doc_id"], f"{r['kind']} {r['number']}".strip(),
                     r["status"], ", ".join(clauses)])
    print(table(body, ["вхожд.", "документ", "вид/номер", "статус", "пункты"]))
    print(f"\nдокументов с совпадениями: {len(rows)} из {total} (база: {KB_URL})")
    return 0


def _remote_get(args) -> int:
    data = remote("get", id=args.doc_id, clause=args.clause, version=args.version)
    rows = data.get("rows") or []
    if not rows:
        print("ничего не найдено")
        return 1
    for r in rows:
        print(f"# {r['doc_id']} п.{args.clause or '-'} [{r['version']}]  {r['addr']}:{r['line_start']}-{r['line_end']}")
        print(r["text"])
        print()
    return 0


def _remote_doc(args) -> int:
    data = remote("doc", id=args.doc_id)
    meta = (data.get("rows") or {}).get(args.doc_id) if isinstance(data.get("rows"), dict) else None
    if not meta:
        print("нет такого документа")
        return 1
    print(meta.get("title", ""))
    print(f"  id: {args.doc_id}   вид: {meta.get('kind','')}   номер/дата: {meta.get('number','')} / {meta.get('date','')}")
    print(f"  орган: {meta.get('org','')}   скоуп: {meta.get('scope','')}   статус: {meta.get('status','')}")
    print(f"  текущая версия: {meta.get('current_version','')}")
    for v in meta.get("versions", []):
        print(f"   {'*' if v.get('current') else ' '} {str(v.get('version')):<12} {v.get('retrieved_at','')}"
              f"  текст: {'да' if v.get('text_extracted') else 'НЕТ'}")
    return 0


def _remote_list(args) -> int:
    data = remote("list", scope=args.scope, status=args.status,
                  stale=args.stale if args.stale else None)
    rows = data.get("rows") or []
    if not rows:
        print("в базе нет документов по фильтру")
        return 0
    print(table(rows, ["id", "вид/номер", "дата", "орган", "статус", "версия", "получен", "заголовок"]))
    print(f"\nвсего: {len(rows)} (база: {KB_URL})")
    return 0


def cmd_serve(args) -> None:  # noqa: C901
    """Только чтение: list/docs/find/get/doc/stats. Токен — если задан."""
    token = args.token or os.environ.get("KB_TOKEN", "")
    if not token and not load_tokens() and args.host not in ("127.0.0.1", "localhost", "::1"):
        die("без токена слушать можно только 127.0.0.1: задайте --token или KB_TOKEN")
    script = str(Path(__file__).resolve())
    allowed_flags = {"q", "limit", "per_doc", "scope", "status", "any_status", "exact", "id",
                     "clause", "version", "stale"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "kb/1.0"

        def _json(self, payload, code=200):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            u = urllib.parse.urlparse(self.path)
            if u.path == "/healthz":
                return self._json({"ok": True, "docs": KB_ROOT.name})
            if u.path != "/kb":
                return self._json({"error": "not found"}, 404)
            presented = self.headers.get("X-KB-Token", "")
            toks = load_tokens()
            if toks:
                scopes = token_scopes(presented)
                if scopes is None:
                    return self._json({"error": "forbidden"}, 403)
            elif token and presented != token:
                return self._json({"error": "forbidden"}, 403)
            else:
                scopes = "all"
            qs = urllib.parse.parse_qs(u.query)
            cmd = (qs.get("cmd") or [""])[0]
            if cmd not in REMOTE_CMDS:
                return self._json({"error": f"cmd must be one of {sorted(REMOTE_CMDS)}"}, 400)
            cmdline = [sys.executable, script, cmd]
            if cmd in ("get", "doc", "export"):
                cmdline.append((qs.get("id") or [""])[0])
            elif cmd in ("find", "docs"):
                cmdline.append((qs.get("q") or [""])[0])
            for flag in ("limit", "per_doc", "scope", "status", "clause", "version", "stale"):
                if qs.get(flag):
                    cmdline += [f"--{flag.replace('_', '-')}", qs[flag][0]]
            for flag in ("any_status", "exact"):
                if qs.get(flag):
                    cmdline.append("--" + flag.replace("_", "-"))
            cmdline.append("--json")
            proc = subprocess.run(cmdline, capture_output=True, text=True)
            if proc.returncode not in (0, 1):
                return self._json({"error": proc.stderr.strip()[:500]}, 500)
            try:
                payload = json.loads(proc.stdout or "null")
            except json.JSONDecodeError:
                return self._json({"error": "bad json from kb"}, 500)
            manifest = load_manifest()
            if cmd in ("get", "export", "doc"):
                doc_id = (qs.get("id") or [""])[0]
                if scopes != "all" and scope_of(doc_id, manifest) not in scopes:
                    return self._json({"error": f"нет доступа к скоупу {scope_of(doc_id, manifest)}"}, 403)
            if cmd == "docs":
                rows = [r for r in (payload or [])
                        if scopes == "all" or scope_of(r.get("doc_id"), manifest) in scopes]
                return self._json({"rows": rows, "total": _total_docs(qs, scopes)})
            if cmd == "find":
                rows = [r for r in (payload or [])
                        if scopes == "all" or scope_of(r.get("doc_id"), manifest) in scopes]
                return self._json({"rows": rows})
            if cmd == "get":
                return self._json({"rows": payload or []})
            if cmd == "doc":
                return self._json({"rows": payload or {}})
            if cmd == "export":
                return self._json(payload or {})
            if cmd == "list":
                rows = [r for r in (payload or [])
                        if scopes == "all" or scope_of(r[0], manifest) in scopes]
                return self._json({"rows": rows})
            return self._json({"rows": payload})

        def log_message(self, format, *a):  # noqa: A002
            if args.verbose:
                sys.stderr.write("%s - %s\n" % (self.address_string(), format % a))

    def _total_docs(qs, scopes="all") -> int:
        manifest = load_manifest()
        scope = (qs.get("scope") or [None])[0]
        any_status = bool(qs.get("any_status"))
        n = 0
        for meta in manifest["documents"].values():
            if scope and meta.get("scope") != scope:
                continue
            if scopes != "all" and meta.get("scope") not in scopes:
                continue
            if not any_status and meta.get("status") == "утратил силу":
                continue
            n += 1
        return n

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"kb serve: http://{args.host}:{args.port}/kb  (база {KB_ROOT}, токен: {'да' if token else 'нет'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nостановлено")



# ---------------------------------------------------------------- каталог и выгрузка

STOP_KW = set("""который которая которые которое этого этот эта эти также быть может можно
должен должна должны должно если или либо чтобы кроме после перед между через является
устанавливает требования требований соответствии согласно настоящего настоящий пункт
пунктах порядке случае случаях прочие другие иные всего более менее число""".split())


def _keywords(text: str, n: int = 10) -> list[str]:
    cnt, forms = Counter(), {}
    for w in re.findall(r"[а-яёa-z][а-яёa-z-]{5,}", text.lower()):
        if w in STOP_KW or (w.endswith("ого") and len(w) < 7):
            continue
        st = stem(w)
        cnt[st] += 1
        forms.setdefault(st, Counter())[w] += 1
    out = []
    for st, _ in cnt.most_common(n * 2):
        out.append(forms[st].most_common(1)[0][0])
        if len(out) >= n:
            break
    return out


def cmd_catalog(args) -> None:
    """Публичный каталог: реквизиты + ключевые слова, без текста документов."""
    manifest = load_manifest()
    reg = load_registry()
    items = []
    for doc_id, meta in manifest["documents"].items():
        if args.scope and meta.get("scope") != args.scope:
            continue
        if not args.any_status and meta.get("status") == "утратил силу":
            continue
        cur = next((v for v in meta.get("versions", []) if v.get("current")), {})
        text = ""
        txt_rel = cur.get("txt")
        if txt_rel and (KB_ROOT / txt_rel).exists():
            text = (KB_ROOT / txt_rel).read_text(encoding="utf-8", errors="replace")
        items.append({
            "id": doc_id,
            "kind": meta.get("kind", ""),
            "number": meta.get("number", ""),
            "date": meta.get("date", ""),
            "org": meta.get("org", ""),
            "scope": meta.get("scope", ""),
            "status": meta.get("status", ""),
            "version": meta.get("current_version", ""),
            "title": meta.get("title", ""),
            "keywords": _keywords(text, args.keywords) if text else [],
            "chars": len(text),
            "sha256_txt": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else "",
            "relations": meta.get("relations", {}),
        })
    for doc_id, rec in sorted(reg["documents"].items()):
        if doc_id in manifest["documents"]:
            continue
        if args.scope and rec.get("scope") != args.scope:
            continue
        items.append({"id": doc_id, "kind": rec.get("kind", ""), "number": rec.get("number", ""),
                      "date": rec.get("date", ""), "org": rec.get("org", ""),
                      "scope": rec.get("scope", ""), "status": "нужен текст", "version": "",
                      "title": rec.get("title", ""), "keywords": [], "chars": 0,
                      "sha256_txt": "", "relations": {}})
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return
    out = ["# Каталог документов", "",
           "Только реквизиты и ключевые слова — тексты документов в каталог не входят.", "",
           "| id | вид/номер | дата | орган | скоуп | статус | ключевые слова |",
           "|---|---|---|---|---|---|---|"]
    for it in items:
        out.append(f"| {it['id']} | {it['kind']} {it['number']} | {it['date']} | {it['org']} | "
                   f"{it['scope']} | {it['status']} | {', '.join(it['keywords'])} |")
    got = sum(1 for it in items if it["status"] != "нужен текст")
    out += ["", f"Документов в каталоге: {len(items)}; с текстом: {got}; ждут текста: {len(items) - got}."]
    body = "\n".join(out) + "\n"
    if args.out:
        Path(args.out).write_text(body, encoding="utf-8")
        print(f"каталог: {args.out} — документов {len(items)}, {len(body)} симв. "
              f"(≈{len(body)//4} токенов)")
    else:
        print(body)


def cmd_export(args) -> None:
    """Отдать документ целиком (txt-версии) — для скачивания клиентом."""
    manifest = load_manifest()
    meta = manifest["documents"].get(args.doc_id)
    if not meta:
        die(f"нет документа {args.doc_id}")
    files = {}
    for v in meta.get("versions", []):
        if args.version and str(v.get("version")) != args.version:
            continue
        rel = v.get("txt")
        if rel and (KB_ROOT / rel).exists():
            txt = (KB_ROOT / rel).read_text(encoding="utf-8", errors="replace")
            files[Path(rel).name] = {"text": txt,
                                     "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest()}
    if not files:
        die(f"у {args.doc_id} нет текстовых версий (сканы не выгружаются)")
    print(json.dumps({"meta": meta, "files": files}, ensure_ascii=False))


def cmd_pull(args) -> None:
    """Скачать документ в локальную базу (каталог знает, что качать)."""
    base = (args.url or KB_URL).rstrip("/")
    if not base:
        die("не задан адрес базы: --url или KB_URL")
    token = args.token or KB_TOKEN
    url = f"{base}/kb?" + urllib.parse.urlencode({"cmd": "export", "id": args.doc_id})
    req = urllib.request.Request(url, headers={"X-KB-Token": token} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        die(f"сервер ответил {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}")
    except (urllib.error.URLError, OSError) as exc:
        die(f"нет связи с {base}: {exc}")

    meta = data["meta"]
    doc_id = args.doc_id
    scope = meta.get("scope", "npa")
    dest = CORPUS / scope / doc_id
    dest.mkdir(parents=True, exist_ok=True)
    bad = []
    for name, item in (data.get("files") or {}).items():
        text = item["text"] if isinstance(item, dict) else item
        want = item.get("sha256") if isinstance(item, dict) else None
        got = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if want and want != got:
            bad.append(f"{name}: ожидался {want[:12]}…, получен {got[:12]}…")
            continue
        (dest / name).write_text(text, encoding="utf-8")
    if bad:
        die("файл повреждён при передаче, ничего не записано:\n  " + "\n  ".join(bad))
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    manifest = load_manifest()
    entry = dict(meta)
    entry["versions"] = [dict(v) for v in meta.get("versions", [])]
    for v in entry["versions"]:
        rel = v.get("txt")
        if rel:
            v["txt"] = str(CORPUS.relative_to(KB_ROOT) / scope / doc_id / Path(rel).name)
        if v.get("file"):
            v.pop("file", None)  # исходный pdf не выгружается
    entry.setdefault("sources", [])
    entry["pulled_from"] = {"url": base, "at": date.today().isoformat()}
    manifest["documents"][doc_id] = entry
    save_manifest(manifest)
    print(f"документ {doc_id} выгружен в {dest.relative_to(KB_ROOT)} "
          f"({len(data.get('files') or {})} файл(ов)); индекс пересобирается…")
    cmd_reindex(argparse.Namespace(doc=None, quiet=False))

# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="kb", description="Единая база документов (НПА, ГОСТ, методики)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="создать структуру базы").set_defaults(func=cmd_init)

    a = sub.add_parser("add", help="добавить документ или версию")
    a.add_argument("file")
    a.add_argument("--title")
    a.add_argument("--kind", help="приказ, постановление, ГОСТ, методика, письмо…")
    a.add_argument("--org")
    a.add_argument("--number")
    a.add_argument("--date", help="дата документа ГГГГ-ММ-ДД")
    a.add_argument("--scope", choices=SCOPES)
    a.add_argument("--status")
    a.add_argument("--id")
    a.add_argument("--version")
    a.add_argument("--source-type", default="manual", help="pravo|cntd|securitm|manual|файл заказчика")
    a.add_argument("--source-url", default="")
    a.add_argument("--note", default="")
    a.add_argument("--retrieved", help="дата получения ГГГГ-ММ-ДД")
    a.add_argument("--current", action="store_true", help="сделать эту версию текущей")
    a.set_defaults(func=cmd_add)

    r = sub.add_parser("reindex", help="пересобрать индекс")
    r.add_argument("--doc")
    r.set_defaults(func=cmd_reindex)

    f = sub.add_parser("find", help="поиск по пунктам")
    f.add_argument("query")
    f.add_argument("--scope", choices=SCOPES)
    f.add_argument("--status")
    f.add_argument("--limit", type=int, default=8)
    f.add_argument("--per-doc", type=int, default=2)
    f.add_argument("--exact", action="store_true", help="искать дословно, без снятия окончаний")
    f.add_argument("--any-status", action="store_true", help="включать утратившие силу документы")
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_find)

    g = sub.add_parser("get", help="точный текст пункта или диапазона строк")
    g.add_argument("doc_id")
    g.add_argument("--clause")
    g.add_argument("--lines")
    g.add_argument("--version")
    g.add_argument("--json", action="store_true")
    g.set_defaults(func=cmd_get)

    d = sub.add_parser("doc", help="паспорт документа")
    d.add_argument("doc_id")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_doc)

    dc = sub.add_parser("docs", help="в каких документах есть термин (без чтения текстов)")
    dc.add_argument("query")
    dc.add_argument("--scope", choices=SCOPES)
    dc.add_argument("--status")
    dc.add_argument("--exact", action="store_true")
    dc.add_argument("--any-status", action="store_true")
    dc.add_argument("--json", action="store_true")
    dc.set_defaults(func=cmd_docs)

    l = sub.add_parser("list", help="перечень документов")
    l.add_argument("--scope", choices=SCOPES)
    l.add_argument("--status")
    l.add_argument("--stale", nargs="?", const=180, type=int, help="не сверялся дольше N дней (по умолчанию 180)")
    l.add_argument("--json", action="store_true")
    l.set_defaults(func=cmd_list)

    rl = sub.add_parser("rel", help="связь между документами")
    rl.add_argument("doc_id")
    rl.add_argument("rel", choices=RELS)
    rl.add_argument("target")
    rl.set_defaults(func=cmd_rel)

    st = sub.add_parser("status", help="статус документа")
    st.add_argument("doc_id")
    st.add_argument("status")
    st.set_defaults(func=cmd_status)

    pl2 = sub.add_parser("plan", help="реестр нужных документов: import / list")
    pl2.add_argument("plan_action", nargs="?", choices=["import", "list"])
    pl2.add_argument("file")
    pl2.add_argument("--missing", action="store_true")
    pl2.add_argument("--json", action="store_true")
    pl2.set_defaults(func=cmd_plan)

    tk = sub.add_parser("token", help="персональные токены: add / list / rm")
    tk.add_argument("token_action", nargs="?", choices=["add", "list", "rm"])
    tk.add_argument("--label")
    tk.add_argument("--scope", action="append")
    tk.set_defaults(func=cmd_token)

    cat = sub.add_parser("catalog", help="публичный каталог: реквизиты и ключевые слова, без текста")
    cat.add_argument("--scope")
    cat.add_argument("--keywords", type=int, default=10)
    cat.add_argument("--any-status", action="store_true")
    cat.add_argument("--out", help="сохранить в файл (.md)")
    cat.add_argument("--json", action="store_true")
    cat.set_defaults(func=cmd_catalog)

    ex = sub.add_parser("export", help="отдать текст документа целиком (для выгрузки клиентом)")
    ex.add_argument("doc_id")
    ex.add_argument("--version")
    ex.add_argument("--json", action="store_true")
    ex.set_defaults(func=cmd_export)

    pl = sub.add_parser("pull", help="скачать документ в локальную базу")
    pl.add_argument("doc_id")
    pl.add_argument("--url")
    pl.add_argument("--token")
    pl.set_defaults(func=cmd_pull)

    sv = sub.add_parser("serve", help="отдать базу по HTTP только для чтения")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8770)
    sv.add_argument("--token", default="")
    sv.add_argument("--verbose", action="store_true")
    sv.set_defaults(func=cmd_serve)

    sub.add_parser("check", help="сверка манифест ↔ диск ↔ индекс").set_defaults(func=cmd_check)
    sub.add_parser("stats", help="сводка по скоупам").set_defaults(func=cmd_stats)

    args = p.parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
