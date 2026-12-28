---
name: hermes-agent-notes
description: "Дополнения к hermes-agent: контекст, доступ, секреты."
version: 1.6.1
metadata:
  hermes:
    tags: [hermes, context, compression, remote-access, profiles, team]
    category: service
    related_skills: [hermes-agent, profile-contribution]
---

# Дополнения к штатному скиллу `hermes-agent`

Базовый скилл `hermes-agent` — **штатный, его нельзя править**: любая правка каталога
отвязывает его от апстрима (`~ hermes-agent (user-modified, skipping)`), и обновления
Hermes перестают приезжать. Всё, чего нет в стоковой версии, живёт здесь.

## Когда применять

Когда вопрос про сам Hermes выходит за рамки стокового `hermes-agent`: размер контекста и
компакция, доступ к бэкенду с другой машины, раздача скиллов команде, и где в этой рабочей
среде физически лежат файлы, которые человек называет «на рабочем столе».

## Что внутри

| Тема | Файл |
|---|---|
| Когда начинать новую сессию, что переживает компакцию, реальный размер сессии на диске | `references/context-and-compression.md` |
| Как дотянуться до бэкенда с другой машины, выбор поверхности (CLI, desktop, gateway); Webapp на LAN за паролем, какой home его реально включает, и что именно отбирает plain HTTP (secure context) | `references/surfaces-and-remote-desktop.md` |
| Раздача Hermes и скиллов коллегам, дистрибутивы профилей, несколько пользователей на одном хосте | `references/team-and-profile-sharing.md` |
| «Файл на рабочем столе», а в госте пусто: общие папки VMware, корзина, списки последних файлов | `references/host-files-and-shares.md` |
| Долгоживущие скиллы: что куратор видит, защита от архивации отсутствием маркера `created_by` (не пином), где хранить правило, проверка; там же — где посмотреть состав библиотеки (CLI, дашборд, файлы) | `references/skill-lifecycle-and-curator.md` + `scripts/verify_skill_pins.py` |
| Кастомный/корпоративный провайдер: `providers.<id>` против `model.aliases`, ключ в `.env`, где он появляется в настройках клиента, проверка без UI, семантика переключения модели | `references/custom-provider-wiring.md` |
| Сторонний секрет (Confluence-токен и т. п.): профильный `.env` против настроек Desktop (Keys → Custom), Vault — не для env-переменных, почему `terminal`/`execute_code` не видят `.env` и как выдать имя через `terminal.env_passthrough` / `required_environment_variables` | `references/secrets-env-and-passthrough.md` |
| Прерванный ход: почему внизу ленты остаётся фраза-намерение, как отличить артефакт вёрстки от реально незавершённой работы | `references/interrupted-turn-display.md` |
| Подключение удалённого MCP-сервера (Confluence): чужой JSON → `mcp_servers`, `${env:VAR}` против `{env:VAR}`, `timeout` в секундах, проверка токена вызовом, `/reload mcp` для живой сессии, шумный warning про literal placeholder | `references/mcp-remote-server-setup.md` |
| Таймауты карточек: вопросы (`agent.clarify_timeout`) против подтверждений команд (`approvals.timeout`); что значит `0` у каждого, где это в Desktop, распознавание по симптому; автономные ходы после фоновой делегации и запуск скриптов без inline-кода | `references/clarify-and-approval-timeouts.md` |

## Правила

1. Сначала загрузить стоковый `hermes-agent` — он описывает установленную версию и обновляется
   вместе с Hermes. Эти заметки его дополняют, а не заменяют.
2. Расхождение с апстримом проверять так: `hermes skills list-modified`,
   `hermes skills diff hermes-agent`. Если стоковая версия начала противоречить фактам на
   стенде — обновить Hermes (`hermes update`), а не править скилл.
3. Появилось что-то, чего нет в стоке → новый файл в `references/` **здесь**, а не в
   `hermes-agent`.
4. Долгоживучесть скиллов задаётся отсутствием маркера курирования, а не пином: скилл, приехавший
   из репозитория, не имеет `created_by: agent`, в `curated_report()` не входит, и куратор его не
   видит — не запускать `hermes curator adopt` (ни по одному, ни `--all-unmanaged`), иначе скилл
   начнёт стареть по общим срокам, а обратной команды нет. Пин — рычаг для скилла, созданного
   фоновой ревизией; неуправляемому он не нужен и втягивает его в список кандидатов. Подробности —
   `references/skill-lifecycle-and-curator.md`. Правило, которое должно пережить работу куратора,
   пишется в `SOUL.md` профиля, а не в скилл.
5. Пункт в настройках Desktop не доказывает, какой ключ он правит: сверять по
   `hermes config get` и исходникам клиента (`apps/desktop/src/app/settings/constants.ts` — состав
   вкладок). «Тайм-аут подтверждения» в разделе «Безопасность» — это   `approvals.timeout`
   (подтверждения команд), а не таймаут вопросов; `0` там — мгновенное истечение, а не «без
   таймаута». Разбор двух ключей — `references/clarify-and-approval-timeouts.md`.
6. Секрет, который должен читать `terminal` или `execute_code`, недостаточно положить в `.env`:
   дочерние процессы чистятся от секретов, а сам `.env` в `os.environ` бэкенда не выгружается.
   Имя переменной нужно разрешить (`terminal.env_passthrough` или `required_environment_variables`
   скилла). Значение токена в чат и в логи не выводить — только `grep -c` и `test -n "$VAR"`.
   Подробности — `references/secrets-env-and-passthrough.md`.
7. **Переписывание существующего файла начинается с `read_file`.** `write_file` поверх файла
   отказывает (`stale_write_blocked`), пока содержимое не прочитано в этой же задаче: `skill_view`
   и создание файла через `skill_manage` чтением не считаются. Поэтому: переписать скилл целиком —
   сначала `read_file` (все страницы; при `truncated: true` — дальше с `offset`), потом `write_file`;
   точечная правка на несколько строк — `patch`, ему предварительное чтение не нужно.
