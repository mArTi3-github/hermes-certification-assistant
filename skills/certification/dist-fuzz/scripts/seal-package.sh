#!/usr/bin/env bash
# Пломбировка собранной папки проверяющего: пересчёт SHA256SUMS по фактическому составу,
# проверка целостности, пересчёт чисел отчёта, итог по файлам и объёму.
#
#   scripts/seal-package.sh <каталог for-reviewers> [архив.tar.gz]
#
# Запускать из любой директории; порядок шагов менять нельзя — хеши считаются последними.
set -eu

ROOT=$(cd "${1:-.}" && pwd)
ARCHIVE=${2:-}
cd "$ROOT"

[ -d evidence/build ] || { echo "нет evidence/build — это не корень комплекта" >&2; exit 1; }
[ -f build/recalc-from-package.py ] || { echo "нет build/recalc-from-package.py" >&2; exit 1; }

# 1. Перечень собирается заново, оба служебных файла исключаются
find . -type f ! -path "./evidence/build/SHA256SUMS" ! -path "./evidence/build/verify.sh" \
  -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > evidence/build/SHA256SUMS

# 2. Целостность
bash evidence/build/verify.sh

# 3. Числа отчёта
python3 build/recalc-from-package.py . | tail -1

# 4. Итог
printf 'файлов: %s, объём: %s, строк в SHA256SUMS: %s\n' \
  "$(find . -type f | wc -l)" "$(du -sh . | cut -f1)" "$(wc -l < evidence/build/SHA256SUMS)"

# 5. Архив (по желанию): один файл плюс .sha256, проверить хеш на месте назначения
if [ -n "$ARCHIVE" ]; then
  tar czf "$ARCHIVE" -C "$ROOT" .
  sha256sum "$ARCHIVE" > "$ARCHIVE.sha256"
  echo "архив: $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1))"
fi
