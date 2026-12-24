#!/bin/bash
# Доступ к стендам по роли (имя подпапки в общей папке со stand_info.txt).
#   stand.sh run <role> '<remote command>'
#   stand.sh put <role> <local file> <remote path>
#   stand.sh get <role> <remote path> <local dir>
#   stand.sh ip  <role>
# Роль 'root' — файл stand_info.txt в корне общей папки.
SHARE=${STAND_CRC_SHARE:-/mnt/hgfs/ubuntu-hermes-shared-folder/stand.crc}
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
