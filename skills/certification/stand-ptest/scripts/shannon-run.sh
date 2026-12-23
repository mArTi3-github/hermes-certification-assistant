#!/usr/bin/env bash
# Обёртка запуска Shannon в npx-режиме:
#   - берёт API-ключ из env-файла Hermes (.env) по имени переменной, не печатая его;
#   - фиксирует версию CLI (иначе @latest может принести предрелиз);
#   - задаёт SHANNON_AI_MODEL и отключает проброс /etc/hosts (SHANNON_FORWARD_HOSTS=false).
#
# Примеры:
#   PTEST_API_KEY_VAR=DEEPSEEK_API_KEY SHANNON_AI_MODEL=gw:deepseek \
#     ./shannon-run.sh start -u http://host.docker.internal:3000 -r ./src \
#       -c ./config.yaml --models-config ./models.json -w smoke-01 --follow
#   ./shannon-run.sh status            # чек-лист фаз активного скана
#   ./shannon-run.sh logs --list-agents
set -euo pipefail

SHANNON_VERSION="${SHANNON_VERSION:-3.7.0}"
ENV_FILE="${PTEST_ENV_FILE:-$HOME/.hermes/.env}"
KEY_VAR="${PTEST_API_KEY_VAR:-DEEPSEEK_API_KEY}"
CMD="${1:-}"

if [ -z "$CMD" ] || [ "$CMD" = "-h" ] || [ "$CMD" = "--help" ] || [ "$CMD" = "help" ]; then
  echo "использование: SHANNON_AI_MODEL=<provider>:<model> $0 <команда shannon> [опции]"
  echo "  версия CLI: SHANNON_VERSION=${SHANNON_VERSION}"
  echo "  ключ: SHANNON_AI_API_KEY (если не задан — берётся из $ENV_FILE, переменная $KEY_VAR)"
  echo "  env-файл: PTEST_ENV_FILE, имя переменной ключа: PTEST_API_KEY_VAR"
  exit 0
fi

# Команды наблюдения/остановки не требуют ни ключа, ни модели.
case "$CMD" in
  version|reset|stop|status|logs|list) NEEDS_RUN=0 ;;
  *) NEEDS_RUN=1 ;;
esac

if [ "$NEEDS_RUN" = 1 ] && [ -z "${SHANNON_AI_API_KEY:-}" ]; then
  if [ -f "$ENV_FILE" ]; then
    SHANNON_AI_API_KEY=$(
      sed -n -E "s/^(export[[:space:]]+)?${KEY_VAR}=[\"']?(.*)[\"']?[[:space:]]*$/\2/p" "$ENV_FILE" | head -1
    )
  fi
  if [ -z "${SHANNON_AI_API_KEY:-}" ]; then
    echo "не задан ключ: установите SHANNON_AI_API_KEY или переменную $KEY_VAR в $ENV_FILE" >&2
    exit 2
  fi
  export SHANNON_AI_API_KEY
fi

if [ "$NEEDS_RUN" = 1 ] && [ -z "${SHANNON_AI_MODEL:-}" ]; then
  echo "не задан SHANNON_AI_MODEL (одна модель на весь прогон, формат <provider>:<id>, напр. gw:deepseek)" >&2
  exit 2
fi
export SHANNON_AI_MODEL="${SHANNON_AI_MODEL:-}"
export SHANNON_FORWARD_HOSTS="${SHANNON_FORWARD_HOSTS:-false}"

exec npx --yes "@keygraph/shannon@${SHANNON_VERSION}" "$@"
