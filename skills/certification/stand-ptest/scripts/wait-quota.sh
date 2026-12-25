#!/usr/bin/env bash
# Ждёт сброса квоты LLM-шлюза, затем запускает команду — обычно авторезюм прогона Shannon
# после падения агентов по 429 (Token limit exceeded … N tokens per M hours).
#
# Проба — минимальный chat/completions (~5 токенов) той же моделью, что и прогон: Shannon
# в error.log помечает такую ошибку как context_limit и текст не печатает, состояние квоты
# узнаётся только прямой пробой. Ключ шлюза скрипт не ищет — он должен быть уже в окружении
# в SHANNON_AI_API_KEY (тот же способ, что и у shannon-run.sh: ключ извлекает вызывающий).
#
#   SHANNON_AI_MODEL=<provider>:<id> SHANNON_AI_API_KEY=<ключ> \
#     scripts/wait-quota.sh [-i 600] [-t 28800] [-m ./models.json] -- <команда>
#     -i  интервал проб, сек (по умолчанию 600)
#     -t  максимальное ожидание, сек (по умолчанию 28800 = 8 ч)
#     -m  models.json (baseUrl провайдера; по умолчанию ./models.json)
#
# Пример (авторезюм после сброса окна; ключ — из env-файла Hermes по имени переменной):
#   K=$(sed -n -E 's/^HERMES_PROVIDER_..._API_KEY=["\']?([^"\'[:space:]]+).*/\1/p' <env-файл> | head -1)
#   SHANNON_AI_MODEL=ptgate:deepseek SHANNON_AI_API_KEY="$K" scripts/wait-quota.sh -- \
#     ./shannon-run.sh start -u <URL> -r <src> -c ./config.yaml \
#       --models-config ./models.json -w <имя> --follow > <имя>-resume1.log 2>&1
set -uo pipefail

INTERVAL=600; MAXWAIT=28800
MODELS_JSON=./models.json
while getopts "i:t:m:" o; do
  case $o in
    i) INTERVAL=$OPTARG ;;
    t) MAXWAIT=$OPTARG ;;
    m) MODELS_JSON=$OPTARG ;;
    *) sed -n '4,21p' "$0" >&2; exit 2 ;;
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

probe() {
  curl -s -m 30 -o /dev/null -w '%{http_code}' "$BASE_URL/chat/completions" \
    -H "Content-Type: application/json" -H "Authorization: Bearer $SHANNON_AI_API_KEY" \
    -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"ping\"}],\"max_tokens\":5}"
}

start=$(date +%s); i=0
while :; do
  code=$(probe); i=$((i+1))
  echo "$(date -Is) probe#$i -> $code"
  [ "$code" = "200" ] && break
  if [ "$MAXWAIT" -gt 0 ] && [ $(( $(date +%s) - start )) -ge "$MAXWAIT" ]; then
    echo "превышено время ожидания ${MAXWAIT}s, квота не освободилась" >&2; exit 3
  fi
  sleep "$INTERVAL"
done
echo "$(date -Is) квота доступна, запускаю: $*"
exec "$@"
