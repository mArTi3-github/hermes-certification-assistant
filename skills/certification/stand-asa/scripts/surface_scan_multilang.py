#!/usr/bin/env python3
"""Адаптер к surface_scan.py для мультистековых продуктов.

Поддерживаются стеки:
- C# / ASP.NET Core: сгенерированные и ручные контроллеры (`[HttpX]` + `[Route]`),
  а также маршруты, объявленные только в swagger-контрактах (`*.yaml`) сервисов,
  у которых контроллер генерируется на сборке.
- TypeScript / NestJS (Express): `@Controller` + `@Get/@Post/...` в BFF-сервере,
  websocket-шлюз (`@SubscribeMessage`).
- Go: MCP-сервер по Streamable HTTP (инструменты `sdk.AddTool`, служебные маршруты).

Контракт surface.json (`attack-surface/1`) и HTML-рендер берутся из surface_scan.py.

Каталоги BFF и MCP задаются флагами `--bff-dir` и `--mcp-dir` (пути относительно
`--root`). Без флагов ищутся автоматически: BFF — каталог `src` внутри `bff-server`/
`bff*`; MCP — верхнеуровневый каталог с `go.mod`.

Подход тот же, что и в базовом экстракторе: статический анализ по исходникам,
без сборки и без запуска; граф вызовов эвристический (по типам полей/параметров),
неразрешённые вызовы считаются и печатаются в карточках.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import surface_scan as base  # noqa: E402  (render_html, VALIDATION_LABELS, repo_stats)

TOOL_VERSION = "0.2.0"
SKIP_PARTS = {".git", "node_modules", "bin", "obj", "dist", "build", "tests", "test",
              ".vs", "packages", "mocks", "storybook", "coverage"}


def skipped(p: Path, root: Path | None = None) -> bool:
    """Служебные каталоги и мок-серверы (*.Mock) в поверхность не входят.

    Проверяются только части пути относительно корня: абсолютные родители
    (`.../build/...`, `.../test/...`) к источнику продукта отношения не имеют,
    и по ним раньше молча отбрасывался весь C#/NestJS-код.
    """
    parts = p.parts
    if root is not None:
        try:
            parts = p.relative_to(root).parts
        except ValueError:
            pass
    for s in parts:
        low = s.lower()
        if low in SKIP_PARTS or low.endswith(".mock") or low == "mock":
            return True
    return False
AUTH_PATTERNS = [
    ("authorize-attribute", r"\[\s*Authorize\b"),
    ("use-guards", r"@UseGuards\("),
    ("token-guard", r"class\s+\w*(?:Token|Auth)Guard\b"),
    ("jwt", r"\bJwt(?:Bearer|SecurityToken|Auth)\w*"),
    ("bearer", r"\bBearer\s"),
    ("authenticate-middleware", r"authenticate\(\s*authenticator"),
]


# ---------------------------------------------------------------------------
# Общие утилиты
# ---------------------------------------------------------------------------

def read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def match_brace(text: str, pos: int) -> int:
    """Позиция закрывающей скобки для { в pos (или -1)."""
    depth, i, n = 0, pos, len(text)
    in_str, quote = False, ""
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                in_str = False
        elif ch in "\"'":
            in_str, quote = True, ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def norm_route(p: str) -> str:
    p = (p or "").strip()
    p = re.sub(r"^~?/", "", p)
    p = re.sub(r"/+", "/", p)
    return "/" + p


def pattern_key(method: str, path: str) -> str:
    return f"{method} {path.lower()}"


def covered_by_template(method: str, path: str, existing: set[str]) -> bool:
    """path покрыт шаблоном из existing: сегменты {x} в шаблоне — любые."""
    segs = path.strip("/").split("/")
    for e in existing:
        em, _, ep = e.partition(" ")
        if em.lower() != method.lower():
            continue
        es = ep.strip("/").split("/")
        if len(es) != len(segs):
            continue
        if all(a == b or (a.startswith("{") and a.endswith("}")) for a, b in zip(es, segs)):
            return True
    return False


class Method:
    __slots__ = ("qual", "cls", "name", "file", "line", "end", "body", "lang",
                 "params", "attrs", "text_start", "text_end")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def to_reach(self, depth: int) -> dict:
        return {"qual": self.qual, "file": self.file, "line": self.line, "depth": depth}


# ---------------------------------------------------------------------------
# C# / ASP.NET Core
# ---------------------------------------------------------------------------

CS_CLASS_RE = re.compile(
    r"((?:\[[^\[\]]*\]\s*)+)?"
    r"(?:(?:public|internal|private|protected)\s+)?"
    r"(?:(?:sealed|abstract|static|partial|unsafe|file)\s+)*"
    r"(class|interface|record|struct)\s+(\w+)\s*(?:<[^>{]*>)?\s*"
    r"(?::\s*([^{]+?))?\s*\{", re.S)
CS_ATTR_CHUNK = re.compile(r"\[([^\[\]]*)\]", re.S)
CS_METHOD_RE = re.compile(
    r"((?:\[[^\[\]]*\]\s*)+)?"
    r"((?:(?:public|private|protected|internal|static|async|virtual|override|sealed|new|partial|extern|abstract|unsafe)\s+)+)"
    r"([\w<>\[\],\.\?]+(?:\s*<[^;{}()]*>)?)\s+(\w+)\s*\(", re.S)


def cs_attrs(chunk: str | None) -> list[str]:
    if not chunk:
        return []
    out = []
    for m in CS_ATTR_CHUNK.finditer(chunk):
        inner = m.group(1)
        # [A, B(x), C] → каждый элемент отдельно; аргументы оставляем в строке
        depth = 0
        cur = ""
        for ch in inner:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                out.append(cur.strip())
                cur = ""
            else:
                cur += ch
        if cur.strip():
            out.append(cur.strip())
    return out


def cs_split_params(text: str) -> list[dict]:
    """Разбор списка параметров C# в верхнеуровневые элементы."""
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur)
    return [p.strip() for p in out if p.strip()]


def cs_param(p: str) -> dict:
    attrs = cs_attrs(re.findall(r"\(([^()]*)\)", p)[0:0] and None) if False else []
    am = re.match(r"^\s*((?:\[[^\]]*\]\s*)+)(.*)$", p, re.S)
    rest = p
    if am:
        attrs = cs_attrs(am.group(1))
        rest = am.group(2)
    rest = rest.strip().rstrip(",").strip()
    default = ""
    if "=" in rest:
        rest, default = rest.split("=", 1)
        default = default.strip()
    parts = rest.rsplit(" ", 1)
    if len(parts) == 2:
        typ, name = parts[0].strip(), parts[1].strip().lstrip("@")
    else:
        typ, name = "", parts[0].strip().lstrip("@")
    attr_l = " ".join(attrs).lower()
    if "frombody" in attr_l:
        kind = "file-upload" if "iformfile" in typ.lower() or "stream" in typ.lower() else (
            "body-model" if typ[:1].isupper() and "?" not in typ else "body-scalar")
    elif "fromform" in attr_l:
        kind = "file-upload" if "iformfile" in typ.lower() else "form"
    elif "fromroute" in attr_l:
        kind = "path"
    elif "fromquery" in attr_l or "fromheader" in attr_l:
        kind = "query"
    elif "fromservices" in attr_l:
        kind = "dependency"
    elif "cancellationtoken" in typ.lower():
        kind = "framework-object"
    elif typ[:1].isupper() and "iformfile" in typ.lower():
        kind = "file-upload"
    else:
        kind = "?"
    return {"name": name, "annotation": typ, "default": default, "kind": kind, "attrs": attrs}


class CsRepo:
    """Индекс C#: классы, методы, поля, реализаций интерфейсов."""

    def __init__(self, root: Path):
        self.root = root
        self.methods: dict[str, Method] = {}
        self.by_class: dict[str, list[Method]] = defaultdict(list)
        self.class_methods: dict[tuple[str, str], Method] = {}
        self.fields: dict[str, dict[str, str]] = defaultdict(dict)
        self.local_types: dict[str, dict[str, str]] = defaultdict(dict)
        self.impls: dict[str, list[str]] = defaultdict(list)
        self.classes: dict[str, dict] = {}
        self.errors: list[str] = []
        self._load()

    def _load(self):
        for p in sorted(self.root.rglob("*.cs")):
            if skipped(p, self.root):
                continue
            if p.stat().st_size > 2_000_000:
                continue
            self._parse(p)

    def _parse(self, p: Path):
        text = read(p)
        rel = str(p.relative_to(self.root))
        ns = ""
        m = re.search(r"^\s*namespace\s+([\w\.]+)\s*[;{]", text, re.M)
        if m:
            ns = m.group(1)
        # классы
        spans = []
        for cm in CS_CLASS_RE.finditer(text):
            attrs = cs_attrs(cm.group(1))
            kind, name, bases = cm.group(2), cm.group(3), (cm.group(4) or "")
            if kind != "class":
                continue
            open_pos = cm.end() - 1
            close = match_brace(text, open_pos)
            if close < 0:
                continue
            qual = f"{ns}.{name}" if ns else name
            c = {"name": name, "qual": qual, "file": rel, "line": line_of(text, cm.start(3)),
                 "attrs": attrs, "bases": [b.strip().split("<")[0] for b in bases.split(",") if b.strip()],
                 "start": cm.start(), "open": open_pos, "close": close, "ns": ns, "text": text}
            self.classes[qual] = c
            self.classes.setdefault(name, c)
            spans.append((cm.start(), close, qual, name))
            for b in c["bases"]:
                self.impls[b].append(qual)
            body = text[open_pos:close]
            # поля класса
            for fm in re.finditer(r"(?:private|protected|public|internal)?\s*(?:static\s+|readonly\s+)*"
                                  r"([A-Za-z_][\w\.]*(?:<[^;=()]*?>)?(?:\[\])?\??)\s+([_a-zA-Z]\w*)\s*(?:=|;)", body):
                typ, fname = fm.group(1), fm.group(2)
                if typ in ("class", "return", "new", "get", "set", "var", "this", "using", "namespace"):
                    continue
                self.fields[qual].setdefault(fname, typ)
        # методы (с атрибутами)
        for mm in CS_METHOD_RE.finditer(text):
            attrs = cs_attrs(mm.group(1))
            name = mm.group(4)
            if name in ("if", "for", "while", "switch", "catch", "using", "lock", "return", "new", "nameof"):
                continue
            # найти объемлющий класс
            cls = None
            pos = mm.start()
            for s, e, qual, cname in spans:
                if s <= pos <= e:
                    cls = qual
            if cls is None:
                continue
            # параметры: балансируем скобки от mm.end()-1
            par_open = mm.end() - 1
            depth, i, n = 0, par_open, len(text)
            while i < n:
                if text[i] == "(":
                    depth += 1
                elif text[i] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            if i >= n:
                continue
            params_txt = text[par_open + 1:i]
            after = i + 1
            rest = text[after:after + 200]
            bm = re.match(r"\s*(?:where[^{;]*)?(\{|=>|;)", rest)
            if not bm:
                # продолжение сигнатуры на следующих строках
                nxt = re.search(r"[\{;]|=>", text[after:after + 400])
                if not nxt:
                    continue
                if nxt.group(0) == ";":
                    body = ""
                    body_end = after + nxt.end()
                else:
                    bpos = after + text[after:after + 400].index(nxt.group(0))
                    if nxt.group(0) == "{":
                        be = match_brace(text, bpos)
                    else:
                        be = text.find(";", bpos)
                    body, body_end = text[bpos:be + 1], be
            elif bm.group(1) == "{":
                bpos = after + rest.index("{")
                be = match_brace(text, bpos)
                body, body_end = text[bpos:be + 1], be
            elif bm.group(1) == "=>":
                bpos = after + rest.index("=>")
                be = text.find(";", bpos)
                body, body_end = text[bpos:be + 1], be
            else:  # abstract / interface
                body, body_end = "", after + len(bm.group(0))

            qual_m = f"{cls}.{name}"
            meth = Method(qual=qual_m, cls=cls, name=name, file=rel, line=line_of(text, mm.start(4)),
                          end=line_of(text, body_end), body=body or "", lang="cs",
                          params=cs_split_params(params_txt), attrs=attrs,
                          text_start=pos, text_end=body_end)
            self.methods[qual_m] = meth
            if name not in ("if", "for", "while"):
                self.class_methods.setdefault((cls.split(".")[-1], name), meth)
            self.by_class[cls].append(meth)
            # локальные переменные с типами
            for lm in re.finditer(r"\b(?:var|([A-Z][\w\.]*(?:<[^;()]*?>)?))\s+(\w+)\s*=\s*(?:new\s+([A-Z][\w\.]*(?:<[^{;()]*?>)?)|(.+?));", body):
                typ = lm.group(1) or lm.group(3)
                if typ:
                    self.local_types[qual_m][lm.group(2)] = typ.split(".")[-1]

    def find(self, cls_hint: str | None, name: str) -> Method | None:
        """Разрешить вызов метода по имени класса/интерфейса и имени метода."""
        cands = [name]
        if name.endswith("Async"):
            cands.append(name[:-5])
        else:
            cands.append(name + "Async")
        classes = []
        if cls_hint:
            classes = [cls_hint]
            impls = self.impls.get(cls_hint.split(".")[-1]) or []
            classes += [i.split(".")[-1] for i in impls]
        for cls in classes:
            for cn in cands:
                m = self.class_methods.get((cls, cn))
                if m and m.body:
                    return m
        return None

    def resolve_calls(self, m: Method) -> tuple[list[Method], int]:
        out: list[Method] = []
        unresolved = 0
        fields = self.fields.get(m.cls, {})
        locals_ = self.local_types.get(m.qual, {})
        seen = set()
        for cm in re.finditer(r"\b(\w+)\.(\w+)\s*(?:<[^>]*>)?\s*\(", m.body or ""):
            recv, meth = cm.group(1), cm.group(2)
            typ = None
            if recv in fields:
                typ = fields[recv]
            elif recv in locals_:
                typ = locals_[recv]
            elif recv[:1].isupper():
                typ = recv
            elif recv in ("this", "base"):
                typ = m.cls.split(".")[-1]
                meth = meth
            else:
                continue
            if typ in ("string", "int", "long", "guid", "bool", "list", "array", "console", "task", "jsonconvert",
                       "newtonsoft", "enumerable"):
                continue
            tgt = self.find(typ, meth)
            if tgt and tgt.qual not in seen and tgt.qual != m.qual:
                seen.add(tgt.qual)
                out.append(tgt)
            elif typ and (recv.startswith("_") or recv[:1].isupper()):
                unresolved += 1
        return out, unresolved


CS_VALIDATION = [
    # (kind, weight, regex)
    ("modelstate", 1, r"ModelState\.IsValid"),
    ("tryparse", 1, r"\b(?:Guid|int|long|bool|Enum|DateTime)\.TryParse\b"),
    ("explicit-check", 1, r"if\s*\([^)]*(?:==\s*null|IsNullOrEmpty|IsNullOrWhiteSpace|\.Length|\.Count)[^)]*\)"),
    ("exception-to-400", 1, r"catch\s*\([^)]*Exception[^)]*\)\s*\{[^}]{0,400}(?:BadRequest|NotFound|Unprocessable)"),
    ("fluent-validator", 2, r"AbstractValidator<\s*\w+\s*>"),
    ("custom-validatable", 2, r"\bIValidatableObject\b"),
    ("apicontroller", 0, r"\[ApiController\]"),
]
CS_SINKS = [
    ("process-start", r"\bProcess\.Start\b"),
    ("dynamic-assembly", r"\bAssembly\.(?:Load|LoadFrom|UnsafeLoadFrom)\b"),
    ("type-load", r"\bType\.GetType\("),
    ("deserialization", r"\b(?:BinaryFormatter|SoapFormatter|NetDataContractSerializer)\b"),
    ("raw-sql", r"\b(?:SqlCommand|ExecuteSqlRaw|ExecuteSqlInterpolated|FromSqlRaw|NpgsqlCommand)\b"),
    ("file-write", r"\bFile\.(?:Write|Append|Delete|Move|Copy)\w*\("),
    ("path-combine", r"\bPath\.Combine\("),
    ("outgoing-http", r"\b(?:HttpClient|IHttpClientFactory)\b|\.(?:GetAsync|PostAsync|PutAsync|DeleteAsync|PatchAsync|SendAsync)\s*\("),
    ("reflection-invoke", r"\.Invoke\("),
    ("shell", r"/bin/(?:sh|bash)\b"),
]


def cs_collect(root: Path) -> tuple[list[dict], CsRepo]:
    """Собрать маршруты C# из атрибутов контроллеров."""
    repo = CsRepo(root)
    routes: list[dict] = []
    seen: set[str] = set()
    validated_dtos: dict[str, list[tuple[str, str]]] = defaultdict(list)

    # DTO-признаки: DataAnnotations, IValidatableObject, AbstractValidator
    for p in sorted(root.rglob("*.cs")):
        if skipped(p, root):
            continue
        text = read(p)
        for dm in re.finditer(r"\b(?:class|record)\s+(\w+)([^{;]*)\{", text):
            name = dm.group(1)
            decl_tail = dm.group(2) or ""
            open_pos = dm.end() - 1
            close = match_brace(text, open_pos)
            if close < 0:
                continue
            body = text[open_pos:close]
            sig = []
            if re.search(r"\bIValidatableObject\b", decl_tail):
                sig.append(("custom-validatable", "IValidatableObject"))
            if re.search(r"AbstractValidator\s*<\s*" + re.escape(name) + r"\s*>", text):
                sig.append(("fluent-validator", "AbstractValidator<" + name + ">"))
            da = re.search(r"\[\s*(?:System\.ComponentModel\.DataAnnotations\.)?"
                           r"(Required|Range|StringLength|MaxLength|MinLength|RegularExpression|"
                           r"EmailAddress|Url|Compare|Phone|CreditCard)\s*(?:Attribute\s*)?\(", body)
            if da:
                sig.append(("data-annotations", da.group(1)))
            if sig:
                validated_dtos[name] = sig

    for qual, c in list(repo.classes.items()):
        if "." not in qual:  # только полные имена
            continue
        attrs = c["attrs"]
        class_route = None
        class_auth = any(re.match(r"\s*Authorize\b", a) for a in attrs)
        class_apic = any("ApiController" in a for a in attrs)
        for a in attrs:
            m = re.match(r"\s*Route\s*\(\s*\"([^\"]+)\"", a)
            if m:
                class_route = m.group(1)
        for meth in repo.by_class.get(qual, []):
            verb = None
            mroute = None
            meth_auth = any(re.match(r"\s*Authorize\b", a) for a in meth.attrs)
            for a in meth.attrs:
                vm = re.match(r"\s*(?:Microsoft\.AspNetCore\.Mvc\.)?(HttpGet|HttpPost|HttpPut|HttpPatch|HttpDelete|HttpHead|HttpOptions)\b\s*(?:\(\s*\"([^\"]*)\"|\s*\()?", a)
                if vm:
                    verb = vm.group(1)[4:].upper()
                    mroute = vm.group(2)
                rm = re.match(r"\s*(?:Microsoft\.AspNetCore\.Mvc\.)?Route\s*\(\s*\"([^\"]+)\"", a)
                if rm:
                    mroute = rm.group(1)
            if not verb:
                continue
            # полный путь
            if mroute and (mroute.startswith("api/") or mroute.startswith("/")):
                path = mroute
            elif class_route:
                path = class_route.rstrip("/") + ("/" + mroute.lstrip("/") if mroute else "")
            else:
                path = mroute or ""
            path = norm_route(path)
            key = pattern_key(verb, path)
            if key in seen:
                continue
            seen.add(key)
            params = []
            for raw in meth.params:
                prm = cs_param(raw)
                if prm["kind"] == "?":
                    if prm["name"] in path and "{" in path:
                        prm["kind"] = "path"
                    elif prm["annotation"].lower().startswith("cancellationtoken"):
                        prm["kind"] = "framework-object"
                    elif prm["annotation"][:1].isupper() and prm["annotation"] not in ("Guid", "DateTime", "DateTimeOffset"):
                        prm["kind"] = "body-model"
                    else:
                        prm["kind"] = "query"
                params.append({k: prm[k] for k in ("name", "annotation", "default", "kind")})
            routes.append({
                "method": verb, "path": path, "kind": "http",
                "handler": {"qual": meth.qual, "file": meth.file, "line": meth.line},
                "params": params,
                "attrs": meth.attrs,
                "auth": class_auth or meth_auth,
                "apicontroller": class_apic,
                "note": "", "_cs": meth,
            })
    return routes, repo, validated_dtos


# ---------------------------------------------------------------------------
# Swagger-контракты (yaml) — маршруты сервисов, контроллер которых генерируется
# ---------------------------------------------------------------------------

SW_PATH_RE = re.compile(r"^(?P<indent> *)['\"]?(?P<path>/\S*?)['\"]?:\s*$")
SW_OP_RE = re.compile(r"^(?P<indent> *)(?P<method>get|post|put|patch|delete|head|options):\s*$")
SW_OPID_RE = re.compile(r"^\s+operationId:\s*['\"]?(\w+)['\"]?\s*$")
SW_PARAM_RE = re.compile(r"^\s+-?\s*name:\s*['\"]?(\w+)['\"]?\s*$")
SW_IN_RE = re.compile(r"^\s+in:\s*(\w+)\s*$")
SW_METHOD_ARG_RE = re.compile(r"^\s+type:\s*(\w+)\s*$")
OPENAPI_YAML_MIN = ("swagger:", "openapi:")


def parse_swagger_yaml(p: Path):
    lines = read(p).splitlines()
    head = "\n".join(lines[:6])
    if not any(h in head for h in OPENAPI_YAML_MIN):
        return None
    base_path = ""
    for ln in lines[:40]:
        m = re.match(r"^basePath:\s*['\"]?(\S+)['\"]?", ln)
        if m:
            base_path = m.group(1)
        m2 = re.match(r"^\s*-?\s*url:\s*['\"]?(\S+)['\"]?", ln)
        if m2 and not base_path:
            base_path = m2.group(1)
    paths = []
    i = 0
    cur_path = None
    cur_indent = 0
    while i < len(lines):
        ln = lines[i]
        mp = SW_PATH_RE.match(ln)
        if mp and len(mp.group("indent")) == 2:
            cur_path = mp.group("path")
            cur_indent = 2
            i += 1
            continue
        mo = SW_OP_RE.match(ln)
        if mo and cur_path and len(mo.group("indent")) == cur_indent + 2:
            method = mo.group("method").upper()
            opid = ""
            params = []
            j = i + 1
            op_indent = len(mo.group("indent")) + 2
            while j < len(lines):
                l2 = lines[j]
                if l2.strip() and not l2.startswith(" " * (op_indent)):
                    break
                mi = SW_OPID_RE.match(l2)
                if mi:
                    opid = mi.group(1)
                if re.match(r"^\s+parameters:\s*$", l2):
                    k = j + 1
                    pname, pin, ptype = None, "", ""
                    while k < len(lines):
                        l3 = lines[k]
                        if l3.strip() and not l3.startswith(" " * (len(l2) - len(l2.lstrip()) + 2)):
                            break
                        nm = SW_PARAM_RE.match(l3)
                        if nm:
                            if pname:
                                params.append({"name": pname, "in": pin, "type": ptype})
                            pname, pin, ptype = nm.group(1), "", ""
                        elif SW_IN_RE.match(l3):
                            pin = SW_IN_RE.match(l3).group(1)
                        elif SW_METHOD_ARG_RE.match(l3) and not ptype:
                            ptype = SW_METHOD_ARG_RE.match(l3).group(1)
                        k += 1
                    if pname:
                        params.append({"name": pname, "in": pin, "type": ptype})
                    j = k
                    continue
                j += 1
            paths.append({"method": method, "path": cur_path, "operationId": opid,
                          "params": params, "file": str(p), "line": i + 1})
            i = j
            continue
        i += 1
    return {"basePath": base_path, "ops": paths, "file": str(p)}


def swagger_routes(root: Path, repo: CsRepo, have: set[str],
                   skip_prefixes: tuple[str, ...] = ()) -> list[dict]:
    out = []
    seen = set(have)
    for p in sorted(root.rglob("*.yaml")):
        if skipped(p, root):
            continue
        if "api-client" in str(p) or "internal/adapters/driven" in str(p):
            continue  # клиентские копии контрактов
        rel_p = str(p.relative_to(root))
        if any(pref and (rel_p.startswith(pref) or f"/{pref}" in rel_p) for pref in skip_prefixes):
            continue  # спеки внутри BFF/MCP-каталогов, не сервисные контракты
        spec = parse_swagger_yaml(p)
        if not spec or not spec["ops"]:
            continue
        for op in spec["ops"]:
            full = norm_route(spec["basePath"].rstrip("/") + "/" + op["path"].lstrip("/"))
            key = pattern_key(op["method"], full)
            if key in seen or covered_by_template(op["method"], full, seen):
                continue
            seen.add(key)
            # обработчик: метод адаптера с именем operationId
            m = None
            if op["operationId"]:
                cands = [c for (cls, name), c in repo.class_methods.items()
                         if name == op["operationId"] and c.body]
                cands.sort(key=lambda c: (0 if "Driving.RestApi" in c.file else 1 if "Adapters" in c.file else 2, c.file))
                m = cands[0] if cands else None
            handler = ({"qual": m.qual, "file": m.file, "line": m.line} if m else
                       {"qual": op["operationId"] or "-", "file": str(p.relative_to(root)), "line": op["line"]})
            params = []
            for pp in op["params"]:
                kind = {"body": "body-model", "query": "query", "path": "path", "formData": "form", "header": "query"}.get(pp["in"], "query")
                params.append({"name": pp["name"], "annotation": pp["type"], "default": "", "kind": kind})
            note = "маршрут объявлен в swagger-контракте, контроллер генерируется на сборке"
            auth = None
            if m is not None:
                cdef = repo.classes.get(m.cls) or {}
                cattrs = cdef.get("attrs") or []
                if any(re.match(r"\s*Authorize\b", a) for a in cattrs):
                    auth = True
                    note += f"; реализация — override {m.cls.split('.')[-1]}.{m.qual.split('.')[-1]} (класс помечен [Authorize])"
                elif any(re.match(r"\s*AllowAnonymous\b", a) for a in cattrs):
                    auth = False
                    note += f"; реализация — override {m.cls.split('.')[-1]}.{m.qual.split('.')[-1]} ([AllowAnonymous])"
                else:
                    note += (f"; реализация — override {m.cls.split('.')[-1]}.{m.qual.split('.')[-1]} "
                             f"без [Authorize] в исходниках класса (атрибуты уровня контроллера генерируются на сборке)")
            else:
                note += "; реализация как отдельный метод в исходниках не найдена"
            out.append({"method": op["method"], "path": full, "kind": "http",
                        "handler": handler, "params": params, "attrs": [],
                        "auth": auth, "apicontroller": False, "note": note, "_cs": m})
    return out


# ---------------------------------------------------------------------------
# NestJS BFF
# ---------------------------------------------------------------------------

NEST_ROUTE_RE = re.compile(r"@(Get|Post|Put|Patch|Delete|All|Options|Head)\s*\(\s*(['\"`]?)([^)'\"`]*)\2\s*\)")


class TsRepo:
    def __init__(self, root: Path, scope: Path):
        self.root = root
        self.scope = scope
        self.classes: dict[str, dict] = {}
        self.methods: dict[str, Method] = {}
        self._load()

    def _load(self):
        for p in sorted(self.scope.rglob("*.ts")):
            if skipped(p, self.root):
                continue
            if ".spec." in p.name or ".d.ts" in p.name:
                continue
            text = read(p)
            if not re.search(r"\bclass\s+\w+", text):
                continue
            rel = str(p.relative_to(self.root))
            for cm in re.finditer(r"((?:@\w+\s*\([^)]*\)\s*|@\w+\s*)*)export\s+class\s+(\w+)([^{]*)\{", text):
                attrs = cm.group(1) or ""
                name = cm.group(2)
                open_pos = cm.end() - 1
                close = match_brace(text, open_pos)
                if close < 0:
                    continue
                body = text[open_pos:close]
                fields = {}
                # поля-члены и параметры конструктора
                for fm in re.finditer(r"(?:private|public|protected)\s+(?:readonly\s+)?(\w+)\s*:\s*([\w<>\[\]]+)", body[:4000]):
                    fields[fm.group(1)] = fm.group(2)
                ctor = re.search(r"constructor\s*\(([^)]*)\)", body)
                if ctor:
                    for pm in re.finditer(r"(?:private|public|protected)?\s*(?:readonly\s+)?(\w+)\s*:\s*([\w<>\[\]]+)", ctor.group(1)):
                        fields.setdefault(pm.group(1), pm.group(2))
                meths = []
                self.class_methods = getattr(self, "class_methods", {})
                for md in self._scan_ts_methods(text, open_pos, close):
                    src = text[md["start"]:md["end"] + 1]
                    meth = Method(qual=f"{name}.{md['name']}", cls=name, name=md["name"], file=rel,
                                  line=line_of(text, md["name_pos"]), end=line_of(text, md["end"]),
                                  body=src, lang="ts", params=[md["params"]], attrs=md["decs"],
                                  text_start=md["start"], text_end=md["end"])
                    self.methods[meth.qual] = meth
                    self.class_methods[(name, md["name"])] = meth
                    meths.append(meth)
                self.classes[name] = {"name": name, "file": rel, "line": line_of(text, cm.start(2)),
                                      "attrs": attrs, "fields": fields, "methods": meths,
                                      "body": text[open_pos:close]}

    @staticmethod
    def _scan_ts_methods(text: str, open_pos: int, close: int) -> list[dict]:
        """Разбор членов класса TS: декораторы + сигнатура + тело по балансу скобок."""
        out = []
        i, n = open_pos + 1, close
        pending = ""
        while i < n:
            while i < n and text[i] in " \t\r\n":
                i += 1
            if i >= n:
                break
            if text.startswith("//", i):
                j = text.find("\n", i)
                i = (j if j > 0 else n)
                continue
            if text.startswith("/*", i):
                j = text.find("*/", i)
                i = (j + 2) if j > 0 else n
                continue
            if text[i] == "@":
                m = re.match(r"@[\w\.]+", text[i:])
                j = i + (m.end() if m else 1)
                k = j
                while k < n and text[k] in " \t\r\n":
                    k += 1
                if k < n and text[k] == "(":
                    depth, q, p = 0, None, k
                    while p < n:
                        ch = text[p]
                        if q:
                            if ch == "\\":
                                p += 2
                                continue
                            if ch == q:
                                q = None
                        elif ch in "'\"`":
                            q = ch
                        elif ch == "(":
                            depth += 1
                        elif ch == ")":
                            depth -= 1
                            if depth == 0:
                                p += 1
                                break
                        p += 1
                    j = p
                pending += text[i:j] + "\n"
                i = j
                continue
            m = re.match(r"(?:(?:public|private|protected|static|async|abstract|override)\s+)*"
                         r"([A-Za-z_]\w*)\s*(?:<[^<>()]*>)?\s*\(", text[i:])
            if m and m.group(1) not in ("if", "for", "while", "switch", "catch", "constructor",
                                        "return", "function", "new", "typeof", "super"):
                name = m.group(1)
                name_pos = i + m.start(1)
                p, depth, q = i + m.end() - 1, 0, None
                while p < n:
                    ch = text[p]
                    if q:
                        if ch == "\\":
                            p += 2
                            continue
                        if ch == q:
                            q = None
                    elif ch in "'\"`":
                        q = ch
                    elif ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    p += 1
                params = text[i + m.end():p]
                j = p + 1
                while j < n and text[j] not in "{;":
                    j += 1
                if j < n and text[j] == "{":
                    cl = match_brace(text, j)
                    if cl < 0:
                        break
                    out.append({"name": name, "decs": pending, "params": params, "start": i,
                                "end": cl, "name_pos": name_pos})
                    i = cl + 1
                else:
                    i = j + 1
                pending = ""
                continue
            # поле/свойство: пропустить до ';' либо до следующей фигурной скобки (объект)
            j = text.find(";", i, n)
            nb = text.find("{", i, n)
            if j < 0 and nb < 0:
                break
            if nb >= 0 and (j < 0 or nb < j):
                cl = match_brace(text, nb)
                i = (cl + 1) if cl > 0 else n
            else:
                i = j + 1
            pending = ""
        return out

    def find(self, cls_hint: str | None, name: str) -> Method | None:
        if cls_hint and (cls_hint, name) in self.class_methods:
            return self.class_methods[(cls_hint, name)]
        return None

    def resolve_calls(self, m: Method) -> tuple[list[Method], int]:
        cls = self.classes.get(m.cls, {})
        fields = cls.get("fields", {})
        out, seen, unresolved = [], set(), 0
        for cm in re.finditer(r"\bthis\.(\w+)\.(\w+)\s*\(", m.body or ""):
            fname, meth = cm.group(1), cm.group(2)
            typ = fields.get(fname)
            if not typ:
                continue
            tgt = self.find(typ.split("<")[0], meth)
            if tgt and tgt.qual != m.qual and tgt.qual not in seen:
                seen.add(tgt.qual)
                out.append(tgt)
            elif not tgt:
                unresolved += 1
        for cm in re.finditer(r"\bthis\.(\w+)\s*\(", m.body or ""):
            tgt = self.find(m.cls, cm.group(1))
            if tgt and tgt.qual != m.qual and tgt.qual not in seen:
                seen.add(tgt.qual)
                out.append(tgt)
        return out, unresolved


NET_DECORATORS_RE = re.compile(r"@(Get|Post|Put|Patch|Delete|All|Options|Head)\s*\(([^)]*)\)")
TS_VALIDATION = [
    ("class-validator", 2, r"@(Is\w+|Matches|ValidateNested|ValidateIf|ArrayMaxSize|ArrayMinSize|MaxLength|MinLength|Length)\s*\("),
    ("class-validator", 2, r"class-validator"),
    ("parse-pipe", 1, r"Parse(?:Int|Bool|Float|Enum|UUID|Array)Pipe"),
    ("validation-pipe", 2, r"ValidationPipe"),
    ("manual-check", 1, r"throw new \w*(?:BadRequest|Unprocessable|NotFound|Forbidden|Unauthorized|Conflict)Exception\b"),
    ("regex-check", 1, r"\.test\(\s*(?:\w+|['\"`/])"),
    ("explicit-check", 1, r"if\s*\(\s*!?\s*(?:req|body|params|query|dto|input)\b[^)]*\)"),
    ("array-guard", 1, r"Array\.isArray\("),
]
TS_SINKS = [
    ("eval", r"\beval\(|new Function\("),
    ("child-process", r"child_process|execSync|spawnSync|\.exec\("),
    ("file-write", r"fs\.(?:writeFile|appendFile|unlink|rmSync|rmdir)\w*|createWriteStream"),
    ("file-read", r"fs\.(?:readFile|createReadStream)\w*"),
    ("outgoing-http", r"\baxios\.|fetch\(|http\.request|https\.request"),
    ("dynamic-require", r"\brequire\(\s*(?:req|body|query)"),
    ("proxy-passthrough", r"proxy\.web\(|proxyMiddleware"),
]


def nest_routes(root: Path, bff_dir: Path) -> tuple[list[dict], TsRepo, list[dict]]:
    repo = TsRepo(root, bff_dir)
    routes = []
    ws_routes = []
    for name, c in repo.classes.items():
        attrs = c["attrs"]
        cm = re.search(r"@Controller\s*\(\s*(?:['\"`]([^'\"`]*)['\"`]|\{[^}]*path\s*:\s*['\"`]([^'\"`]*)['\"`])", attrs)
        if not cm:
            continue
        prefix = (cm.group(1) or cm.group(2) or "").strip("/")
        class_guard = bool(re.search(r"@UseGuards\s*\(", attrs))
        body = c["body"]
        ctor = re.search(r"constructor\s*\(([^)]*)\)", body)
        fields = c["fields"]
        for meth in c["methods"]:
            dblock = meth.attrs or ""
            dm = NET_DECORATORS_RE.search(dblock)
            if not dm:
                continue
            verb = dm.group(1).upper()
            arg = dm.group(2)
            sub = ""
            qm = re.search(r"['\"`]([^'\"`]*)['\"`]", arg)
            if qm:
                sub = qm.group(1).strip("/")
            path = norm_route(f"api/{prefix}/{sub}" if sub else f"api/{prefix}")
            path = re.sub(r":(\w+)", r"{\1}", path)
            params = []
            raw = (meth.params or [""])[0]
            for pm in re.finditer(r"@(Body|Param|Query|Headers?|UploadedFile|UploadedFiles|Req|Res|Session|Ip)\s*(?:\([^)]*\))?\s*(\w+)?\s*(?::\s*([^,)]+))?", raw):
                kind = {"Body": "body-model", "Param": "path", "Query": "query", "Header": "query",
                        "Headers": "query", "UploadedFile": "file-upload", "UploadedFiles": "file-upload",
                        "Req": "framework-object", "Res": "framework-object", "Session": "framework-object",
                        "Ip": "framework-object"}.get(pm.group(1), "framework-object")
                pname = pm.group(2) or pm.group(1).lower()
                typ = (pm.group(3) or "").strip()
                if pm.group(1) == "Param" and not typ:
                    # @Param() params: { id: string }
                    brace = raw.find("{", pm.end())
                    if brace > 0:
                        seg = raw[brace:raw.find("}", brace) + 1]
                        for f in re.finditer(r"(\w+)\s*:\s*(\w+)", seg):
                            params.append({"name": f.group(1), "annotation": f.group(2), "default": "", "kind": "path"})
                        continue
                params.append({"name": pname, "annotation": typ, "default": "", "kind": kind})
            # path-параметры из шаблона
            for tm in re.finditer(r":(\w+)", sub or ""):
                if not any(p["name"] == tm.group(1) for p in params):
                    params.append({"name": tm.group(1), "annotation": "", "default": "", "kind": "path"})
            guard = class_guard or bool(re.search(r"@UseGuards\s*\(", dblock))
            routes.append({
                "method": verb, "path": path, "kind": "http",
                "handler": {"qual": f"{name}.{meth.name}", "file": meth.file, "line": meth.line},
                "params": params, "attrs": [dblock], "auth": guard, "apicontroller": False,
                "note": f"NestJS BFF, {name}", "_cs": meth,
            })
    # websocket-шлюз
    for p in sorted(bff_dir.rglob("*.gateway.ts")):
        text = read(p)
        rel = str(p.relative_to(root))
        ns = re.search(r"@WebSocketGateway\s*\(\s*\{[^}]*namespace\s*:\s*['\"`]([^'\"`]*)", text)
        namespace = ns.group(1) if ns else "/"
        for sm in re.finditer(r"@SubscribeMessage\s*\(\s*['\"`]([^'\"`]+)['\"`]\s*\)\s*(?:async\s+)?(\w+)\s*\(", text):
            ws_routes.append({
                "method": "WS", "path": norm_route(f"socket.io{namespace}".rstrip("/") + f"#{sm.group(1)}"),
                "kind": "websocket",
                "handler": {"qual": f"WebSocketGateway.{sm.group(2)}", "file": rel, "line": line_of(text, sm.start(2))},
                "params": [{"name": "payload", "annotation": "", "default": "", "kind": "body"}],
                "attrs": [], "auth": bool(re.search(r"@UseGuards\s*\(|extractToken|session", text)),
                "apicontroller": False, "note": f"Socket.IO gateway, namespace {namespace}, событие {sm.group(1)}",
                "_cs": None, "_file": rel, "_line": line_of(text, sm.start()),
            })
    return routes, repo, ws_routes


# ---------------------------------------------------------------------------
# Go (MCP-сервер)
# ---------------------------------------------------------------------------

GO_FUNC_RE = re.compile(r"^func\s+(?:\((\w+)\s+\*?(\w+)\)\s+)?(\w+)\s*\(", re.M)
GO_ADD_TOOL_RE = re.compile(r"sdk\.AddTool\(\s*server\s*,\s*&sdk\.Tool\s*\{[^}]*?Name:\s*(\w+|\"[^\"]+\")", re.S)


class GoRepo:
    def __init__(self, root: Path, scope: Path):
        self.root = root
        self.scope = scope
        self.funcs: dict[str, list[Method]] = defaultdict(list)
        self.consts: dict[str, str] = {}
        self._load()

    def _load(self):
        files = [p for p in sorted(self.scope.rglob("*.go")) if not p.name.endswith("_test.go")]
        for p in files:
            text = read(p)
            rel = str(p.relative_to(self.root))
            for cm in re.finditer(r'^\s*(?:const\s+)?(\w+)\s*=\s*"([^"]+)"', text, re.M):
                self.consts[cm.group(1)] = cm.group(2)
            lines = text.splitlines()
            for fm in GO_FUNC_RE.finditer(text):
                recv, rtype, name = fm.group(1), fm.group(2), fm.group(3)
                start_line = line_of(text, fm.start())
                # тело функции по скобкам
                op = text.find("{", fm.end())
                if op < 0:
                    continue
                cl = match_brace(text, op)
                body = text[op:cl + 1] if cl > 0 else ""
                qual = f"{rtype}.{name}" if rtype else name
                m = Method(qual=qual, cls=rtype or "", name=name, file=rel, line=start_line,
                           end=line_of(text, cl) if cl > 0 else start_line, body=body,
                           lang="go", params=[], attrs=[], text_start=fm.start(), text_end=cl if cl > 0 else fm.end())
                self.funcs[name].append(m)

    def resolve_calls(self, m: Method) -> tuple[list[Method], int]:
        out, seen, unresolved = [], set(), 0
        for cm in re.finditer(r"\b(\w+)\.(\w+)\s*\(", m.body or ""):
            name = cm.group(2)
            cands = self.funcs.get(name) or []
            if len(cands) == 1:
                t = cands[0]
                if t.qual != m.qual and t.qual not in seen:
                    seen.add(t.qual)
                    out.append(t)
            elif len(cands) > 1:
                unresolved += 1
        return out, unresolved


def go_routes(root: Path, mcp_dir: Path) -> tuple[list[dict], GoRepo]:
    repo = GoRepo(root, mcp_dir)
    routes = []
    texts = {}
    for p in mcp_dir.rglob("*.go"):
        if p.name.endswith("_test.go"):
            continue
        texts[p] = read(p)
    go_code = re.sub(r"//[^\n]*|/\*.*?\*/", "", "\n".join(texts.values()), flags=re.S)
    has_auth = bool(re.search(r"\bauthenticate\s*\(|\bBearer\b", go_code))
    # HTTP-маршруты из HandleFunc с конкатенацией констант пути
    def _expr(expr: str) -> str:
        out = ""
        for lit, ident in re.findall(r'"([^"]*)"|(\w+)', expr):
            if lit:
                out += lit
            elif ident:
                out += repo.consts.get(ident, "{" + ident + "}")
        return out

    for p, text in texts.items():
        rel = str(p.relative_to(root))
        for hm in re.finditer(r"HandleFunc\(\s*", text):
            i, q = hm.end(), None
            while i < len(text):
                ch = text[i]
                if q:
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == q:
                        q = None
                elif ch in "\"'`":
                    q = ch
                elif ch == ",":
                    break
                i += 1
            expr = text[hm.end():i]
            m2 = re.match(r'\s*"(GET|POST|PUT|DELETE|PATCH)\s+"(.*)$', expr, re.S)
            if m2:
                verb, path_expr = m2.group(1), m2.group(2).strip()
            else:
                verb, path_expr = "GET", expr
            path_res = _expr(path_expr) or "/"
            tail = text[i + 1:i + 1 + 500]
            fm = re.match(r"\s*(\w+)", tail)
            handler_name = fm.group(1) if fm and fm.group(1) != "func" else "closure@" + str(line_of(text, hm.start()))
            protected = has_auth and "HealthPath" not in expr
            routes.append({
                "method": verb, "path": norm_route(path_res), "kind": "http",
                "handler": {"qual": handler_name, "file": rel, "line": line_of(text, hm.start())},
                "params": [], "attrs": [], "auth": protected, "apicontroller": False,
                "note": f"MCP-сервис (Go), маршрут зарегистрирован в {Path(rel).name}"
                        + (" (защищённый mux: authenticate — bearer-токен)" if protected else ""),
                "_cs": None,
            })
    # /api/mcp/v1 — основной MCP-эндпоинт (константа MCPPath)
    mcp_path = None
    for p, text in texts.items():
        m = re.search(r'MCPPath\s*=\s*"([^"]+)"', text)
        if m:
            mcp_path = m.group(1)
            routes.append({
                "method": "POST", "path": norm_route(mcp_path), "kind": "http",
                "handler": {"qual": "http.NewRouter", "file": str(p.relative_to(root)),
                            "line": line_of(text, m.start())},
                "params": [{"name": "jsonrpc", "annotation": "MCP JSON-RPC над Streamable HTTP", "default": "", "kind": "body"}],
                "attrs": [], "auth": has_auth, "apicontroller": False,
                "note": "MCP-сервис (Go): MCP Streamable HTTP"
                        + (", bearer-токен (проверяется authenticate)" if has_auth
                           else ", проверка доступа в коде не найдена"), "_cs": None,
            })
        m2 = re.search(r'HealthPath\s*=\s*"([^"]+)"', text)
        if m2:
            routes.append({
                "method": "GET", "path": norm_route(m2.group(1)), "kind": "http",
                "handler": {"qual": "newHealthMux", "file": str(p.relative_to(root)),
                            "line": line_of(text, m2.start())},
                "params": [], "attrs": [], "auth": False, "apicontroller": False,
                "note": "MCP-сервис (Go): проверка живости сервиса без аутентификации", "_cs": None,
            })
    # MCP tools
    seen_tools: set[str] = set()
    # инструменты, регистрируемые через функцию-конструктор: sdk.AddTool(server, diagnosticsTool(), ...)
    ctor_tools: dict[str, str] = {}
    for p, text in texts.items():
        for fm in re.finditer(r"func\s+(\w+)\s*\([^)]*\)\s*\*sdk\.Tool\s*\{", text):
            op = text.find("{", fm.end() - 1)
            cl = match_brace(text, op) if op > 0 else -1
            if cl < 0:
                continue
            nm = re.search(r"Name:\s*(\w+|\"[^\"]+\")", text[op:cl])
            if nm:
                v = nm.group(1)
                ctor_tools[fm.group(1)] = v.strip('"') if v.startswith('"') else repo.consts.get(v, v)
    for p, text in texts.items():
        rel = str(p.relative_to(root))
        for cm in re.finditer(r"sdk\.AddTool\(\s*server\s*,\s*(\w+)\(\)", text):
            tn = ctor_tools.get(cm.group(1))
            if tn and tn not in seen_tools:
                seen_tools.add(tn)
                routes.append({
                    "method": "MCP", "path": norm_route(f"mcp/v1/tool/{tn}"), "kind": "mcp",
                    "handler": {"qual": f"mcp.register.{tn}", "file": rel, "line": line_of(text, cm.start())},
                    "params": [{"name": "arguments", "annotation": "typed input struct (JSON Schema)", "default": "", "kind": "body"}],
                    "attrs": [], "auth": has_auth, "apicontroller": False,
                    "note": f"инструмент MCP (JSON-RPC tools/call), описан функцией {cm.group(1)}", "_cs": None,
                })
        for tm in GO_ADD_TOOL_RE.finditer(text):
            name_expr = tm.group(1)
            line = line_of(text, tm.start())
            # объемлющая функция
            enclosing = None
            for cands in repo.funcs.values():
                for f in cands:
                    if f.file == rel and f.line <= line <= (f.end or f.line):
                        enclosing = f
            if name_expr.startswith('"'):
                names = [name_expr.strip('"')]
            elif re.fullmatch(r"\w+", name_expr) and name_expr in repo.consts:
                names = [repo.consts[name_expr]]
            else:
                # инструменты регистрируются в цикле по таблице констант (*ToolName)
                names = []
                fbody = enclosing.body if enclosing else text
                for im in re.finditer(r"\b(\w+ToolName)\b", fbody):
                    cv = repo.consts.get(im.group(1))
                    if cv and cv not in names:
                        names.append(cv)
            for tname in names:
                if tname in seen_tools:
                    continue
                seen_tools.add(tname)
                routes.append({
                    "method": "MCP", "path": norm_route(f"mcp/v1/tool/{tname}"), "kind": "mcp",
                    "handler": {"qual": f"mcp.register.{tname}", "file": rel, "line": line},
                    "params": [{"name": "arguments", "annotation": "typed input struct (JSON Schema)", "default": "", "kind": "body"}],
                    "attrs": [], "auth": has_auth, "apicontroller": False,
                    "note": f"инструмент MCP (JSON-RPC tools/call), регистрация в {enclosing.name if enclosing else Path(rel).name}",
                    "_cs": enclosing,
                })

    return routes, repo


# ---------------------------------------------------------------------------
# Классификация валидации, стоков, аутентификации
# ---------------------------------------------------------------------------

def scan_patterns(text: str, pats, file: str, line: int, where: str) -> list[dict]:
    out = []
    for kind, weight, rx in pats:
        if re.search(rx, text):
            out.append({"kind": kind, "weight": weight, "file": file, "line": line,
                        "text": rx[:120], "where": where})
    return out


def line_level(evidence_for_func: list[dict]) -> str:
    if any(e["weight"] == 2 for e in evidence_for_func):
        return "2"
    if any(e["weight"] == 1 for e in evidence_for_func):
        return "1"
    if evidence_for_func:
        return "0"
    return ""


def classify(handler_ev: list[dict], path_ev: list[dict]) -> str:
    if any(e["weight"] == 2 for e in handler_ev):
        return "validated-boundary"
    if any(e["weight"] == 2 for e in path_ev):
        return "validated-in-depth"
    if any(e["weight"] in (1, 2) for e in path_ev + handler_ev):
        return "partial"
    if handler_ev or path_ev:
        return "parse-only"
    return "unvalidated"


def evidence_at(m: Method, pats) -> list[dict]:
    """Признаки в теле функции с реальными номерами строк."""
    out = []
    if not m or not m.body:
        return out
    start_line = m.line
    for i, ln in enumerate(m.body.splitlines()):
        for pat in pats:
            if len(pat) == 3:
                kind, weight, rx = pat
            else:
                kind, rx = pat
                weight = 0
            if re.search(rx, ln):
                out.append({"kind": kind, "weight": weight, "file": m.file,
                            "line": start_line + i, "text": ln.strip()[:160], "where": m.qual})
    return out


# ---------------------------------------------------------------------------
# Сборка отчёта
# ---------------------------------------------------------------------------

def build_cs_evidence(m: Method, routes_meta: dict, dto_sig: dict[str, list[tuple[str, str]]],
                      repo: CsRepo) -> list[dict]:
    ev = []
    if not m or not m.body:
        return ev
    # DTO в параметрах: атрибуты валидации на классе модели
    for p in m.params:
        prm = cs_param(p)
        typ = prm["annotation"].split("<")[0].strip().rstrip("?")
        if typ in dto_sig:
            for kind, what in dto_sig[typ]:
                ev.append({"kind": kind, "weight": 2, "file": m.file, "line": m.line,
                           "text": f"модель {typ}: {what}", "where": m.qual})
    ev += evidence_at(m, CS_VALIDATION)
    if routes_meta.get("apicontroller"):
        ev.append({"kind": "apicontroller", "weight": 0, "file": m.file, "line": m.line,
                   "text": "[ApiController] — автоматическая проверка ModelState на модели", "where": m.qual})
    return ev


def build(root: Path, name: str, outdir: Path, max_depth: int, commit: str = "",
          bff_rel: str = "", mcp_rel: str = "") -> dict:
    routes: list[dict] = []
    prefixes = tuple(x.rstrip("/") + "/" for x in (bff_rel, mcp_rel) if x)
    bff_pref = (bff_rel.rstrip("/") + "/") if bff_rel else ""
    mcp_pref = (mcp_rel.rstrip("/") + "/") if mcp_rel else ""

    # 1. C# контроллеры
    cs_routes, cs_repo, dto_sig = cs_collect(root)
    have = {pattern_key(r["method"], r["path"]) for r in cs_routes}
    # 2. swagger-контракты для сервисов без сгенерированного контроллера
    cs_routes += swagger_routes(root, cs_repo, have, prefixes)
    # 3. health-check'и сервисов
    health = []
    for p in sorted(root.rglob("*.cs")):
        if skipped(p, root):
            continue
        text = read(p)
        for hm in re.finditer(r"UseHealthChecks\(\s*\"([^\"]+)\"", text):
            health.append((norm_route(hm.group(1)), str(p.relative_to(root)), line_of(text, hm.start())))
    if health:
        by_path: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for hpath, rel, line in health:
            by_path[hpath].append((rel, line))
        for hpath, locs in by_path.items():
            services = sorted({Path(r).resolve().parts[-1] for r, _ in locs})
            serv_dirs = sorted({r.split("/")[0] for r, _ in locs})
            rel0, line0 = locs[0]
            cs_routes.append({"method": "GET", "path": hpath, "kind": "http",
                              "handler": {"qual": "healthcheck.UseHealthChecks", "file": rel0, "line": line0},
                              "params": [], "attrs": [], "auth": False, "apicontroller": False,
                              "note": f"health-check ASP.NET-сервисов: {', '.join(serv_dirs)} (точек {len(locs)})", "_cs": None})
    routes += cs_routes

    # 4. BFF NestJS
    bff_dir = (root / bff_rel) if bff_rel else None
    nest, ts_repo, ws_routes = nest_routes(root, bff_dir) if bff_dir and bff_dir.is_dir() else ([], None, [])
    for r in nest:
        r["_ts"] = r.get("_cs")
    routes += nest
    # 5. Websocket/Socket.IO
    routes += ws_routes
    # 6. Go MCP
    mcp_dir = (root / mcp_rel) if mcp_rel else None
    if mcp_dir and mcp_dir.is_dir():
        gor, go_repo = go_routes(root, mcp_dir)
        routes += gor
    else:
        gor, go_repo = [], None

    # --- Аутентификация проекта -------------------------------------------------
    auth_hits = []
    for rel_dir in [x for x in (bff_rel, mcp_rel) if x]:
        d = root / rel_dir
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if p.suffix not in (".ts", ".go", ".cs"):
                continue
            if skipped(p, root):
                continue
            text = read(p)
            for kind, rx in AUTH_PATTERNS:
                if re.search(rx, text):
                    auth_hits.append({"kind": kind, "file": str(p.relative_to(root)), "line": 1,
                                      "text": rx})

    # --- Интерфейсы ------------------------------------------------------------
    interfaces = []
    stats_reach = []
    for r in routes:
        kind = r["kind"]
        lang = "cs" if r.get("_cs") is not None and not r.get("_ts") and r.get("handler", {}).get("file", "").endswith(".cs") else (
            "ts" if str(r.get("handler", {}).get("file", "")).endswith(".ts") else
            ("go" if str(r.get("handler", {}).get("file", "")).endswith(".go") else None))

        handler_m = None
        if r["method"] == "MCP":
            handler_m = r.get("_cs")
        elif r.get("_cs") is not None:
            handler_m = r["_cs"]

        # достижимость
        chain, unresolved = [], 0
        if handler_m is not None and lang in ("cs", "ts", "go"):
            repo_obj = cs_repo if lang == "cs" else (ts_repo if lang == "ts" else go_repo)
            if repo_obj is not None:
                queue = [(handler_m, 0)]
                seen = {handler_m.qual}
                chain.append({"qual": handler_m.qual, "file": handler_m.file,
                              "line": handler_m.line, "depth": 0})
                while queue:
                    cur, depth = queue.pop(0)
                    if depth >= max_depth or len(chain) > 400:
                        continue
                    nxt, unres = repo_obj.resolve_calls(cur)
                    unresolved += unres
                    for n in nxt:
                        if n.qual not in seen and len(chain) < 400:
                            seen.add(n.qual)
                            chain.append({"qual": n.qual, "file": n.file, "line": n.line, "depth": depth + 1})
                            queue.append((n, depth + 1))
        if not chain and r.get("handler"):
            h = r["handler"]
            chain = [{"qual": h["qual"], "file": h["file"], "line": h["line"], "depth": 0}]

        # признаки валидации
        paths_ev: list[dict] = []
        handler_ev: list[dict] = []
        pats = CS_VALIDATION if lang == "cs" else (TS_VALIDATION if lang == "ts" else GO_VALIDATION)
        if handler_m is not None:
            handler_ev = evidence_at(handler_m, pats)
            if lang == "cs":
                handler_ev += build_cs_evidence(handler_m, r, dto_sig, cs_repo)
            if lang == "ts":
                # DTO в параметрах: ищем класс и его декораторы class-validator
                raw_params = (handler_m.params or [""])[0]
                for tm in re.finditer(r":\s*([A-Z]\w+)", raw_params):
                    handler_ev += ts_dto_evidence(root, tm.group(1), handler_m, bff_rel)
                if "@Body()" in raw_params and "any" in raw_params:
                    handler_ev.append({"kind": "any-body", "weight": 0, "file": handler_m.file,
                                       "line": handler_m.line, "text": "@Body() без типизированной модели", "where": handler_m.qual})
        for node in chain[1:]:
            fn = None
            if lang == "cs":
                fn = cs_repo.methods.get(node["qual"])
            elif lang == "ts":
                fn = ts_repo.methods.get(node["qual"]) if ts_repo else None
            elif lang == "go":
                fn = next((f for f in go_repo.funcs.get(node["qual"].split(".")[-1], []) if f.file == node["file"]), None)
            if fn is not None:
                paths_ev += evidence_at(fn, pats)
        status = classify(handler_ev, paths_ev)

        # стоки
        sinks = []
        sink_pats = CS_SINKS if lang == "cs" else (TS_SINKS if lang == "ts" else GO_SINKS)
        if handler_m is not None:
            sinks += evidence_at(handler_m, sink_pats)
        for node in chain[1:]:
            fn = None
            if lang == "cs":
                fn = cs_repo.methods.get(node["qual"])
            elif lang == "ts":
                fn = ts_repo.methods.get(node["qual"]) if ts_repo else None
            if fn is not None:
                sinks += evidence_at(fn, sink_pats)

        all_ev = handler_ev + paths_ev
        # дедупликация
        seen_ev, ded = set(), []
        for e in all_ev:
            k = (e["file"], e["line"], e["kind"], e.get("text", "")[:60])
            if k in seen_ev:
                continue
            seen_ev.add(k)
            ded.append(e)
        if status == "unvalidated":
            ded.append({"kind": "none", "weight": 0, "file": r["handler"]["file"], "line": r["handler"]["line"],
                        "text": "признаков валидации в обработчике и достижимом коде не найдено",
                        "where": r["handler"]["qual"]})

        auth_required = r.get("auth")
        if auth_required is True:
            auth = {"class": "authenticated", "label": "требует аутентификации",
                    "reason": "в коде есть проверка доступа (guard/атрибут [Authorize]/bearer-токен), права не детализированы"}
        elif auth_required is False:
            auth = {"class": "unauthenticated", "label": "внешний, без аутентификации",
                    "reason": "проверок доступа на маршруте не найдено"}
        else:  # None — не определено для контрактного маршрута
            auth = {"class": "unknown", "label": "требует уточнения",
                    "reason": "маршрут из контракта без явного признака авторизации в исходниках"}

        handler_source = ""
        if handler_m is not None and handler_m.body:
            src_start = handler_m.line
            handler_source = "\n".join(handler_m.body.splitlines()[:40])

        itf = {
            "id": f"{r['method']} {r['path']}",
            "method": r["method"],
            "path": r["path"],
            "kind": kind,
            "note": r.get("note", ""),
            "handler": r["handler"],
            "params": r["params"],
            "auth": auth,
            "validation": {"status": status, "label": base.VALIDATION_LABELS[status],
                           "evidence": ded[:40]},
            "reachable": {"functions": chain, "unresolved": unresolved},
            "handler_source": handler_source,
            "admin_like": bool(re.search(r"/(db|settings|admin|config)(/|$)", r["path"])),
            "sinks": sinks[:40],
        }
        interfaces.append(itf)

    # дедупликация по (method, path): при повторе оставляем карточку с достижимым кодом большей длины
    dedup: dict[tuple[str, str], dict] = {}
    for it in interfaces:
        k = (it["method"], it["path"])
        old = dedup.get(k)
        if old is None:
            dedup[k] = it
            continue
        notes = [n for n in (old.get("note", ""), it.get("note", "")) if n]
        merged_note = "; ".join(dict.fromkeys(notes))
        def _rank(c: dict) -> tuple:
            return (c["auth"]["class"] != "unknown", len(c["reachable"]["functions"]))
        if _rank(it) > _rank(old):
            it["note"] = merged_note
            dedup[k] = it
        else:
            old["note"] = merged_note
    interfaces = list(dedup.values())
    interfaces.sort(key=lambda x: (x["path"], x["method"]))

    http = [i for i in interfaces if i["kind"] == "http"]
    mcp = [i for i in interfaces if i["kind"] == "mcp"]
    unauth = [i for i in interfaces if i["auth"]["class"] == "unauthenticated"]
    uploads = [i for i in interfaces if any(p["kind"] == "file-upload" for p in i["params"])]
    unvalidated = [i for i in interfaces if i["validation"]["status"] == "unvalidated"]
    admin_like = [i for i in interfaces if i.get("admin_like")]
    sink_kinds = Counter(s["kind"] for i in interfaces for s in i["sinks"])

    by_comp = Counter()
    for i in interfaces:
        f = i["handler"]["file"]
        if bff_pref and f.startswith(bff_pref):
            by_comp["BFF (NestJS)"] += 1
        elif mcp_pref and f.startswith(mcp_pref.rstrip("/")):
            by_comp["MCP (Go)"] += 1
        elif f.endswith(".yaml"):
            by_comp["контракты без контроллера в коде"] += 1
        else:
            by_comp["C# микросервисы (ASP.NET)"] += 1
    comp_line = ", ".join(f"{k} — {v}" for k, v in by_comp.most_common())

    bff_unauth = [i for i in http if i["auth"]["class"] == "unauthenticated" and bff_pref and i["handler"]["file"].startswith(bff_pref)]
    cs_micro = [i for i in http if not (bff_pref and i["handler"]["file"].startswith(bff_pref)) and not (mcp_pref and i["handler"]["file"].startswith(mcp_pref.rstrip("/")))]

    conclusions = []
    conclusions.append(
        f"Итого интерфейсов в отчёте: {len(interfaces)} ({comp_line})."
    )
    bff_routes = [i for i in http if bff_pref and i["handler"]["file"].startswith(bff_pref)]
    if bff_routes:
        conclusions.append(
            f"BFF (NestJS): {len(bff_routes)} HTTP-маршрутов; из них без проверки доступа ({len(bff_unauth)}) — "
            + ", ".join(sorted({i['method'] + ' ' + i['path'] for i in bff_unauth}))[:1500] + "."
        )
    if cs_micro:
        conclusions.append(
            f"C# / ASP.NET Core: {len(cs_micro)} маршрутов в {len({i['handler']['file'] for i in cs_micro})} файлах; "
            f"без аутентификации — {len([i for i in cs_micro if i['auth']['class'] == 'unauthenticated'])}."
        )
    if mcp:
        conclusions.append(
            f"MCP (Go): {len(mcp)} инструментов (JSON-RPC tools/call)."
        )
    mcp_http = [i for i in http if mcp_pref and i["handler"]["file"].startswith(mcp_pref.rstrip("/"))]
    if mcp_http:
        conclusions.append(
            f"MCP-сервис (Go): {len(mcp_http)} HTTP-маршрутов, без аутентификации — "
            f"{len([i for i in mcp_http if i['auth']['class'] == 'unauthenticated'])}."
        )
    if uploads:
        conclusions.append(
            f"Принимают файлы: {len(uploads)} интерфейсов — " + ", ".join(f"{i['method']} {i['path']}" for i in uploads[:10]) + "."
        )
    if unvalidated:
        conclusions.append(
            f"Признаков валидации не найдено на {len(unvalidated)} интерфейсах из {len(interfaces)}, в том числе: "
            + ", ".join(f"{i['method']} {i['path']}" for i in unvalidated[:10])
            + ("…" if len(unvalidated) > 10 else "") + "."
        )
    schema_boundary = [i for i in interfaces if i["validation"]["status"] == "validated-boundary"]
    if schema_boundary:
        conclusions.append(
            f"Схемная валидация на границе (DTO с DataAnnotations / class-validator / ModelState) подтверждается на "
            f"{len(schema_boundary)} интерфейсах; остальные опираются на частичные проверки или разбор."
        )
    if admin_like:
        conclusions.append(
            f"Административные по названию пути ({len(admin_like)}): " + ", ".join(f"{i['method']} {i['path']}" for i in admin_like[:10]) + "."
        )
    if sink_kinds:
        conclusions.append(
            "Потенциально опасные операции на достижимых путях: "
            + ", ".join(f"{k} ({v})" for k, v in sink_kinds.most_common())
            + ". Их привязка к внешним данным требует отдельной проверки (taint не выполняется)."
        )

    stats = {
        "routes": len(interfaces),
        "api_routes": sum(1 for i in interfaces if i["kind"] in ("http", "websocket")),
        "no_auth": sum(1 for i in interfaces if i["auth"]["class"] == "unauthenticated"),
        "uploads": len(uploads),
        "by_status": dict(Counter(i["validation"]["status"] for i in interfaces)),
        "by_method": dict(Counter(i["method"] for i in interfaces)),
        "reachable_funcs": sum(len(i["reachable"]["functions"]) for i in interfaces),
        "reachable_unique": len({f["qual"] for i in interfaces for f in i["reachable"]["functions"]}),
        "sinks": sum(len(i["sinks"]) for i in interfaces),
        **base.repo_stats(root),
    }

    limitations = [
        "Анализ статический, по исходникам, без сборки и запуска: код C# разбирается регулярными выражениями "
        "по объявлениям классов, методов и атрибутов, а не компилятором.",
        "Taint-анализ (источник → сток с учётом санитайзеров) не проводится; статус валидации — эвристика по "
        "признакам (ModelState/DataAnnotations/class-validator/ручные проверки).",
        "Граф вызовов эвристический: для C# — по типу полей/локальных переменных и единственной реализации "
        "интерфейса; для NestJS — по типам полей контроллера; для Go — по совпадению имени функции. "
        "Динамическая диспетчеризация, DI-фабрики, middleware-цепочки и вызовы через внешние библиотеки не трассируются; "
        "счётчик неразрешённых вызовов приведён в карточках.",
        "Контроллеры ASP.NET Core, сгенерированные из swagger-контрактов (T4/NSwag), содержат типовой код; "
        "фактические проверки прав вне контроллеров (в BFF, отдельных сервисах) с ролями в отчёте не связываются.",
        "Маршруты, объявленные только в swagger-контрактах, разобраны по контракту: контроллеры этих сервисов "
        "генерируются на сборке и в исходниках отсутствуют.",
        "Клиентская часть (SPA) в поверхность атаки как источник обработки внешних данных не включалась; "
        "разобрана только серверная часть (BFF, C#, Go).",
        "Фоновые потребители сообщений (RabbitMQ, Kafka), планировщики и gRPC-вызовы между сервисами в отчёт не "
        "включены: это отдельные интерфейсы, не HTTP-поверхность.",
        "Мок-серверы (`*.Mock/Generated/*.cs`, T4-генерация) и тестовые проекты из поверхности исключены: "
        "они не входят в поставку продукта.",
        "Рантайм-проверка (слушающие порты, фактическая доступность маршрутов, аутентификация на стенде) не выполнялась.",
    ]

    cmd = f"python3 surface_scan_multilang.py --root {root} --name \"{name}\" --out {outdir} --max-depth {max_depth}"
    if bff_rel:
        cmd += f" --bff-dir {bff_rel}"
    if mcp_rel:
        cmd += f" --mcp-dir {mcp_rel}"

    ctx = {
        "schema": "attack-surface/1",
        "tool_version": TOOL_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "product": {"name": name, "root": str(root), "commit": commit or base.git_commit(root)},
        "scope": {"languages": ["C#", "TypeScript", "Go"], "framework": "ASP.NET Core (generated web api), NestJS (BFF), MCP (Go)",
                  "build": "not used"},
        "stats": stats,
        "interfaces": interfaces,
        "auth_signals": auth_hits[:20],
        "parse_errors": [],
        "limitations": limitations,
        "conclusions": conclusions,
        "command": cmd,
    }
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "surface.json").write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "attack-surface.html").write_text(base.render_html(ctx), encoding="utf-8")
    return ctx


GO_VALIDATION = [
    ("typed-input", 0, r"json:\""),
    ("err-check", 0, r"err\s*!=\s*nil"),
    ("explicit-check", 1, r"if\s+[^;\n]*(?:==\s*\"\"|len\(|==\s*nil)"),
    ("parse", 1, r"\b(?:time\.Parse|url\.Parse|strconv\.Atoi|hex\.DecodeString|uuid\.Parse)\b"),
    ("allowlist", 1, r"(?:switch\s+\w+\s*\{|valid\w*\[)"),
]
GO_SINKS = [
    ("exec", r"exec\.Command"),
    ("template-html", r"template\.HTML\("),
    ("file-write", r"os\.(?:WriteFile|Remove|RemoveAll|Create)\("),
    ("outgoing-http", r"http\.(?:Get|Post|NewRequest)\("),
]


def ts_dto_evidence(root: Path, dto: str, handler_m: Method, bff_rel: str = "") -> list[dict]:
    out = []
    base_dir = (root / bff_rel) if bff_rel else root
    for p in base_dir.rglob("*.ts"):
        text = read(p)
        m = re.search(r"class\s+" + re.escape(dto) + r"\b", text)
        if not m:
            continue
        seg = text[m.start():m.start() + 2000]
        decs = re.findall(r"@(Is\w+|Matches|ValidateNested|ArrayMaxSize|MinLength|MaxLength|Length|ValidateIf)\s*\(", seg[:1500])
        if decs:
            line = line_of(text, m.start())
            out.append({"kind": "class-validator", "weight": 2,
                        "file": str(p.relative_to(root)), "line": line,
                        "text": f"DTO {dto} с class-validator: " + ", ".join(f"@{d}" for d in sorted(set(decs))[:8]),
                        "where": handler_m.qual})
        break
    return out


def detect_dirs(root: Path) -> tuple[str, str]:
    """BFF: каталог src внутри bff-server/bff*; MCP: верхнеуровневый каталог с go.mod."""
    bff = ""
    for cand in sorted(root.rglob("bff-server")):
        if (cand / "src").is_dir():
            bff = str((cand / "src").relative_to(root))
            break
    if not bff:
        for cand in sorted(root.glob("*/src")):
            if "bff" in cand.parent.name.lower():
                bff = str(cand.relative_to(root))
                break
    mcp = ""
    for gm in sorted(root.glob("*/go.mod")):
        mcp = str(gm.parent.relative_to(root))
        break
    return bff, mcp


def main() -> int:
    ap = argparse.ArgumentParser(description="Attack-surface extractor: C#/ASP.NET + NestJS BFF + Go MCP")
    ap.add_argument("--root", required=True)
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", default="surface-out")
    ap.add_argument("--max-depth", type=int, default=6)
    ap.add_argument("--bff-dir", default="", help="каталог BFF (NestJS) относительно --root")
    ap.add_argument("--mcp-dir", default="", help="каталог MCP-сервиса (Go) относительно --root")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    name = args.name or root.name
    bff_rel = (args.bff_dir or "").strip("/")
    mcp_rel = (args.mcp_dir or "").strip("/")
    if not bff_rel or not mcp_rel:
        dbff, dmcp = detect_dirs(root)
        bff_rel = bff_rel or dbff
        mcp_rel = mcp_rel or dmcp
    ctx = build(root, name, Path(args.out), args.max_depth, bff_rel=bff_rel, mcp_rel=mcp_rel)
    st = ctx["stats"]
    print(f"interfaces: {st['routes']}  reachable funcs: {st['reachable_funcs']}  sinks: {st['sinks']}")
    print(f"validation: {st['by_status']}")
    print(f"report: {Path(args.out).resolve() / 'attack-surface.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
