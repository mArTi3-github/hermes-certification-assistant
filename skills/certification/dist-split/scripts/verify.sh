#!/bin/bash
# Проверка целостности пересобранного дистрибутива и вынесенных файлов.
set -u
BASE="/mnt/hgfs/ubuntu-hermes/siem 28.0"
A="$BASE/pt_MP10-Application_distro_28.0.49603.49603.tar"
STAGE=/home/administrator/work/mpx-parse/stage
OUT=/home/administrator/work/mpx-parse/verify.txt
: > "$OUT"

echo "== 1. gzip -t по всем .tar.gz членам нового архива" | tee -a "$OUT"
fail=0; n=0
while IFS= read -r m; do
  n=$((n+1))
  if ! tar -xOf "$A" "$m" 2>/dev/null | gzip -t 2>>"$OUT"; then
    echo "FAIL: $m" | tee -a "$OUT"; fail=$((fail+1))
  fi
done < <(tar -tf "$A" | grep -E '\.tar\.gz$')
echo "проверено .tar.gz: $n, ошибок: $fail" | tee -a "$OUT"

echo "== 2. unzip -t по .zip членам" | tee -a "$OUT"
TMPD=$(mktemp -d /home/administrator/work/mpx-parse/unziptest.XXXX)
while IFS= read -r m; do
  tar -xf "$A" -C "$TMPD" "$m" 2>/dev/null
  if unzip -tq "$TMPD/$m" >/dev/null 2>&1; then echo "OK: $m" | tee -a "$OUT"
  else echo "FAIL: $m" | tee -a "$OUT"; fi
  rm -f "$TMPD/$m"
done < <(tar -tf "$A" | grep -E '\.zip$')
rm -rf "$TMPD"

echo "== 3. Сверка вынесенных виндовых файлов с исходными контейнерами" | tee -a "$OUT"
cmp_stream() { # $1 контейнер, $2 путь внутри, $3 файл на шаре
  a=$(tar -xOzf "$1" "$2" 2>/dev/null | sha256sum | cut -d' ' -f1)
  b=$(sha256sum "$3" | cut -d' ' -f1)
  if [ "$a" = "$b" ]; then echo "OK   $(basename "$3")" | tee -a "$OUT"
  else echo "FAIL $(basename "$3") ($a != $b)" | tee -a "$OUT"; fi
}
W="$BASE/windows"
cmp_stream "$STAGE/MP10-Application_28.0.49603/pt_agent-windows_28.0.49603.tar.gz" "pt_agent-windows_28.0.49603/MPXAgentSetup_28.0.49603.exe" "$W/MP10-Application_28.0.49603/pt_agent-windows_28.0.49603/MPXAgentSetup_28.0.49603.exe"
cmp_stream "$STAGE/MP10-Application_28.0.49603/pt_agent-gen2-windows.28.0.1.636.tar.gz" "AgentGen2Setup.28.0.1.636.exe" "$W/MP10-Application_28.0.49603/pt_agent-gen2-windows.28.0.1.636/AgentGen2Setup.28.0.1.636.exe"
cmp_stream "$STAGE/MP10-Application_28.0.49603/pt_siemserver-windows_28.0.49603.tar.gz" "pt_siemserver-windows_28.0.49603/MPXSiemSetup_28.0.49603.exe" "$W/MP10-Application_28.0.49603/pt_siemserver-windows_28.0.49603/MPXSiemSetup_28.0.49603.exe"

echo "== 4. Число файлов в распакованных SDK" | tee -a "$OUT"
for d in "Siem-Application_100.2.6199/packages/evt-sdk.1.1.2826-windows" \
         "Siem-Application_100.2.6199/packages/PTSIEMSDK_GUI.5.2.1.1449" \
         "MP10-Application_28.0.49603/packages/AuditExtensionSDK.0.1.98"; do
  echo "  $(find "$W/$d" -type f | wc -l) файлов / $(du -sb "$W/$d" | cut -f1) Б — $d" | tee -a "$OUT"
done

echo "== 5. Объём и число PDF в документации" | tee -a "$OUT"
echo "  $(find "$BASE/pt_documentation_28.0.49603" -name '*.pdf' | wc -l) PDF, $(du -sh "$BASE/pt_documentation_28.0.49603" | cut -f1)" | tee -a "$OUT"
echo VERIFY_DONE | tee -a "$OUT"
