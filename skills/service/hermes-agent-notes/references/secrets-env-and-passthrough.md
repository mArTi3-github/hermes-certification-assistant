# Секреты в `.env`: куда класть, что видит клиент, как доставить в `terminal`

## Куда класть

- Файл — **`.env` профиля**: `hermes -p <profile> config env-path` (на стенде
  `~/.hermes/profiles/<profile>/.env`), права `600`, в git не попадает (`/.env` в `.gitignore`),
  путь возвращает `config env-path`. В `config.yaml` секретов не держим.
- Одна строка `NAME=value`: без `export`, без кавычек и пробелов вокруг `=`.
- Ввод без попадания в историю:
  `read -rsp 'Token: ' K; printf 'NAME=%s\n' "$K" >> "$(hermes -p <profile> config env-path)"; unset K`.
- Значение не печатать в чат и не проверять через `echo $NAME`: проверка — `grep -c '^NAME=' <path>`
  (должно быть 1) плюс в дочернем процессе `test -n "$NAME" && echo set` или `[ ${#NAME} -gt 0 ]`.

## Через клиент Desktop

- Да, можно: **Настройки → Ключи (Keys) → вкладка Custom → «Add custom key»**: имя переменной + значение.
  Клиент делает `PUT /api/env` (`hermes_cli/web_routers/config_env.py`, `_save_env_credential`)
  и пишет ровно в тот же профильный `.env`. Так же работают штатные ключи на вкладках Tools/Settings.
- Поле «Applies to» задаёт профиль-цель: при нескольких профилях проверять, что выбран тот, который правили.
- **Vault** (Настройки → Vault, `vault/vault.json.enc`) — это логины/карты/адреса для `browser_vault`,
  а не переменные окружения; для API-токена не подходит.

## Главная ловушка: `.env` не равно окружение процесса

`.env` не выгружается в `os.environ` бэкенда: в `/proc/<pid gateway>/environ` нет ни `DEEPSEEK_API_KEY`,
ни других ключей из `.env` (бэкенд читает их через свой слой секретов — `load_env()` / secret_scope).
Поэтому:

- инструменты основного процесса (провайдеры, плагины, слой секретов Hermes) токен видят;
- `terminal` и `execute_code` — нет: дочерние процессы чистятся от секретов по маскам
  (`*_TOKEN`, `*_KEY`, `*_SECRET`, `*_PASSWORD`, `DEEPSEEK_API_KEY` и др., см.
  `terminal_backends/local_env_policy.py`, `_filter_secret_env`). `env | grep NAME` в терминале
  ничего не покажет, пока имя не разрешено явно.

## Как разрешить имя в `terminal` / `execute_code`

Три равнозначных способа (достаточно одного):

1. **Desktop: Настройки → Workspace → Environment Passthrough** — это `terminal.env_passthrough`.
2. `config.yaml`:
   ```yaml
   terminal:
     env_passthrough:
       - CONFLUENCE_TOKEN
   ```
3. Объявить в скилле `required_environment_variables: [CONFLUENCE_TOKEN]` — имя регистрируется при
   `skill_view` (`tools/skills_tool.py` → `register_env_passthrough`) на время сессии.

Провайдерские ключи Hermes (`OPENAI_API_KEY`, `DEEPSEEK_API_KEY` и прочие из блоклиста)
в passthrough не пропускаются — это защита от обхода очистки, а не ошибка настройки.

## После правки

- Правка из UI сбрасывает кэш секретов сама; после ручного дописывания в `.env` бэкенд держит
  старый снимок — нужен перезапуск (`hermes gateway restart`).
- Проверка доставки без раскрытия значения — только по факту: `test -n "$NAME" && echo set` в том
  же инструменте, где команда будет им пользоваться (`terminal`), а не только `grep` по файлу.
