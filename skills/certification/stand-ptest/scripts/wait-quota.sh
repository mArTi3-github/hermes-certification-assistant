#!/usr/bin/env bash
# Ждёт сброса квоты LLM-шлюза, затем запускает команду — обычно авторезюм прогона Shannon
# после падения агентов по 429 (Token limit exceeded … N tokens per M hours).
#
# Проба — chat/completions той же моделью с промптом размером в первый вызов агента
# (~15–20k токенов текста): в остатке катящегося окна пинг на ~10 токенов проходит и даёт
# ложный 200 — прогон стартует и падает на первых секундах. При 200 такая проба расходует
# ~17k токенов — ничтожно против окна в миллионы. Из тела 429 скрипт берёт заявленное время
# до сброса ("... Please try again in N seconds") и спит до него (+30 с), а не по фиксированному
# интервалу; если текст распознать не удалось — падает на -i. Ключ шлюза скрипт не ищет —
# он должен быть уже в окружении в SHANNON_AI_API_KEY (тот же способ, что и у shannon-run.sh:
# ключ извлекает вызывающий).
#
#   SHANNON_AI_MODEL=<provider>:<id> SHANNON_AI_API_KEY=<ключ> \
#     scripts/wait-quota.sh [-i 600] [-t 28800] [-m ./models.json] [-g 600] -- <команда>
#     -i  интервал проб, сек (по умолчанию 600)
#     -t  максимальное ожидание, сек (по умолчанию 28800 = 8 ч)
#     -m  models.json (baseUrl провайдера; по умолчанию ./models.json)
#     -g  запас после первой пробы 200, сек (по умолчанию 0). Окно катящееся: пинг ~10
#         токенов проходит в остатке окна, а реальный промпт агента (~20k токенов) — нет,
#         прогон стартует и падает на первой же минуте. С запасом скрипт после первой
#         пробы 200 ждёт -g секунд и пробует снова — стартует только после второй 200.
#
# Пример (авторезюм после сброса окна; ключ — из env-файла Hermes по имени переменной):
#   K=$(sed -n -E 's/^HERMES_PROVIDER_..._API_KEY=["\']?([^"\'[:space:]]+).*/\1/p' <env-файл> | head -1)
#   SHANNON_AI_MODEL=ptgate:deepseek SHANNON_AI_API_KEY="$K" scripts/wait-quota.sh -- \
#     ./shannon-run.sh start -u <URL> -r <src> -c ./config.yaml \
#       --models-config ./models.json -w <имя> --follow > <имя>-resume1.log 2>&1
set -uo pipefail

INTERVAL=600; MAXWAIT=28800; MARGIN=0
MODELS_JSON=./models.json
while getopts "i:t:m:g:" o; do
  case $o in
    i) INTERVAL=$OPTARG ;;
    t) MAXWAIT=$OPTARG ;;
    m) MODELS_JSON=$OPTARG ;;
    g) MARGIN=$OPTARG ;;
    *) sed -n '4,25p' "$0" >&2; exit 2 ;;
  esac
done
shift $((OPTIND-1))
[ "${1:-}" = "--" ] && shift
if [ $# -eq 0 ]; then sed -n '4,21p' "$0" >&2; exit 2; fi
if [ -z "${SHANNON_AI_MODEL:-}" ]; then echo "не задан SHANNON_AI_MODEL=<provider>:<id>" >&2; exit 2; fi
if [ -z "${SHANNON_AI_API_KEY:-}" ]; then echo "не задан SHANNON_AI_API_KEY (см. шапку скрипта)" >&2; exit 2; fi

PROV=${SHANNON_AI_MODEL%%:*}; MODEL=${SHANNON_AI_MODEL##*:}
BASE_URL=$(jq -r --arg p "$PROV" '.providers[$p].baseUrl // empty' "$MODELS_JSON" 2>/dev/null)
if [ -z "$BASE_URL" ]; then echo "не найден baseUrl провайдера '$PROV' в $MODELS_JSON" >&2; exit 2; fi

BODY="${TMPDIR:-/tmp}/wait-quota-probe.json"
# ~2500 повторов 6 слов ≈ 17k токенов — размер первого вызова агента Shannon
PROMPT=$(printf 'lorem ipsum dolor sit amet %.0s' $(seq 1 2500))
probe() {
  local payload
  payload=$(jq -nc --arg m "$MODEL" --arg p "$PROMPT" '{model:$m,messages:[{role:"user",content:$p}],max_tokens:5}')
  curl -s -m 60 -o "$BODY" -w '%{http_code}' "$BASE_URL/chat/completions" \
    -H "Content-Type: application/json" -H "Authorization: Bearer $SHANNON_AI_API_KEY" \
    -d "$payload"
}

# Секунды до сброса окна из тела 429, либо пусто.
reset_in() {
  grep -oE 'try again in [0-9]+ seconds?' "$BODY" 2>/dev/null | grep -oE '[0-9]+' | head -1
}

start=$(date +%s); i=0
while :; do
  code=$(probe); i=$((i+1))
  echo "$(date -Is) probe#$i -> $code"
  if [ "$code" = "200" ] && [ "${MARGIN:-0}" -gt 0 ]; then
    echo "200, жду запас ${MARGIN}s и перепроверяю"
    sleep "$MARGIN"
    code=$(probe); i=$((i+1)); echo "$(date -Is) probe#$i -> $code"
  fi
  [ "$code" = "200" ] && break
  if [ "$MAXWAIT" -gt 0 ] && [ $(( $(date +%s) - start )) -ge "$MAXWAIT" ]; then
    echo "превышено время ожидания ${MAXWAIT}s, квота не освободилась" >&2; exit 3
  fi
  if [ "$code" = "429" ] && till=$(reset_in) && [ -n "${till:-}" ] && [ "$till" -gt 0 ]; then
    # провайдер сам назвал время до сброса — спим до него (+30 c), без пустых проб
    echo "429: сброс окна через ${till}s — следующая проба через $((till + 30))s"
    sleep "$((till + 30))"
  else
    sleep "$INTERVAL"
  fi
done
echo "$(date -Is) квота доступна, запускаю: $*"
exec "$@"
