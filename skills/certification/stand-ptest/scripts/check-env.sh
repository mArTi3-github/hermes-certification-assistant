#!/usr/bin/env bash
# Проверка предпосылок для развёртывания Shannon на текущей ВМ.
# Ничего не меняет; --install доустанавливает только docker.io и docker-compose-v2 (через sudo).
set -u

INSTALL=0
[ "${1:-}" = "--install" ] && INSTALL=1

ok=0
fail=0
note() { printf '  %s %s\n' "$1" "$2"; }
pass() { printf '[ ok ] %s\n' "$*"; ok=$((ok + 1)); }
bad()  { printf '[ !! ] %s\n' "$*"; fail=$((fail + 1)); }

echo "== ВМ: ресурсы =="
cpus=$(nproc 2>/dev/null || echo 0)
mem_avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
mem_total_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
disk_path=/var/lib/docker
[ -d "$disk_path" ] || disk_path=/
disk_avail_gb=$(df -BG --output=avail "$disk_path" 2>/dev/null | tail -1 | tr -dc '0-9')
[ -n "$disk_avail_gb" ] || disk_avail_gb=0
note "CPU:" "$cpus vCPU"
note "ОЗУ:" "$((mem_total_mb / 1024)) GiB всего, доступно $((mem_avail_mb / 1024)) GiB"
note "Диск:" "свободно ${disk_avail_gb} GB на $(df --output=target "$disk_path" 2>/dev/null | tail -1)"
if [ "$cpus" -ge 2 ] && [ "$mem_avail_mb" -ge 3072 ] && [ "$disk_avail_gb" -ge 15 ]; then
  pass "ресурсов достаточно (нужно ≥2 vCPU, ≥3 GiB доступной ОЗУ, ≥15 GB свободно под образ 3,6 ГБ и воркспейсы)"
else
  bad "мало ресурсов: ориентир ≥2 vCPU, ≥3 GiB доступной ОЗУ, ≥15 GB свободно (образ воркера ~3,6 ГБ, воркер в работе ~0,7 ГиБ ОЗУ)"
fi

echo "== Docker =="
if command -v docker >/dev/null 2>&1; then
  pass "docker $(docker --version 2>/dev/null | sed 's/^Docker version //; s/,.*//')"
  if docker info >/dev/null 2>&1; then
    pass "демон docker доступен (драйвер: $(docker info --format '{{.Driver}}' 2>/dev/null))"
  else
    bad "docker не отвечает (нет прав? проверьте группу docker / 'sudo systemctl start docker')"
  fi
  if docker compose version >/dev/null 2>&1; then
    pass "docker compose $(docker compose version --short 2>/dev/null || docker compose version)"
  else
    bad "плагин 'docker compose' отсутствует — нужен для Temporal-контейнера Shannon (apt: docker-compose-v2)"
  fi
else
  bad "docker не установлен"
fi
if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
  pass "пользователь $(id -un) в группе docker"
else
  bad "пользователь $(id -un) не в группе docker (каждый docker-вызов пойдёт через sudo; войти заново после usermod -aG docker)"
fi
if [ "$INSTALL" = 1 ] && command -v apt-get >/dev/null 2>&1; then
  if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "  установка docker.io и docker-compose-v2 через apt (нужен sudo)…"
    sudo apt-get update -qq && sudo apt-get install -y docker.io docker-compose-v2 || true
  fi
fi

echo "== Node.js / npx =="
if command -v node >/dev/null 2>&1; then
  node_major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
  node_ver=$(node --version 2>/dev/null)
  if [ "${node_major:-0}" -ge 22 ]; then
    pass "node $node_ver"
  else
    bad "node $node_ver — Shannon требует Node.js 22+ (рекомендуется установка из NodeSource или nvm)"
  fi
else
  bad "node не установлен (нужен Node.js 22+)"
fi
if command -v npx >/dev/null 2>&1; then
  pass "npx $(npx --version 2>/dev/null)"
else
  bad "npx не найден (ставится вместе с npm/Node.js)"
fi

echo "== Сеть =="
hub_code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' https://registry-1.docker.io/v2/ 2>/dev/null || echo 000)
if [ "$hub_code" = "401" ] || [ "$hub_code" = "200" ]; then
  pass "Docker Hub доступен (HTTP $hub_code)"
else
  bad "Docker Hub недоступен (HTTP $hub_code): для закрытого сегмента подготовьте образ через docker save/load"
fi
if [ -d /usr/local/share/ca-certificates ] && find /usr/local/share/ca-certificates -maxdepth 1 -name '*.crt' | grep -q .; then
  n=$(find /usr/local/share/ca-certificates -maxdepth 1 -name '*.crt' | wc -l)
  note "CA:" "в /usr/local/share/ca-certificates ${n} шт. — если LLM-шлюз использует корпоративный CA, нужен build-ca-image.sh"
else
  note "CA:" "дополнительных корпоративных сертификатов в /usr/local/share/ca-certificates нет"
fi

echo
echo "Итог: проверок пройдено $ok, проблем $fail"
if [ "$fail" -gt 0 ]; then
  echo "Исправление: sudo apt-get install -y docker.io docker-compose-v2; Node.js 22+ — из NodeSource/nvm;"
  echo "пользователя в группу docker: sudo usermod -aG docker \"$USER\" (затем перелогин)."
  exit 1
fi
exit 0
