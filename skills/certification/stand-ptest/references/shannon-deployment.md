# Shannon: факты запуска, провайдер, воркспейс (по исходникам v3.x)

Карта документации репозитория: `llms.txt`; дальше `docs/ai-providers.md`, `docs/configuration.md`,
`docs/platforms.md`, `docs/safety.md`, `docs/development.md` (raw.githubusercontent.com, ветка main).

## Как реально запускается воркер

- `apps/cli/infra/compose.yml` поднимает только Temporal: в main-репозитории `temporalio/temporal:1.7.0`,
  в npx-сборке 3.7.0 — `temporalio/temporal:1.10.1` (порты `127.0.0.1:7233` gRPC, `127.0.0.1:8233` UI)
  на сети `shannon-net`. Воркер стартует CLI отдельной командой:
  `docker run -d --rm --name shannon-worker-… --network shannon-net -e TEMPORAL_ADDRESS=shannon-temporal:7233 <образ keygraph/shannon:<версия>>`.
- **Temporal** — движок оркестрации с durable execution: пайплайн `pentestPipelineWorkflow` разложен на
  activities (pre-recon → recon → анализ 5 классов → сведение очередей → exploitation → reporting); у каждого
  скана своя очередь `shannon-<suffix>`, состояние в `temporal.db` (том `temporal-data`). Сервер живёт между
  сканами (`shannon stop` его не гасит; `shannon reset` стирает данные), воркер одноразовый (`--rm`). Нужен
  для возобновления после сбоя (вместе с `session.json`), ретраев activities, таймаутов и наблюдения через
  Web UI.
- Монтирования (из `apps/cli/src/docker.ts`, `spawnWorker`):
  - `~/.shannon/workspaces` → `/app/workspaces` (rw);
  - репозиторий цели → `:ro`;
  - оверлеи на запись внутри репо: `.shannon/deliverables`, `.shannon/scratchpad`, `.shannon/.playwright-cli`, `.playwright`;
  - `config.yaml` и `models.json` → `:ro`; каталог `-o` → `/app/output` (rw).
- Нет `--privileged`, нет `--cap-add`, `docker.sock` не монтируется. Есть `--shm-size 2gb` и
  `--security-opt seccomp=unconfined` (комментарий в коде: Chromium нужны сисколлы, закрытые дефолтным профилем;
  снимается со всех процессов контейнера).
- `entrypoint.sh`: пользователь `pentest` пересоздаётся с UID/GID хоста (`SHANNON_HOST_UID/GID`), затем `su -m pentest`.
  Файлы в воркспейсе остаются вашими по владельцу.
- Комментарий к изоляции: контейнер ничего не пишет вне смонтированных путей, но сеть bridge имеет NAT в LAN
  (egress не ограничен), ядро общее; ключ выбранного провайдера передаётся в env контейнера (`SHANNON_AI_API_KEY`).
- Образ: Dockerfile на Chainguard Wolfi, внутри Node 22, Chromium/Playwright, python3, Typst.

## Провайдер: корпоративный шлюз DeepSeek

- Одна модель на весь скан: `SHANNON_AI_MODEL=<provider>:<model-id>`, ключ `SHANNON_AI_API_KEY`;
  по умолчанию — `anthropic:claude-sonnet-4-6`. В бенчмарке проекта есть отчёт Shannon на DeepSeek v4 Flash.
- `SHANNON_AI_BASE_URL` меняет только адрес, диалект задаёт префикс провайдера: `openai:` = OpenAI Responses API
  (и шлёт `access_programs`, на не-OpenAI шлюзе — `CyberAccessUnverifiedError`), `anthropic:` = Anthropic Messages.
  Для chat-completions-шлюза (DeepSeek, vLLM, Ollama) — custom model config и `--models-config`:

```json
{
  "providers": {
    "deepseek-gw": {
      "baseUrl": "http://<шлюз>:<порт>/v1",
      "api": "openai-completions",
      "apiKey": "PLACEHOLDER",
      "models": [
        {
          "id": "<имя модели на шлюзе>",
          "name": "...",
          "reasoning": true,
          "input": ["text"],
          "contextWindow": 131072,
          "maxTokens": 32768,
          "thinkingLevelMap": { "off": null, "minimal": "low", "low": "low", "medium": "low", "high": "high", "xhigh": "xhigh", "max": "max" }
        }
      ]
    }
  }
}
```

  Если шлюз принимает `reasoning_effort` только из фиксированного набора (DeepSeek V4.1: low/high/xhigh/max или
  целое 1–100), без `thinkingLevelMap` pi шлёт недопустимое значение и получает 400; Shannon при этом пишет
  только «provider rejected the model request». Карта выше переводит medium→low и проверена на PT-шлюзе.
  `apiKey` в файле оставить заглушкой: ключ из `SHANNON_AI_API_KEY` имеет приоритет. Запуск:
  `SHANNON_AI_MODEL=deepseek-gw:<id> npx @keygraph/shannon@<версия> start -u <URL> -r <репо> --models-config ./models.json`.
- Проверки до прогона: `--validate-model` (префлайт модели и ключа, без пентеста), `--validate-auth`
  (реальный логин по `authentication` из конфига, без пентеста).
- Контейнер должен доставать шлюз по сети; `localhost` внутри контейнера — это сам контейнер.
- Модель должна надёжно следовать инструкциям и tool-use; слабая модель — слабый пентест (сказано в доках).

## Конфигурация и логин

- `config.yaml`: `description`, `agentic_sast.enabled`, `exploit` (`"false"` — только анализ),
  `rules_of_engagement`, `authentication` (login_type, login_url, credentials, totp_secret, email_login,
  `login_flow` со `$username/$password/$totp`, `success_condition`), `rules.focus/avoid` (`type: url_path | code_path | ...`),
  `report` (`min_severity`, `min_confidence`, `guidance`, `sarif`).
- В exploit-режиме SARIF 2.1.0 пишется по умолчанию рядом с отчётом; JSON/MD — тоже в корне воркспейса.
- Лимиты для медленной модели: `SHANNON_MAX_CONCURRENCY=1`, `SHANNON_AGENT_TIMEOUT_HOURS=6`.
- `SHANNON_FORWARD_HOSTS=false` отключает проброс записей `/etc/hosts` хоста в воркер.

## Воркспейс

```
~/.shannon/workspaces/<hostname>_<sessionId>/
  Security-Assessment-Report.pdf
  Security-Assessment-Report.md   (+ .sarif / .json)
  .shannon/
    deliverables/   (источники отчёта, фазы, очереди)
    agents/         (лог на агента, напр. recon.log, exploit-auth.log)
    scratchpad/     (скриншоты, скрипты)
    workflow.log    (канонический общий лог)
    session.json    (возобновление)
```

## Мониторинг и признаки проблем

- `shannon status [<workspace>] [--json]` — чек-лист фаз: `+` завершена, `>` идёт (с длительностью), `.` pending,
  `-` skipped; печатает URL конкретного workflow в Temporal UI (`/namespaces/default/workflows/<id>`).
- `shannon logs [--agent <имя>]`, `logs --list-agents` — проекции общего лога; полный лог — `workflow.log`
  в воркспейсе, по агенту — `.shannon/agents/<phase>.log`.
- В `workflow.log` записи `bash failed` / `write failed` (миллисекунды) — неудачные вызовы инструментов агентом
  (например, `write` в read-only `/repos`), нормальный шум. Ошибки пайплайна — `Activity failed`, ретраи,
  `[ERROR]`, сообщение `Workflow failed`, сброс фазы назад.
- UI `http://127.0.0.1:8233` слушает 127.0.0.1; с другой машины — `ssh -L 8233:127.0.0.1:8233 user@<ВМ>`.
- Длительности на Juice Shop 20.5.0 / DeepSeek V4.1 Flash: Preflight 4 с, Pre-Recon ≈ 31 мин, Recon ≥ 22 мин,
  полный прогон ≈ 1–1,5 ч. Ресурсы: воркер ~0,7 ГиБ, Temporal ~130 МБ, стенд ~110 МБ.

## Дополнительные входные данные

- Отдельного флага для OpenAPI/документации нет; каталог из `-r` монтируется в воркер `:ro` (`/repos/<имя>`) и
  доступен агентам. `pre-recon` (Entry Point Mapper) прямо каталогизирует OpenAPI/Swagger `*.json/*.yaml/*.yml`,
  GraphQL `*.graphql/*.gql`, JSON Schema `*.schema.json` с точными путями. `-r` допускает родительский каталог
  с несколькими репозиториями/подкаталогами (multi-repo target) — туда же кладут `docs/openapi.yaml`.
- Текст — в `config.yaml`: `description`, `rules_of_engagement`, `rules.focus`/`avoid`, `report.guidance`.

## Покрытие и ограничения OSS-версии

- Только 5 классов: broken authentication, broken authorization, injection, XSS, SSRF. Отчёт только по тому,
  что реально эксплуатировано (no exploit, no report).
- Нет бизнес-логики, SCA/зависимостей, проверки конфигурации, секретов — это остаётся ручному WSTG и скиллу.
- Мутации цели: создание пользователей, изменение/удаление данных, побочные эффекты инъекций — только стенд.
- Prompt injection при чтении исходников — не запускать на недоверенных репозиториях.
- Отчёт может содержать неточности (признают и сами авторы); человек проверяет каждую находку.

## Диагностика ошибок провайдера (mjs-скрипт на pi-session)

Если Shannon пишет только «The provider rejected the model request with a non-retryable error»,
текст ошибки шлюза теряется. Воспроизвести запрос воркера и увидеть `errorMessage`:

```js
// probe-pi.mjs
import os from 'node:os';
import { createAgentSession, SessionManager, SettingsManager } from '@earendil-works/pi-coding-agent';
import { createModelRuntime, resolveModel, resolveModelSpec, resolveProviderCredentials }
  from '/app/apps/worker/dist/ai/models.js';
const spec = resolveModelSpec();
const creds = resolveProviderCredentials(spec.providerId, spec.baseUrl);
const rt = await createModelRuntime(spec.providerId, creds.apiKey);
const model = resolveModel(rt, spec.providerId, spec.modelId, creds.baseUrl);
const { session } = await createAgentSession({ cwd: os.tmpdir(), model, noTools: 'all',
  modelRuntime: rt, sessionManager: SessionManager.inMemory(),
  settingsManager: SettingsManager.inMemory({ compaction: { enabled: false } }) });
session.subscribe(e => { if (e.type === 'turn_end')
  console.log('ERR:', String(e.message?.errorMessage).slice(0, 1500)); });
await session.prompt('hi'); session.dispose(); process.exit(0);
```

Запуск (модель и ключ — как у Shannon, скрипт монтируется рядом с `node_modules` воркера):

```bash
docker run --rm -v "$PWD/models.json:/app/models.json:ro" -v "$PWD/probe-pi.mjs:/app/apps/worker/probe-pi.mjs:ro" \
  -e SHANNON_AI_MODEL=<provider>:<id> -e SHANNON_AI_API_KEY="$KEY" \
  --entrypoint node keygraph/shannon:3.7.0 /app/apps/worker/probe-pi.mjs
```

Именно так найден запрет DeepSeek V4.1 на `reasoning_effort=medium` (400 в
`chat_template_kwargs`) и подобрана карта `thinkingLevelMap`.

## Скрипты скилла (что автоматизировано)

- `scripts/check-env.sh` — проверки ВМ/ПО/сети; `--install` доустанавливает `docker.io` и
  `docker-compose-v2`.
- `scripts/build-ca-image.sh` — патч CA через `docker commit` с проверкой TLS из контейнера,
  сохранением `-upstream` и контролем Entrypoint/Cmd/label (идемпотентен).
- `scripts/shannon-run.sh` — запуск `npx @keygraph/shannon@<версия>` с ключом из env-файла
  (`PTEST_ENV_FILE`, `PTEST_API_KEY_VAR`), `SHANNON_AI_MODEL`, `SHANNON_FORWARD_HOSTS=false`.
- `scripts/extract_findings.py` → `scripts/translate_findings.py` → `scripts/build_report_html.py` —
  русский HTML-отчёт (см. `references/report-html.md`).

## Как агенты работают с целью: браузер и прямой HTTP

- Каждый агент — сессия LLM с `bash` (шелл в контейнере: curl, python3, jq, playwright-cli),
  `read`/`grep`/`write` и запуском подагентов (`task`).
- Браузер используют только агенты из `BROWSER_AGENTS` (`apps/worker/dist/utils/browser-agents.js`):
  `validate-authentication`, `recon`, `{injection,xss,auth,ssrf,authz}-vuln`, `*-exploit`,
  `verify-exploit` — им подключается скилл `playwright-cli` (`/tmp/.claude/skills/playwright-cli/SKILL.md`).
  Без браузера: `pre-recon` (read/grep/bash по исходникам + подагенты) и `report`.
- Браузер — настоящий headless Chromium, но управление не скриншотами, а текстовым `snapshot`
  (YAML-дерево доступности с `ref` вида `e19`): `playwright-cli snapshot`, `fill e19 "..."`,
  `click e29`, `eval "() => location.href"`, `cookie-list`, `network`, `state-save`. Скриншоты редки —
  токен-экономично и устойчиво для SPA (JS-роутинг, редиректы, CSRF-куки видны как в обычном браузере).
- Стелс: `cli.config.json` (`--disable-blink-features=AutomationControlled`, `ignoreDefaultArgs:
  --enable-automation`) + `initScript` `scripts/stealth.js` (удаление `navigator.webdriver`, подмена
  plugins/UA/viewport/locale).
- После `validate-authentication` состояние сессии сохраняется в `<workspace>/.shannon/auth-state.json` —
  следующие агенты его переиспользуют.
- `$username`/`$password`/`$totp` из `authentication` подставляются прямо в промпты агентов
  (`prompt-manager.buildLoginInstructions`) — поэтому агенты шлют и curl/python-запросы к API от
  имени вошедшего пользователя, беря cookies/CSRF из браузерного контекста.
- Основная масса проверок инъекций/доступа/SSRF — прямой HTTP (`curl`, `python` в bash);
  доказательства — пары запрос/ответ в `*_exploitation_evidence.md`.
- Ограничения: тяжёлые страницы (большие таблицы, графики) раздувают текстовый snapshot; canvas-only
  интерфейсы и логика, не выразимая в HTTP-запросе, видны плохо; MFA — через `totp_secret`/`email_login`;
  WAF/капча тормозят. Сниффера трафика нет — сеть смотрится через `playwright-cli network` и исходники.
- SPA с hash-роутингом: адреса вида `https://host/#/path`; прямой заход на `/path` отдаёт 404 от nginx
  (SPA отдаётся только с `/`) — в конфиге и задачах указывать URL с `#/`.
