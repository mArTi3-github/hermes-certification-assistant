#!/usr/bin/env bash
# Собирает локальный образ Shannon с корпоративными CA внутри (нужно, если LLM-шлюз
# или цель используют TLS-сертификат корпоративного УЦ, которого нет в образе воркера).
#
# Почему docker commit, а не docker build: на образе ~3,6 ГБ legacy builder без buildx
# зависает на COPY; commit из контейнера занимает ~1,5 минуты и сохраняет метаданные образа.
# ВАЖНО: контейнер для commit запускается БЕЗ --entrypoint — commit наследует конфиг
# контейнера, и подмена entrypoint на sleep сломает воркер ("sleep: invalid number 'node'").
set -euo pipefail

IMAGE="${PTEST_IMAGE:-keygraph/shannon:3.7.0}"
UPSTREAM="${IMAGE}-upstream"
CERTS_DIR="${PTEST_CERTS_DIR:-/usr/local/share/ca-certificates}"
CHECK_URL="${PTEST_CA_CHECK_URL:-}"
SLEEP_SEC="${PTEST_COMMIT_SLEEP:-1800}"

while [ $# -gt 0 ]; do
  case "$1" in
    --image) IMAGE="$2"; UPSTREAM="${IMAGE}-upstream"; shift 2 ;;
    --certs-dir) CERTS_DIR="$2"; shift 2 ;;
    --check-url) CHECK_URL="$2"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
done

command -v docker >/dev/null || { echo "docker не установлен" >&2; exit 1; }
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "образ $IMAGE не найден: docker pull $IMAGE" >&2
  exit 1
fi

# Уже пропатчен (Entrypoint на месте, CA и NODE_EXTRA_CA_CERTS присутствуют)? — выходим.
ep=$(docker image inspect "$IMAGE" --format '{{json .Config.Entrypoint}}')
cmd=$(docker image inspect "$IMAGE" --format '{{json .Config.Cmd}}')
env_has=$(docker image inspect "$IMAGE" --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -c '^NODE_EXTRA_CA_CERTS=' || true)
if [ "$ep" = '["/app/entrypoint.sh"]' ] && [ "$cmd" = '["node","apps/worker/dist/temporal/worker.js"]' ] \
   && [ "$env_has" -gt 0 ]; then
  echo "образ $IMAGE уже содержит расширенный CA-бандл и корректный Entrypoint — пересборка не требуется"
  exit 0
fi

# Исходный (немодифицированный) образ сохраняем под тегом -upstream, если его нет.
if ! docker image inspect "$UPSTREAM" >/dev/null 2>&1; then
  docker tag "$IMAGE" "$UPSTREAM"
  echo "сохранён исходный образ: $UPSTREAM"
fi

mapfile -t certs < <(find "$CERTS_DIR" -maxdepth 1 -name '*.crt' 2>/dev/null | sort)
if [ "${#certs[@]}" -eq 0 ]; then
  echo "в $CERTS_DIR нет .crt-сертификатов; укажите --certs-dir" >&2
  exit 1
fi

CID=$(docker run -d --name "shannon-ca-build-$$" "$UPSTREAM" sleep "$SLEEP_SEC")
cleanup() { docker rm -f "$CID" >/dev/null 2>&1 || true; }
trap cleanup EXIT

for f in "${certs[@]}"; do
  docker cp "$f" "$CID:/usr/local/share/ca-certificates/$(basename "$f")"
done
docker exec -u 0 "$CID" update-ca-certificates >/dev/null 2>&1 || true

if [ -n "$CHECK_URL" ]; then
  echo "проверка TLS до $CHECK_URL из контейнера:"
  if ! docker exec "$CID" node -e "fetch(process.argv[1]).then(r=>{console.log('  node -> HTTP',r.status); if(!r.ok)process.exit(1)}).catch(e=>{console.error('  node -> ОШИБКА:',e.message); process.exit(1)})" "$CHECK_URL"; then
    echo "TLS до $CHECK_URL из контейнера не прошёл — образ не пересобираю" >&2
    exit 1
  fi
fi

echo "commit образа $IMAGE (ожидание ~1–2 мин)…"
docker commit \
  --change 'ENV NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt' \
  --change 'CMD ["node","apps/worker/dist/temporal/worker.js"]' \
  "$CID" "$IMAGE" >/dev/null

ep=$(docker image inspect "$IMAGE" --format '{{json .Config.Entrypoint}}')
cmd=$(docker image inspect "$IMAGE" --format '{{json .Config.Cmd}}')
proto=$(docker image inspect "$IMAGE" --format '{{index .Config.Labels "shannon.worker-protocol"}}')
echo "готово: $IMAGE  Entrypoint=$ep Cmd=$cmd label(worker-protocol)=$proto"
if [ "$ep" != '["/app/entrypoint.sh"]' ]; then
  echo "ВНИМАНИЕ: Entrypoint образа не равен /app/entrypoint.sh — воркер не запустится. Верните $UPSTREAM в $IMAGE и повторите." >&2
  exit 1
fi
