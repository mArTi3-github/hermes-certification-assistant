# Подключение удалённого MCP-сервера (корпоративный Confluence) к профилю

## Что не совпадает с «чужим» JSON

Присланный конфиг вида
`{"mcp":{"servers":{...{"type":"remote","url":...,"headers":{"x-...":"{env:WIKI_TOKEN}"},"timeout":{"startup":30000,"catalog":60000,"execution":300000}}}}`
— это формат другого клиента. В Hermes он не импортируется как есть:

- ключ — `mcp_servers.<имя>`, а не `mcp.servers`;
- подстановка переменной — `${env:VAR}`, со знаком `$`. `{env:VAR}` без `$` не раскроется
  (`_ENV_VAR_PATTERN = r"\$\{([^}]+)\}"`);
- `type: remote` и `oauth: false` не нужны (достаточно `url`);
- `timeout` — целое число секунд на вызов, а не объект: `execution: 300000` → `timeout: 300`;
  `startup: 30000` → `connect_timeout: 30` (ключ устаревающий, по умолчанию 60 с).

Рабочая запись:

```bash
P=<profile>
hermes -p $P config set mcp_servers.<name>.url 'https://host/mcp'
hermes -p $P config set mcp_servers.<name>.headers.x-mcp-wiki-token '${env:WIKI_TOKEN}'
hermes -p $P config set mcp_servers.<name>.timeout 300
```

Токен — строкой `WIKI_TOKEN=...` в `hermes -p $P config env-path` (600), не в config.yaml.
Обязательно проверять, что в файл попала ровно одна строка без `export`/кавычек.

## Проверка

1. `hermes -p $P mcp test <name>` — «Connected» + список инструментов. Это проверяет
   транспорт, но НЕ авторизацию: сервер может отдавать `tools/list` и без токена,
   а поиск при этом возвращает пустоту («Nothing found»).
2. Реальный вызов с токеном — одноразовый скрипт на python из venv Hermes
   (`~/.hermes/installs/*/environments/*/venv/bin/python`):
   `from mcp.client.streamable_http import streamable_http_client, create_mcp_http_client`
   (функции `streamablehttp_client` в свежем SDK уже нет), `create_mcp_http_client(headers={...})`,
   `ClientSession(streams[0], streams[1])`, поля `server_info`, `input_schema`, `is_error`.
3. End-to-end через Hermes: `hermes -p $P chat -q "Вызови mcp-инструмент <...> search ..." --max-turns 4`.
   Имена инструментов: `mcp__<server>__<tool>` (дефисы → подчёркивания).

## Раздать подключение коллегам (дистрибутив профиля)

Скилл-инструкция уезжает обновлением профиля, а само подключение — нет:

- `mcp_servers` живёт в `config.yaml`. `hermes profile update` конфиг получателя сохраняет
  (`preserve_config`, `force_config=False` в `hermes_cli/profile_distribution.py`), а
  `sync.sh` копирует `config.yaml` только с `--config`. Блок из репозитория до коллег не
  доедет — и это правильно.
- Ради сервера `config.yaml` в репозиторий не кладут: там лежит устаревший шаблон (другая
  `_config_version`, свой `model.default`/провайдер/base_url) — на свежей установке он даст
  коллеге неверную модель, а на обновлении не применится вовсе. `config.yaml` в PR — строка
  «не на отправку» (`profile-contribution`).
- Подключение доставляют инструкцией: раздел «Если MCP ещё не настроен» в скилле-потребителе
  (так сделано в `confluence-wiki`) плюс короткая новость или `docs/<скилл>.md`. Команды
  `hermes -p $P config set ...` идемпотентны — их дают копипастой.
- Напоминание о токене — `env_requires` в `distribution.yaml`: запись поддерживает
  `required: false` (`EnvRequirement`), установщик покажет переменную, но не заблокирует
  установку; сам токен коллега заводит себе.
- Внутренний URL сервера в публикуемый текст не пишут (плейсхолдер, как с адресами стендов);
  реальный адрес — в новости и у владельца.

## Живая сессия

- Конфиг-вотчер сам делает reconcile: в логе `gateway.run_profile_reconcile: MCP servers
  reconciled ... added=['<name>']`, затем `registered N tool(s)`.
- Но уже идущая сессия (desktop/чат) может не увидеть новые инструменты: в чат отправить
  `/reload mcp` (слэш-команда gateway, есть в `gateway/slash_access.py`; спросит подтверждение
  `approvals.mcp_reload_confirm`), либо начать новую сессию.
- `WARNING hermes_cli.config: Config ref '${env:WIKI_TOKEN}': ... is not set (check ~/.hermes/.env);
  keeping the literal placeholder` в `logs/agent.log`/`errors.log` на каждом ходе — шум от
  раскрытия конфига вне profile-scope (там читается `os.environ`). Транспорт MCP подставляет
  значение сам через `secret_scope`, поэтому соединение и вызовы работают; лечится только
  перезапуском, на функциональность не влияет.
- `hermes -p $P config get mcp_servers` печатает раскрытое (замаскированное) значение токена —
  в чат его не цитировать.
