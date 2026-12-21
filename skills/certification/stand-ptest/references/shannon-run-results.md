# Результаты полного прогона Shannon 3.7.0 (21.12.2026)

Цель: OWASP Juice Shop 20.5.0 (исходники, http://host.docker.internal:3000), модель deepseek через
корпоративный шлюз, воркспейс `juice-smoke-01`.

## Характеристики прогона

- Длительность: 183 мин 19 с; 13 агентов, 0 пропущено; exit 0; ошибок activity нет.
- Фазы: pre-recon 30m51s, recon 34m19s, vuln-агенты (auth 31m48s, authz 30m12s, ssrf 33m41s,
  injection 43m19s, xss 50m44s), exploit-агенты (auth 45m43s, authz 27m08s, ssrf 21m13s,
  injection 20m07s, xss 37m34s), report 27m52s, reconciliation 8m09s.
- Находок 62: 6 critical, 18 high, 25 medium, 13 low (все заявлены как эксплуатируемые).
  SARIF `results`: 62 (`level`: 24 error, 25 warning, 13 note).

## Где что лежит

- `~/.shannon/workspaces/<имя>/Security-Assessment-Report.{md,pdf,sarif}` — итоговый отчёт
  (PDF 118 стр., 2,16 МБ; MD 281 КБ; SARIF 281 КБ).
- `.shannon/deliverables/` (7,3 МБ): `comprehensive_security_assessment_report.{md,pdf}`,
  `<класс>_analysis_deliverable.md`, `<класс>_exploitation_queue.json`,
  `<класс>_exploit_collector[_renumbered].json`, `<класс>_exploitation_evidence.md`,
  `<класс>_reconciliation_manifest.json`, `<класс>_renumber_map.json`.
- `.shannon/scratchpad/` (2 МБ): скриншоты (в этом прогоне 2 шт.) и временные скрипты.
- `.shannon/agents/*.log`, `workflow.log`, `session.json`.
- Итог по фазам в Terminal: `[PHASE] Completed: ...`, `[AGENT] <name>: Completed (...)`.

## Наблюдения для сертификационной обвязки

- Скриншотов мало (2 на 62 находки) — для п. 5.3 методики доказательства придётся добирать
  из `<класс>_exploitation_evidence.md` (пары запрос/ответ, команды) и делать свои скриншоты
  по PoC из очередей.
- `cost $0.0000` при custom provider без прайсинга — не отражает реальность.
- Juice Shop намеренно уязвим: 62 находки — ожидаемо, это не метрика precision на реальном продукте.
- В логе агентов встречаются `bash failed`/`write failed` (read-only `/repos`, временные команды) —
  это не ошибки пайплайна.
