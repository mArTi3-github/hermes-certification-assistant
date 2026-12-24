#!/usr/bin/env bash
# Проставляет ignoreHTTPSErrors=true в cli.config.json воркспейса Shannon (для целей,
# сертификату которых не доверяет Chromium воркера: самоподписанный или корпоративный УЦ). Файл создаёт сам Shannon через ~20–40 с после старта;
# каталог воркспейса перекрывает /repos/<цель>/.playwright bind-mount'ом,
# поэтому правка именно здесь, а не в исходниках.
#
#   scripts/inject-tls-config.sh <имя-workspace> [таймаут-ожидания-сек, по умолчанию 120]
set -euo pipefail

WS="${1:?имя workspace}"
WAIT="${2:-120}"
F="$HOME/.shannon/workspaces/$WS/.shannon/.playwright/cli.config.json"

for _ in $(seq 1 "$WAIT"); do
  [ -f "$F" ] && break
  sleep 1
done
if [ ! -f "$F" ]; then
  echo "cliconfig не найден за ${WAIT}s: $F (скан ещё не стартовал?)" >&2
  exit 2
fi

/usr/bin/python3 - "$F" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
co = d.setdefault("browser", {}).setdefault("contextOptions", {})
if co.get("ignoreHTTPSErrors") is True:
    print("ignoreHTTPSErrors уже true:", p)
else:
    co["ignoreHTTPSErrors"] = True
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=2, ensure_ascii=False)
    print("ignoreHTTPSErrors: true добавлен:", p)
PY
