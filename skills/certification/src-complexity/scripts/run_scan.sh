#!/usr/bin/env bash
# run_scan.sh — прогон Lizard по каталогу задачи SRC.COMPLEXITY.
#
# Вход скилла — каталог с фиксированным именем SRC.COMPLEXITY и двумя подпапками:
#
#   SRC.COMPLEXITY/
#     input/    исходные тексты (архив .zip/.tar.gz либо каталог с кодом)
#               и, если нужна сверка, материалы фаззинг-тестирования
#     output/   выдача: report_YYYYMMDD.csv, report_YYYYMMDD.html
#               (+ complexity_report_fuzz_chk_YYYYMMDD.html при сверке)
#
#   run_scan.sh <каталог SRC.COMPLEXITY> [--src ИМЯ] [--ccn N] [--nloc N]
#               [--tool PATH] [--keep-work] [--any-name]
#
# Всё временное (распаковка, venv, кэш pip) живёт в локальном scratch-каталоге
# и удаляется по завершении. input/ не изменяется: пишем только в output/.
set -euo pipefail

CCN=15
NLOC=50
TASK=""
SRC_NAME=""
TOOL="${SRC_COMPLEXITY_TOOL:-}"
KEEP_WORK=0
ANY_NAME="${SRC_COMPLEXITY_ANY_NAME:-0}"

die()  { printf '[x] %s\n' "$*" >&2; exit 1; }
say()  { printf '[*] %s\n' "$*"; }
ok()   { printf '[+] %s\n' "$*"; }
warn() { printf '[!] %s\n' "$*" >&2; }

usage() {
  cat <<'U'
Использование: run_scan.sh <каталог SRC.COMPLEXITY> [параметры]

  <каталог>        каталог задачи с именем SRC.COMPLEXITY; внутри input/ и output/
  --src ИМЯ        имя источника внутри input/ (архив или каталог), если их несколько
  --ccn N          порог цикломатической сложности (по умолчанию 15)
  --nloc N         порог размера функции, строк кода (по умолчанию 50)
  --tool PATH      путь к lizard_scan.py (иначе — автопоиск)
  --keep-work      не удалять временный каталог (для разбора сбоев)
  --any-name       не требовать имени SRC.COMPLEXITY (отладка на черновых каталогах)

Структура задачи (создаётся заранее):
  SRC.COMPLEXITY/input/    исходные тексты + материалы фаззинга (+DIST.FUZZ/)
  SRC.COMPLEXITY/output/   каталог выдачи (создаётся, если его нет)

Окружение:
  SRC_COMPLEXITY_PYTHON   интерпретатор с рабочим `-m pip`
  SRC_COMPLEXITY_TOOL     путь к lizard_scan.py
  SRC_COMPLEXITY_WORK     каталог для временных файлов (только локальный диск)

На выходе: report_YYYYMMDD.csv и report_YYYYMMDD.html в <каталог>/output.
U
}

while [ $# -gt 0 ]; do
  case "$1" in
    --src)   SRC_NAME="${2:?--src требует значения}"; shift 2 ;;
    --ccn)   CCN="${2:?--ccn требует значения}"; shift 2 ;;
    --nloc)  NLOC="${2:?--nloc требует значения}"; shift 2 ;;
    --tool)  TOOL="${2:?--tool требует значения}"; shift 2 ;;
    --keep-work) KEEP_WORK=1; shift ;;
    --any-name)  ANY_NAME=1; shift ;;
    --out)   die "--out больше не поддерживается: выдача всегда пишется в <каталог>/output" ;;
    -h|--help) usage; exit 0 ;;
    -*) die "неизвестный параметр: $1" ;;
    *)  [ -z "$TASK" ] || die "каталог указан дважды: $TASK и $1"; TASK="$1"; shift ;;
  esac
done

[ -n "$TASK" ] || { usage >&2; exit 2; }
[ -d "$TASK" ] || die "каталог задачи не найден: $TASK"
TASK="$(readlink -f "$TASK")"
TASK_NAME="$(basename "$TASK")"

if [ "$TASK_NAME" != "SRC.COMPLEXITY" ] && [ "$ANY_NAME" != "1" ]; then
  die "вход скилла — каталог с именем SRC.COMPLEXITY, получено: $TASK_NAME
    переименуйте каталог (mv '$TASK' '$(dirname "$TASK")/SRC.COMPLEXITY') либо
    запустите с --any-name, если это черновой прогон"
fi

IN="$TASK/input"
OUT="$TASK/output"

[ -d "$IN" ] || die "в $TASK нет подпапки input/
    ожидается: SRC.COMPLEXITY/input/ — исходные тексты (архив или каталог с кодом)
    и, при сверке, материалы фаззинг-тестирования"
[ -n "$(find "$IN" -mindepth 1 -maxdepth 1 -print -quit)" ] || die "подпапка input/ пуста: положите архив исходников или каталог с исходными текстами"

mkdir -p "$OUT" 2>/dev/null || die "не удалось создать каталог выдачи: $OUT"
OUT="$(readlink -f "$OUT")"
[ -w "$OUT" ] || die "нет прав на запись в $OUT"

ok "Задача: $TASK"
ok "Вход:   $IN"
ok "Выдача: $OUT"

# ---------- поиск исходников и материалов фаззинга внутри input/ ----------
is_fuzz_dir() {
  local n
  n="$(basename "$1" | tr '[:upper:]' '[:lower:]')"
  case "$n" in
    '+dist.fuzz'|'dist.fuzz'|fuzz|fuzzing|fuzz-materials|'материалы фаззинга') return 0 ;;
  esac
  return 1
}

if [ -n "$SRC_NAME" ]; then
  SRC="$IN/$SRC_NAME"
  [ -e "$SRC" ] || die "в input/ нет '$SRC_NAME'; содержимое: $(ls -A "$IN" | tr '\n' ' ')"
else
  cands=()
  while IFS= read -r f; do cands+=("$f"); done < <(
    find "$IN" -maxdepth 1 -type f \( -name '*.zip' -o -name '*.tar.gz' -o -name '*.tgz' \) | sort
  )
  while IFS= read -r d; do
    is_fuzz_dir "$d" && continue
    cands+=("$d")
  done < <(find "$IN" -maxdepth 1 -mindepth 1 -type d ! -name '.*' ! -name '__MACOSX' | sort)

  [ "${#cands[@]}" -gt 0 ] || die "в input/ нет ни архива (*.zip, *.tar.gz, *.tgz), ни каталога с исходными текстами
    ожидается один источник: input/<архив> либо input/<каталог с кодом>;
    если исходники лежат прямо в input/, оберните их в подкаталог или заархивируйте"
  if [ "${#cands[@]}" -gt 1 ]; then
    die "в input/ несколько кандидатов в исходники:
$(printf '      %s\n' "${cands[@]#"$IN"/}")
    оставьте один источник либо укажите нужный: --src <имя>
    материалы фаззинг-тестирования складываются в input/+DIST.FUZZ/"
  fi
  SRC="${cands[0]}"
fi
SRC="$(readlink -f "$SRC")"
ok "Исходники: input/$(basename "$SRC")"

fuzz_dirs=()
while IFS= read -r d; do is_fuzz_dir "$d" && fuzz_dirs+=("$d"); done < <(
  find "$IN" -maxdepth 1 -mindepth 1 -type d | sort
)
if [ "${#fuzz_dirs[@]}" -gt 0 ]; then
  for d in "${fuzz_dirs[@]}"; do
    n_files="$(find "$d" -type f | wc -l)"
    if [ "$n_files" -eq 0 ]; then
      warn "Материалы фаззинга: input/$(basename "$d") — каталог пуст"
    else
      ok "Материалы фаззинга: input/$(basename "$d") ($n_files файлов)"
    fi
  done
else
  say "Материалы фаззинга в input/ не найдены — раздел B (сверка) будет не по чему"
fi

# ---------- интерпретатор с pip ----------
pick_python() {
  local cands=() p
  [ -n "${SRC_COMPLEXITY_PYTHON:-}" ] && cands+=("$SRC_COMPLEXITY_PYTHON")
  for p in "$HOME"/.hermes/tools/python-*/bin/python3; do
    [ -x "$p" ] && cands+=("$p")
  done
  cands+=(/usr/bin/python3 python3)
  for p in "${cands[@]}"; do
    if [ -x "$p" ] && "$p" -m pip --version >/dev/null 2>&1; then
      echo "$p"; return 0
    fi
  done
  return 1
}

# ---------- инструмент ----------
pick_tool() {
  local cands=() p
  [ -n "$TOOL" ] && cands+=("$TOOL")
  # копия инструмента, сохранённая рядом со скриптом (шара могла быть очищена)
  cands+=("$(cd "$(dirname "$0")" && pwd)/lizard_scan.py")
  while IFS= read -r p; do cands+=("$p"); done < <(
    find /mnt/hgfs ~/Desktop ~/work -maxdepth 4 -name lizard_scan.py -type f 2>/dev/null | head -5
  )
  for p in "${cands[@]}"; do
    [ -f "$p" ] && { echo "$p"; return 0; }
  done
  return 1
}

PY="$(pick_python)" || die "нет интерпретатора с рабочим pip (см. SRC_COMPLEXITY_PYTHON)"
TOOL="$(pick_tool)" || die "lizard_scan.py не найден: укажите --tool PATH"
ok "Python: $PY"
ok "Инструмент: $TOOL"

# ---------- временный каталог (только локально) ----------
WORK="${SRC_COMPLEXITY_WORK:-}"
if [ -z "$WORK" ]; then
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/src-complexity.XXXXXX")"
fi
case "$WORK" in
  /mnt/hgfs/*|/media/*) die "временный каталог на общей папке VM недопустим: $WORK" ;;
esac
mkdir -p "$WORK/src" "$WORK/home"
ok "Временный каталог: $WORK"

cleanup() {
  if [ "$KEEP_WORK" = "1" ]; then
    say "Временный каталог сохранён: $WORK"
  else
    find "$WORK" -mindepth 1 -delete 2>/dev/null || rm -rf -- "$WORK"
    rmdir "$WORK" 2>/dev/null || true
    say "Временный каталог удалён"
  fi
}
trap cleanup EXIT

# ---------- распаковка ----------
unpack_tar() {  # $1 архив, $2 каталог назначения
  mkdir -p "$2"
  tar xzf "$1" -C "$2" --strip-components=1 2>/dev/null || \
    die "не удалось распаковать $1"
}

# пакеты-архивы в каталоге: в его корне либо в единственном подкаталоге-контейнере
# (sources/); печатает строку-каталог пакетов или пустую строку
pkg_root_of_dir() {  # $1 каталог
  local d="$1" tars=() tops=()
  while IFS= read -r f; do tars+=("$f"); done < <(
    find "$d" -maxdepth 1 -type f \( -name '*.tar.gz' -o -name '*.tgz' \) | sort)
  if [ "${#tars[@]}" -gt 0 ]; then echo "$d"; return 0; fi
  while IFS= read -r f; do tops+=("$f"); done < <(
    find "$d" -maxdepth 1 -mindepth 1 -type d | sort)
  if [ "${#tops[@]}" -eq 1 ]; then
    while IFS= read -r f; do tars+=("$f"); done < <(
      find "${tops[0]}" -maxdepth 1 -type f \( -name '*.tar.gz' -o -name '*.tgz' \) | sort)
    if [ "${#tars[@]}" -gt 0 ]; then echo "${tops[0]}"; return 0; fi
  fi
  echo ""
}

unpack_packages() {  # $1 каталог пакетов, $2 каталог дерева
  local root="$1" dest="$2" f n
  while IFS= read -r f; do
    n="$(basename "$f")"; n="${n%.tar.gz}"; n="${n%.tgz}"
    unpack_tar "$f" "$dest/$n"
    ok "  распакован пакет: $n"
  done < <(find "$root" -maxdepth 1 -type f \( -name '*.tar.gz' -o -name '*.tgz' \) | sort)
}

prepare_source() {  # $1 источник, $2 каталог для дерева исходников
  local src="$1" dest="$2" f n
  case "$src" in
    *.zip)
      unzip -q "$src" -d "$dest/_zip" || die "не удалось распаковать $src"
      # Пакетами считаются только архивы, лежащие в корне zip (или в единственном
      # подкаталоге-контейнере sources/). Вложенные tar.gz (test-set, тестовые
      # данные) — часть дерева исходников.
      local tars=() nested=() pkgroot f2
      pkgroot="$(pkg_root_of_dir "$dest/_zip")"
      if [ -n "$pkgroot" ]; then
        while IFS= read -r f; do tars+=("$f"); done < <(
          find "$pkgroot" -maxdepth 1 -type f \( -name '*.tar.gz' -o -name '*.tgz' \) | sort)
      else
        pkgroot="$dest/_zip"
      fi
      while IFS= read -r f; do
        f2="$(dirname "$f")"
        [ "$f2" = "$pkgroot" ] && continue
        nested+=("$f")
      done < <(find "$dest/_zip" -type f \( -name '*.tar.gz' -o -name '*.tgz' \) | sort)
      for f in "${nested[@]}"; do
        say "  вложенный архив не пакет, остаётся в дереве: ${f#"$dest/_zip"/}"
      done
      if [ "${#tars[@]}" -eq 0 ]; then
        # в архиве лежит готовое дерево исходников
        local tops=() root
        while IFS= read -r f; do tops+=("$f"); done < <(
          find "$dest/_zip" -maxdepth 1 -mindepth 1 | sort)
        if [ "${#tops[@]}" -eq 1 ] && [ -d "${tops[0]}" ]; then
          root="${tops[0]}"   # единственный каталог-обёртка — снять его
        else
          root="$dest/_zip"   # несколько пакетов в корне — корень как есть
        fi
        ln -sfn "$root" "$dest/tree"
        return 0
      fi
      unpack_packages "$pkgroot" "$dest/tree"
      ;;
    *.tar.gz|*.tgz)
      n="$(basename "$src")"; n="${n%.tar.gz}"; n="${n%.tgz}"
      unpack_tar "$src" "$dest/tree/$n"
      ;;
    *)
      [ -d "$src" ] || die "неподдерживаемый тип источника: $src"
      # каталог с кодом или распакованная поставка (sources/*.tar.gz): пакеты
      # распаковываются так же, как в zip, — иначе они не попадут в прогон
      n="$(pkg_root_of_dir "$src")"
      if [ -n "$n" ]; then
        unpack_packages "$n" "$dest/tree"
        if [ "$n" != "$src" ]; then
          say "  пакеты взяты из подкаталога: ${n#"$src"/}"
        fi
      else
        ln -sfn "$src" "$dest/tree"
      fi
      ;;
  esac
}

prepare_source "$SRC" "$WORK/src"
TREE="$WORK/src/tree"
[ -d "$TREE" ] || die "после распаковки не найден каталог с исходниками"
ok "Исходники: $TREE ($(find -L "$TREE" -type f | wc -l) файлов, $(du -shL "$TREE" | cut -f1))"

# ---------- прогон ----------
say "Запуск Lizard (CCN > $CCN, NLOC > $NLOC)"
HOME="$WORK/home" XDG_CACHE_HOME="$WORK/home/.cache" \
  "$PY" "$TOOL" "$TREE" --ccn "$CCN" --nloc "$NLOC" --out "$OUT"

# ---------- нормализация путей ----------
csv="$(find "$OUT" -maxdepth 1 -name 'report_*.csv' -newermt '-10 minutes' -printf '%T@ %p\n' | sort -nr | head -1 | cut -d' ' -f2-)"
html="$(find "$OUT" -maxdepth 1 -name 'report_*.html' -newermt '-10 minutes' -printf '%T@ %p\n' | sort -nr | head -1 | cut -d' ' -f2-)"
[ -n "$csv" ] && [ -n "$html" ] || die "отчёты не найдены в $OUT"

"$PY" - "$TREE" "$(readlink -f "$TREE")" "$WORK" "$(basename "$SRC")" "$csv" "$html" <<'PYEOF'
import html, pathlib, sys
tree, real, work, label = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
files = sys.argv[5:]
esc = html.escape(label)
for f in files:
    p = pathlib.Path(f)
    t = p.read_text(encoding="utf-8")
    for pref in {tree, real}:
        t = t.replace(pref + "/", "src/").replace(pref, "src")
    t = t.replace("<b>Источник:</b>src<br>", f"<b>Источник:</b>{esc}<br>")
    if work in t or real in t:
        sys.exit(f"остался путь временного каталога в {p}")
    p.write_text(t, encoding="utf-8")
PYEOF
ok "Пути приведены к виду src/<пакет>/..."

# ---------- проверка выдачи ----------
"$PY" - "$csv" "$html" <<'PYEOF'
import csv, pathlib, re, sys
csv_p, html_p = sys.argv[1], sys.argv[2]
rows = sum(1 for _ in csv.DictReader(open(csv_p, encoding="utf-8")))
h = pathlib.Path(html_p).read_text(encoding="utf-8")
warns = max(0, h.count("<tr>") - 1)
funcs = int(re.search(r"Всего функций:</b>(\d+)", h).group(1))
assert funcs == rows, f"расхождение: CSV {rows} строк, HTML {funcs} функций"
print(f"[+] CSV: {rows} функций | HTML: {warns} предупреждений")
PYEOF

printf '\n[i] Отчёты:\n  %s\n  %s\n' "$csv" "$html"
printf '[i] Содержимое output/\n'
find "$OUT" -maxdepth 1 -mindepth 1 -printf '  %f\n' | sort
