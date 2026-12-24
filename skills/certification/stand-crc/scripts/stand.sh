#!/bin/bash
# Доступ к стендам по роли (имя подпапки в общей папке со stand_info.txt).
#   stand.sh run <role> '<remote command>'
#   stand.sh put <role> <local file> <remote path>
#   stand.sh get <role> <remote path> <local dir>
#   stand.sh ip  <role>
# Роль 'root' — файл stand_info.txt в корне общей папки.
# SHARE: $STAND_CRC_SHARE, иначе первый /mnt/hgfs/*/stand.crc (имя шары на разных ВМ своё)
SHARE=${STAND_CRC_SHARE:-}
if [ -z "$SHARE" ]; then
  for d in /mnt/hgfs/*/stand.crc; do [ -d "$d" ] && SHARE="$d" && break; done
fi
if [ -z "$SHARE" ]; then
  echo "stand.sh: каталог stand.crc на шаре не найден (/mnt/hgfs/*/stand.crc); задайте STAND_CRC_SHARE=<путь>" >&2
  exit 2
fi
info() { if [ "$1" = root ]; then echo "$SHARE/stand_info.txt"; else echo "$SHARE/$1/stand_info.txt"; fi; }
ip() { awk 'tolower($1)~/^ip:/{print $2}' "$(info "$1")" | tr -d ' \r\n'; }
pw() { awk -F'root/' '/ssh access/{print $2}' "$(info "$1")" | tr -d ' \r\n'; }
act=$1; role=$2; shift 2
case "$act" in
  run) SSHPASS="$(pw "$role")" exec sshpass -e ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 "root@$(ip "$role")" "$@" ;;
  put) SSHPASS="$(pw "$role")" exec sshpass -e scp -o StrictHostKeyChecking=accept-new "$1" "root@$(ip "$role"):$2" ;;
  get) SSHPASS="$(pw "$role")" exec sshpass -e scp -o StrictHostKeyChecking=accept-new "root@$(ip "$role"):$1" "$2" ;;
  ip)  ip "$role" ;;
  *) echo "usage: stand.sh run|put|get|ip <role> ..." >&2; exit 2 ;;
esac
