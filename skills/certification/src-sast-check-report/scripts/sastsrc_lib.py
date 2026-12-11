#!/usr/bin/env python3
"""Общая часть src-sast-check-report: чтение отчёта SAST, колонки, орфография, оформление.

Отчёт SAST (csv/xlsx) — размеченная таблица срабатываний статических анализаторов. Формы входа:
выгрузка PTAF (`Критичность, Название, Вердикт, Комментарий, …`, 15 колонок), OakShield
(`Инструмент, Компонент, Категория, …, Примечания`, 10) и канонический XLSX по ГОСТ Р 71207-2024
(`Инструмент, Компонент, Категория, ID, Критичность, Файл, Строка, Описание, Примечания`, 9).

Правила чтения и оформления унаследованы от `src-dep-check-report` (srcdep_lib), но здесь
нет ни NVD, ни диапазонов версий, ни статусов fp/na — это данные SAST, а не заимствованных
компонентов. Требует openpyxl; в этом профиле — интерпретатор из
`~/.hermes/tools/python-*/bin/python3`.
"""
from __future__ import annotations

import re
from pathlib import Path

try:
    from openpyxl import load_workbook
except ImportError:  # pragma: no cover
    raise SystemExit("нужен openpyxl: '<tools>/bin/python3' -m pip install openpyxl")

# Колонки SAST-отчёта и их синонимы. Порядок значений в списке — от специфичного к общему:
# «описание правила» должно отхватить колонку раньше, чем «правило» (подстрока), поэтому
# сопоставление идёт по самой длинной строке синонима и по уже занятым колонкам.
FIELDS = {
    "severity": ["критичность", "уровень опасности", "severity", "criticality"],
    "title": ["название", "заголовок", "сообщение", "title", "finding", "описание"],
    "verdict": ["вердикт", "verdict", "категория", "категория триажа"],
    "detail": ["комментарий", "обоснование", "комментарий триажа", "примечания", "detail"],
    "finding_id": ["id находки", "идентификатор находки", "идентификатор", "id"],
    "state": ["состояние", "state"],
    "occurrences": ["вхождения", "occurrences", "количество вхождений"],
    "scanner": ["сканеры", "сканер", "инструмент", "scanner"],
    "file": ["файлы", "файл", "files", "file"],
    "line": ["строка", "line"],
    "component": ["компонент", "component"],
    "source": ["источник", "source"],
    "rule_id": ["правило (rule_id)", "rule_id", "rule id", "правило"],
    "rule_name": ["описание правила (rule_name)", "описание правила", "rule_name", "rule name"],
    "severity_raw": ["severity сканера (raw)", "severity сканера", "severity_raw", "severity raw"],
    "sarif_level": ["уровень sarif", "sarif_level", "sarif level"],
    "end_line": ["строка конца", "end_line", "end line"],
    "rule_url": ["ссылка на описание правила", "ссылка", "rule_url", "url правила"],
    "snippet": ["фрагмент кода", "фрагмент", "snippet", "код"],
}

# опечатки, уже встречавшиеся в обоснованиях; ключ — как написано, значение — как надо.
# Только одиночные слова: замена идёт целым словом и читается по исправленной ячейке.
TYPOS = {
    "испольузется": "используется", "используеться": "используется",
    "используються": "используются", "использовуется": "используется",
    "уязвимостьть": "уязвимость", "уязвимсоть": "уязвимость",
    "уязвимостейй": "уязвимостей", "уязвимостий": "уязвимостей",
    "компанента": "компонента", "компонет": "компонент",
    "библиотекa": "библиотека", "безопастность": "безопасность",
    "безопаснось": "безопасность", "влияет на безопастность": "влияет на безопасность",
    "обоснованние": "обоснование", "эксплуатаця": "эксплуатация",
    "экспилуатируем": "эксплуатируем", "экспилуатируется": "эксплуатируется",
    "экспилуатируема": "эксплуатируема", "экспилуатируемой": "эксплуатируемой",
    "достижимостьть": "достижимость", "недотсупен": "недоступен",
    "проиходит": "происходит", "атакуешего": "атакующего",
    "атакуещий": "атакующий", "атакуещая": "атакующая",
    "переполнениие": "переполнение", "подтверждаетса": "подтверждается",
    "ложноположительнoe": "ложноположительное",
    # добавлено по разбору тестового отчёта: искажённое слово и устойчивое «в виду того»
    "еспильзуетсвя": "используется", "в виду того": "ввиду того",
    # опечатка раскладки: набрано в EN-раскладке («Ezpdbvjcnm» = «Уязвимость»)
    "ezpdbvjcnm": "уязвимость",
}

# Критичность: ранги для фильтра. Ниже High строки в итоговый отчёт не попадают
# (см. KEEP_FROM_RANK); нераспознанное значение — не ошибка фильтра, а ошибка поля.
SEVERITY_RANK = {
    "critical": 3, "критическая": 3, "критический": 3, "критично": 3, "blocker": 3,
    "high": 2, "высокая": 2, "высокий": 2, "высоко": 2,
    "medium": 1, "moderate": 1, "средняя": 1, "средний": 1,
    "low": 0, "низкая": 0, "низкий": 0,
    "info": 0, "informational": 0, "information": 0, "note": 0,
    "информационная": 0, "информационный": 0,
}
KEEP_FROM_RANK = 2  # High и Critical остаются, medium/low/info — строка удаляется


def severity_rank(value):
    """Ранг критичности по словарю или None, если значение не распознано.

    None — это не «низкая критичность», а грязь в ячейке (`дщц`, `???`): строку нельзя
    ни оставить молча, ни удалить по правилу фильтра, поэтому она остаётся и попадает
    в раздел «Ошибки в полях».
    """
    if value is None:
        return None
    key = str(value).strip().lower()
    return SEVERITY_RANK.get(key) if key else None


# ---------------------------------------------------------------- проверки полей
_PATH_TAIL = re.compile(r":\d+(-\d+)?$")          # «…/файл.cc:83» — хвост со строкой


def path_problem(value) -> str:
    """`Файл` — путь, который не правится; вернуть описание дефекта или пустую строку.

    Структурированный путь — это хотя бы один разделитель каталогов (`/` или `\\`),
    без пробелов внутри, с непустым последним сегментом; хвост `:строка` допускается.
    Пустое значение дефектом не считается (это раздел «Пустые поля»).
    """
    v = "" if value is None else str(value).strip()
    if not v:
        return ""
    if re.search(r"\s", v):
        return "пробелы внутри пути"
    core = _PATH_TAIL.sub("", v)
    if not re.search(r"[\\/]", core):
        return "нет разделителей каталогов — это не путь"
    if not re.search(r"[\\/][^\\/]+$", core):
        return "путь обрывается на разделителе"
    return ""


def line_problem(value) -> str:
    """`Строка` — номер строки; не числовое значение возвращает описание дефекта."""
    v = "" if value is None else str(value).strip()
    if not v:
        return ""
    if re.fullmatch(r"\d+", v) or re.fullmatch(r"\d+\.0", v):
        return ""
    return "не число — номер строки ожидается цифрами"


# ---------------------------------------------------------------- логичность комментария
_VOWELS = set("аеёиоуыэюяaeiouy")
_CONSONANTS = "бвгджзйклмнпрстфхцчшщbcdfghjklmnpqrstvwxz"


def _unreadable_word(word: str) -> bool:
    """Слово не читается: нет гласных, пять согласных подряд или тройной повтор.

    Проверка не про орфографию (её правит словарь), а про осмысленность: русский или
    английский токен длиной от трёх букв почти всегда содержит гласную.
    """
    core = re.sub(r"[^0-9A-Za-zА-Яа-яЁё]", "", word)
    if len(core) < 3:
        return False
    low = core.lower()
    if not any(ch in _VOWELS for ch in low):
        return True
    if re.search(rf"[{_CONSONANTS}]{{5,}}", low):
        return True
    return bool(re.search(r"(.)\1\1", low))


def comment_problem(text) -> str:
    """`Комментарий` — обоснование по уязвимости; вернуть описание бреда или пустую строку.

    Пустое значение дефектом не считается (это «Пустые поля»). Оценивается только
    читаемость: нечитаемые слова, их доля и полное отсутствие букв. Смысл вердикта не
    переписывается и не «улучшается» — предложение по заполнению уходит в рекомендации.
    """
    v = "" if text is None else str(text).strip()
    if not v:
        return ""
    if not re.search(r"[A-Za-zА-Яа-яЁё]", v):
        return "нет букв — не текст обоснования"
    # оцениваются только слова: пути, URL и идентификаторы в тексте — не мусор
    words = [w for w in re.split(r"\s+", v) if re.fullmatch(r"[A-Za-zА-Яа-яЁё-]+", w)]
    if not words:
        return ""
    bad = [w for w in words if _unreadable_word(w)]
    if not bad:
        return ""
    share = len(bad) / max(1, len(words))
    listed = ", ".join(f"«{w}»" for w in bad[:5])
    if len(words) <= 2 or share >= 0.4:
        return f"не читается как комментарий по уязвимости: {listed}"
    return f"нечитаемые слова: {listed}"


def suggest_comment(verdict, title, file, line, component) -> str:
    """Предлагаемый текст для «Комментария» — шаблон по вердикту и контексту находки.

    Понимает и свободные вердикты выгрузок (`Ложное срабатывание`, `false-positive`,
    `Не протриажено`, `to_review`), и словарь категорий ГОСТ Р 71207-2024
    («Истинное, требующее исправления», «Истинное, не требующее исправления»,
    «Ложноположительное»). Это только рекомендация для человека: ячейка в отчёте не меняется.
    """
    place = ""
    if str(file or "").strip():
        place = str(file).strip()
        if str(line or "").strip():
            place += f":{str(line).strip()}"
    elif str(component or "").strip():
        place = str(component).strip()
    else:
        place = "указанном компоненте"
    title = (str(title or "").strip() or "находка")
    verdict = str(verdict or "").strip()
    low = verdict.lower()
    if "ложное" in low or "ложноположительн" in low or "false" in low:
        return (f"Ложное срабатывание: правило «{title}» не подтверждается в {place} — "
                f"уязвимый код недостижим или отсутствует; проверено по коду.")
    if "не требует" in low or "без исправления" in low:
        return (f"Истинное без исправления: правило «{title}» применимо, но в {place} эксплуатация "
                f"невозможна — указать причину (недостижимость, компенсация, штатное поведение).")
    if "требует исправления" in low or "истинное" in low or "true" in low:
        return (f"Истинное срабатывание: правило «{title}» подтверждается в {place} — указать "
                f"влияние на безопасность и сослаться на патч или план исправления.")
    if not low or "не протриаж" in low or "to_review" in low:
        return (f"Требуется триаж: проверить достижимость «{title}» в {place}, оценить влияние "
                f"и указать вердикт с обоснованием.")
    return (f"Обоснование вердикта «{verdict}»: указать, почему «{title}» в {place} "
            f"не приводит к эксплуатации.")



# ---------------------------------------------------------------- чтение
def find_header(rows):
    """Шапка по совпадению имён колонок, не по позиции; над ней бывает служебная строка.

    Возвращает (номер строки, список нормализованных ключей шапки) или (None, None).
    Синоним ищется как подстрока ключа: заголовки в выгрузках бывают вида
    «Правило (rule_id)» и «Описание правила (rule_name)».

    Считаются **занятые колонки**, а не найденные поля: лист-выгрузка CSV в одной
    ячейке содержит всю шапку одной строкой, и подстрочный поиск находил в ней три-четыре
    поля, объявляя шапкой сам дамп. Такой лист шапкой не считается и уходит в разбор
    `_csv_cells`, где строка разбирается по разделителю.
    """
    for rnum, row in rows[:10]:
        keys = [str(c).strip().lower() if c not in (None, "") else "" for c in row]
        if sum(1 for k in keys if k) < 3:
            continue
        if len(column_map(keys)) >= 3:
            return rnum, keys
    return None, None


def column_map(header):
    """Сопоставить колонки полям. Самые длинные синонимы первыми, колонка занимается один раз.

    «описание правила» (rule_name) длиннее «правило» (rule_id), поэтому отхватывается раньше;
    иначе «правило» как подстрока забрала бы обе колонки.
    """
    used, idx = set(), {}
    all_syns = [(field, s) for field, syns in FIELDS.items() for s in syns]
    all_syns.sort(key=lambda x: -len(x[1]))
    for field, s in all_syns:
        if field in idx:
            continue
        for pos, k in enumerate(header):
            if pos in used or not k:
                continue
            if s in k:
                idx[field] = pos
                used.add(pos)
                break
    return idx


def _bytes_via_cp1251(text):
    """Обратное кодирование, когда в строке остались управляющие байты (0x98 и подобные).

    Конвертер без таблицы cp1251 оставляет такие байты как есть (U+0098), и обычный
    `encode("cp1251")` падает. Здесь байты младше 0x100 переносятся как есть, остальное — cp1251.
    """
    out = bytearray()
    for ch in text:
        if ord(ch) < 0x100:
            out.append(ord(ch))
            continue
        try:
            out += ch.encode("cp1251")
        except UnicodeEncodeError:
            out += b"?"
    try:
        return bytes(out).decode("utf-8")
    except UnicodeDecodeError:
        return None


def fix_mojibake(text):
    """`РњС‹ РЅРµ` → `Мы не`: UTF-8, прочитанный как cp1251.

    Выгрузки перекодированы неровно: часть символов имеет cp1251-аналог, байты без аналога
    (0x98) остаются управляющими. Сначала обычный проход, затем побайтовый — до трёх раз.
    Настоящий русский текст в UTF-8 так не декодируется, поэтому исходное не портится.
    """
    if not isinstance(text, str) or ("Р" not in text and "С" not in text):
        return text
    cur = text
    for _ in range(3):
        try:
            nxt = cur.encode("cp1251").decode("utf-8")
        except UnicodeEncodeError:
            nxt = _bytes_via_cp1251(cur)
        except UnicodeDecodeError:
            break
        if not nxt or nxt == cur:
            break
        cur = nxt
    return cur


def _csv_cells(rows):
    """Лист-одна-колонка с CSV-текстом (выгрузка в ячейку): разбираем в таблицу."""
    import csv
    import io
    vals = [fix_mojibake(str(v)) for _, row in rows for v in row if v not in (None, "")]
    if not vals:
        return None
    head = vals[0]
    if head.count(",") + head.count(";") + head.count("\t") < 3:
        return None
    delim = max((",", ";", "\t"), key=head.count)
    parsed = [r for r in csv.reader(io.StringIO("\n".join(vals)), delimiter=delim)]
    return [(i + 1, [fix_mojibake(c) for c in r]) for i, r in enumerate(parsed)]


def read_table(path: Path):
    """Самая содержательная таблица книги: (workbook, sheetname, header_row, colmap, rows).

    Лист ищется по числу строк данных, а не по порядку. CSV читается с явным выбором
    кодировки (`utf-8-sig`, `utf-8`, `cp1251`, `cp1252`), двойное перекодирование снимается
    поячеечно. Для CSV возвращается `(None, "csv", hnum, colmap, rows)`.
    """
    if path.suffix.lower() == ".csv":
        import csv
        raw = path.read_bytes()
        text = None
        for enc in ("utf-8-sig", "utf-8", "cp1251", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("cp1251", errors="replace")
        delim = max((";", ",", "\t"), key=lambda d: text.split("\n", 1)[0].count(d))
        rows = [(i + 1, [fix_mojibake(c) for c in r])
                for i, r in enumerate(csv.reader(text.splitlines(), delimiter=delim))]
        hnum, hdr = find_header(rows)
        if not hdr:
            raise SystemExit("шапка отчёта не найдена")
        return None, "csv", hnum, column_map(hdr), rows

    wb = load_workbook(path)
    best = None
    for ws in wb.worksheets:
        rows = [(r[0].row, [c.value for c in r]) for r in ws.iter_rows()]
        cands = []
        hnum, hdr = find_header(rows)
        if hdr:
            cands.append((rows, hnum, hdr))
        if not hdr:      # лист-выгрузка в одну колонку
            parsed = _csv_cells(rows)
            if parsed:
                ph, phdr = find_header(parsed)
                if phdr:
                    cands.append((parsed, ph, phdr))
        for rws, h, hd in cands:
            filled = sum(1 for n, r in rws if n > h and any(str(v).strip() for v in r if v is not None))
            if best is None or filled > best[0]:
                best = (filled, ws.title, h, column_map(hd), rws)
    if best is None:
        raise SystemExit("шапка отчёта не найдена ни на одном листе")
    _, title, hnum, idx, rows = best
    return wb, title, hnum, idx, rows


def cell(row, idx, field):
    i = idx.get(field)
    if i is None or i >= len(row):
        return ""
    v = row[i]
    return "" if v is None else str(v).strip()


# ---------------------------------------------------------------- орфография
def _preserve_case(orig, good):
    """Вернуть «good» с регистром первой буквы как у найденного «orig»."""
    if orig and orig[0].isupper():
        return good[0].upper() + good[1:]
    return good


def fix_text(text: str):
    """Только орфография по словарю и лишние пробелы. Формулировка не переписывается.

    Возвращает (новый текст, список оснований). Пунктуация и смысловые правки здесь запрещены.
    Замена регистронезависима: опечатка в начале предложения («Эксплуатаця…») правится так же,
    как в середине, а регистр первой буквы сохраняется.
    """
    if not text:
        return text, []
    fixed, notes = text, []
    for bad, good in TYPOS.items():
        pattern = re.compile(re.escape(bad), re.IGNORECASE)
        if pattern.search(fixed):
            fixed = pattern.sub(lambda m: _preserve_case(m.group(0), good), fixed)
            notes.append(f"опечатка: «{bad}» → «{good}»")
    new = re.sub(r"[ \t]{2,}", " ", fixed).strip()
    if new != fixed:
        notes.append("формат: лишние пробелы")
        fixed = new
    return fixed, notes


# ---------------------------------------------------------------- оформление
def find_template(src: Path, explicit=None):
    """Образец оформления: явный путь, затем каталог «пример» рядом с отчётом, затем встроенный."""
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.exists() else None
    ex = src.parent / "пример"
    if ex.is_dir():
        for f in sorted(ex.glob("*.xlsx")):
            if not f.name.startswith("~$"):
                return f
    builtin = Path(__file__).resolve().parent.parent / "assets" / "report-template.xlsx"
    return builtin if builtin.exists() else None


def apply_template(ws, ncols, nrows, tpl: Path):
    """Наложить оформление образца на лист, собранный из csv.

    csv не несёт ни ширин, ни шрифтов, ни фильтров, поэтому вид берётся с образца: ширины
    колонок, таблица со стилем (полосы и кнопки фильтра), закрепление шапки, её высота,
    тема книги (без неё `TableStyleMedium7` выходит оранжевым, а не зелёным `70AD47`).
    """
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo

    twb = load_workbook(tpl)
    tws = twb[twb.sheetnames[0]]
    try:
        ws.parent.loaded_theme = twb.loaded_theme
    except Exception:
        pass
    for i in range(1, ncols + 1):
        dim = tws.column_dimensions.get(get_column_letter(i))
        if dim is not None and dim.width:
            ws.column_dimensions[get_column_letter(i)].width = dim.width
    style = ("TableStyleMedium7", True, False, False, False)
    for t in tws.tables.values():
        ti = getattr(t, "tableStyleInfo", None)
        if ti is not None:
            style = (ti.name or "TableStyleMedium7", bool(ti.showRowStripes),
                     bool(ti.showFirstColumn), bool(ti.showLastColumn),
                     bool(ti.showColumnStripes))
        break
    base = re.sub(r"[^A-Za-z0-9]+", "_", ws.title).strip("_")[:24]
    name = ("report_" + base) if base else "report_data"
    table = Table(displayName=name or "report_table",
                  ref=f"A1:{get_column_letter(ncols)}{nrows}")
    table.tableStyleInfo = TableStyleInfo(name=style[0], showFirstColumn=style[2],
                                          showLastColumn=style[3], showRowStripes=style[1],
                                          showColumnStripes=style[4])
    ws.add_table(table)
    if tws.freeze_panes:
        ws.freeze_panes = tws.freeze_panes
    if tws.row_dimensions[1].height:
        ws.row_dimensions[1].height = tws.row_dimensions[1].height
    return style[0]


# поля, которых нет в образце, но которым нужна осмысленная ширина
DEFAULT_WIDTHS = {"component": 42, "line": 9, "source": 14, "finding_id": 8}


def style_output(ws, hnum, tpl):
    """Оформить готовый лист как в src-dep — для любого входа (csv и xlsx).

    Ширины назначаются по ПОЛЮ колонки, а не по позиции: порядок колонок у форматов разный
    (PTAF: Критичность/Название/…; OakShield: Инструмент/Компонент/Категория/…), и позиционные
    ширины разъехались бы. Таблица со стилем образца, закрепление шапки, её высота и тема книги
    переносятся с образца; прежние таблицы листа убираются, чтобы не конфликтовать.
    """
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo

    twb = load_workbook(tpl)
    tws = twb[twb.sheetnames[0]]
    tpl_hdr = [str(tws.cell(row=1, column=c).value).strip().lower() if tws.cell(row=1, column=c).value else ""
               for c in range(1, tws.max_column + 1)]
    tpl_idx = column_map(tpl_hdr)
    field_w = {}
    for field, pos in tpl_idx.items():
        d = tws.column_dimensions.get(get_column_letter(pos + 1))
        if d is not None and d.width:
            field_w[field] = d.width
    style = ("TableStyleMedium7", True, False, False, False)
    for t in tws.tables.values():
        ti = getattr(t, "tableStyleInfo", None)
        if ti is not None:
            style = (ti.name or "TableStyleMedium7", bool(ti.showRowStripes),
                     bool(ti.showFirstColumn), bool(ti.showLastColumn), bool(ti.showColumnStripes))
            break
    try:
        ws.parent.loaded_theme = twb.loaded_theme
    except Exception:
        pass

    ncols = ws.max_column
    hdr = [str(ws.cell(row=hnum, column=c).value).strip().lower() if ws.cell(row=hnum, column=c).value else ""
           for c in range(1, ncols + 1)]
    tgt_idx = column_map(hdr)
    pos2field = {p: f for f, p in tgt_idx.items()}
    for c in range(1, ncols + 1):
        field = pos2field.get(c - 1)
        if field:
            width = field_w.get(field) or DEFAULT_WIDTHS.get(field) or 18
        else:
            width = 18
        ws.column_dimensions[get_column_letter(c)].width = width
        ws.cell(row=hnum, column=c).alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[hnum].height = 30

    for name in list(ws.tables.keys()):
        del ws.tables[name]
    base = re.sub(r"[^A-Za-z0-9]+", "_", str(ws.title)).strip("_")[:24] or "data"
    last_row = max(ws.max_row, hnum + 1)
    table = Table(displayName=f"report_{base}",
                  ref=f"A{hnum}:{get_column_letter(ncols)}{last_row}")
    table.tableStyleInfo = TableStyleInfo(name=style[0], showFirstColumn=style[2],
                                          showLastColumn=style[3], showRowStripes=style[1],
                                          showColumnStripes=style[4])
    ws.add_table(table)
    ws.freeze_panes = f"A{hnum + 1}"
    return style[0]
