---
name: stand-ptest
description: "Развёртывание Shannon, пентест веб-приложения, HTML-отчёт."
version: 1.0.0
author: mArTi3-github
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [appsec, certification, fstec, pentest, shannon, docker, deepseek, wstg]
    related_skills: [attack-surface-analysis, src-sast, dist-fuzz, stand-ftest, hermes-agent-notes]
---

# Пентест веб-приложения ИИ-агентом Shannon: развёртывание, прогон, русский HTML-отчёт

## Когда применять (When to Use)

- Нужно провести тестирование на проникновение веб-приложения (или API) на стенде с исходниками
  и получить материал разработчика по п. 2.3 д) методики выявления уязвимостей и НДВ.
- Нужно развернуть self-hosted ИИ-пентестер **Shannon** (KeygraphHQ, OSS, AGPL-3.0) на ВМ —
  на этой же (ВМ Hermes) или на отдельной — с корпоративным шлюзом LLM (DeepSeek и др.).
- Нужно превратить результаты Shannon (PDF/MD/SARIF на английском) в **самостоятельный HTML-отчёт
  на русском**: сводка, находки по классам (описание, PoC, меры устранения), приложение с таблицей
  недостатков по форме таблицы 6 методики и матрица OWASP WSTG.

## Что даёт и чего не даёт

- Shannon проверяет **5 классов**: аутентификация, авторизация, инъекции, XSS, SSRF — и включает
  в отчёт только эксплуатированные находки («no exploit — no report»). Бизнес-логику, конфигурацию
  и заимствованные компоненты OSS-версия не ищет: это закрывается ручным WSTG и другими скиллами
  (`src-sast`, `dist-fuzz`, `attack-surface-analysis`). Отчёт Shannon — **не замена** САО/ДАО/ЭБО.
- Результаты ИИ-агента недетерминированы и требуют верификации специалистом: выборочно
  перепроверяйте находки и формулировки. Скриншотов Shannon делает мало (в примере — 2 на 62
  находки); доказательства — в `*_exploitation_evidence.md` (пары запрос/ответ) и логах; для
  сертификационного комплекта скриншоты придётся снимать отдельно.
- Всё содержимое каталога, переданного в `-r`, уходит модели: секреты, ключи и прод-данные туда
  не кладутся. Запуск — только на собственных исходниках (prompt injection).
- Shannon **мутирует данные цели**: только одноразовый стенд с одноразовой БД.

## Требования к ВМ (проверено на практике)

| Ресурс | Ориентир | Факт прогона Juice Shop 20.5.0 (DeepSeek V4.1 Flash) |
|---|---|---|
| CPU | ≥2 vCPU (лучше 4) | 4 vCPU; узкое место — CPU (десктоп, агент защиты) |
| ОЗУ | ≥3 ГиБ доступно | воркер ~0,7 ГиБ, Temporal ~130 МБ, стенд ~110 МБ |
| Диск | ≥15 ГБ свободно | образ воркера 3,62 ГБ, воркспейс 18 МБ |
| ПО | Docker + `docker compose` v2, Node.js 22+, npx | Docker 29.1.3, compose 2.40.3, Node 26.15.1 |
| Длительность | 1–1,5 ч по докам | **183 мин** (13 агентов), 62 находки |

## Шаг 1. Окружение и установка

```bash
bash scripts/check-env.sh            # диагностика; ничего не меняет
bash scripts/check-env.sh --install  # доустановит docker.io + docker-compose-v2 через sudo
```

- Нет `docker compose` при установленном Docker — типичный случай: CLI Shannon поднимает Temporal
  через Compose v2. Ставить `docker-compose-v2`; пользователь должен быть в группе `docker`.
- Node.js 22+ ставится из NodeSource или nvm; затем зафиксировать версию Shannon и скачать образ:
  ```bash
  npx --yes @keygraph/shannon@3.7.0 version
  docker pull keygraph/shannon:3.7.0           # ~3,62 ГБ
  ```
- Закрытый сегмент без Docker Hub: `docker save keygraph/shannon:3.7.0 | gzip > shannon.tgz` на
  машине с доступом, затем `docker load`. npm-пакет CLI тоже можно перенести (`npm pack`).

## Шаг 2. Конфигурация, провайдер и стенд

1. **Модель — одна на весь прогон** (`SHANNON_AI_MODEL=<provider>:<id>`). Для корпоративного
   шлюза с диалектом chat-completions — только custom model config (`--models-config`), не префикс
   `openai:` (он требует OpenAI Responses API и шлёт `access_programs` → отказ на чужом шлюзе).
   Шаблон — `assets/models.json.example`: `api: openai-completions`, `baseUrl` шлюза, `apiKey`
   заглушкой (ключ передаётся через `SHANNON_AI_API_KEY`). Для DeepSeek V4.1 обязателен
   `thinkingLevelMap` (см. Pitfalls). Проверить, что модель умеет tool calling.
2. **`config.yaml`** — шаблон `assets/config.yaml.example`: `description` (стек/среда),
   `rules_of_engagement` (лимит запросов, запреты), `authentication` (логин-флоу/роли),
   `rules.focus`/`avoid` (`url_path`, `code_path`), `report` (`min_severity`, `sarif`).
   Учётные данные в конфиге — права 600, в репозиторий не коммитить.
3. **Целевой стенд.** Если цель контейнеризована на этой же ВМ — публиковать порт на
   IP-адрес bridge-шлюза docker (`<адрес-bridge-шлюза>`, например из `docker network inspect bridge`,
   не наружу) и давать Shannon URL `http://host.docker.internal:<port>`:
   доступность цели проверяется из воркера, а не с хоста. Исходники кладутся в отдельный каталог
   и передаются `-r`. OpenAPI/документацию класть внутрь этого каталога (агенты читают всё
   смонтированное `:ro`; Entry Point Mapper прямо ищет OpenAPI/Swagger/GraphQL/JSON Schema),
   дополнительный контекст — в `description`, `rules`, `report.guidance`.
4. **Ключ** не печатать и не передавать в командной строке: `scripts/shannon-run.sh` берёт его из
   env-файла Hermes (`~/.hermes/.env`) по имени переменной (`PTEST_API_KEY_VAR`, по умолчанию
   `DEEPSEEK_API_KEY`) и экспортирует `SHANNON_AI_API_KEY` только в окружение процесса.
   `SHANNON_FORWARD_HOSTS=false` (по умолчанию в скрипте) отключает проброс `/etc/hosts` хоста —
   при тысячах записей XDR-синкхолинга иначе CLI добавит их все как `--add-host`.

## Шаг 3. Корпоративный TLS (если шлюз использует свой УЦ)

Проверка из контейнера до запуска:

```bash
docker run --rm --entrypoint node keygraph/shannon:3.7.0 -e \
  "fetch('https://<шлюз>/v1/models').then(r=>console.log('HTTP',r.status)).catch(e=>{console.error(e.message);process.exit(1)})"
```

Если `self-signed certificate in certificate chain (19)` — собрать локальный образ с корпоративными
CA из `/usr/local/share/ca-certificates`:

```bash
bash scripts/build-ca-image.sh --image keygraph/shannon:3.7.0 --check-url https://<шлюз>/v1/models
```

Скрипт сохраняет оригинал как `keygraph/shannon:3.7.0-upstream`, копирует `*.crt` в контейнер,
выполняет `update-ca-certificates`, коммитит образ с `ENV NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt`
и проверяет Entrypoint/Cmd/label. **Не использовать `docker build`** (legacy builder без buildx
зависает на COPY в образе 3,6 ГБ) и **не переопределять entrypoint** при создании контейнера для
commit (`--entrypoint sleep` попадёт в образ → воркер падает `sleep: invalid number 'node'`).

## Шаг 4. Прогон и наблюдение

```bash
# префлайт: модель и ключ (без пентеста, ~6 с)
PTEST_API_KEY_VAR=<VAR> SHANNON_AI_MODEL=<provider>:<id> scripts/shannon-run.sh start \
  -u http://host.docker.internal:3000 -r <каталог-исходников> \
  -c ./config.yaml --models-config ./models.json -w smoke-01 --validate-model
# полный прогон — в фоне, с уведомлением по завершении
PTEST_API_KEY_VAR=<VAR> SHANNON_AI_MODEL=<provider>:<id> scripts/shannon-run.sh start \
  -u http://host.docker.internal:3000 -r <каталог-исходников> \
  -c ./config.yaml --models-config ./models.json -w <имя> --follow > <имя>.log 2>&1
```

- `scripts/shannon-run.sh status` — чек-лист фаз (Preflight, Pre-Recon, Recon, Vulnerability
  Analysis, Exploitation, Reporting) с длительностями и ссылкой на Temporal workflow; первое, что
  смотреть при вопросе «где скан». `logs`, `logs --agent <имя>`, `logs --list-agents` — живой лог.
- Temporal Web UI — `http://127.0.0.1:8233` (только loopback: браузером на ВМ или
  `ssh -L 8233:127.0.0.1:8233 user@<ВМ>`): activities, ретраи, ошибки, event history; находок нет.
- `bash failed`/`write failed` с миллисекундами в `workflow.log` — шум внутри цикла агента (например,
  запись в read-only `/repos`), не ошибка пайплайна. Признак сбоя — `Activity failed`, ретраи,
  `[ERROR]`, `Workflow failed`, застывшая фаза. Для разбора сбоя перезапускать с `--keep-container`,
  иначе воркер удаляется (`--rm`) вместе с логами.
- Цель на этой ВМ под нагрузкой десктопа (браузеры, vxagent) идёт медленнее: полный прогон может
  занять 3 ч вместо 1–1,5 ч. Скан не падает от нехватки RAM (~1 ГиБ на воркер+Temporal+стенд).

## Шаг 5. Русский HTML-отчёт из результатов Shannon

Формат отчёта задаёт Shannon (PDF + MD + SARIF 2.1.0 + `.shannon/`), русский HTML собирается
обвязкой Hermes в три шага:

```bash
OUT=output/stand-ptest-<дата>; mkdir -p "$OUT"; WS=~/.shannon/workspaces/<имя>

# 1) разбор Markdown-отчёта Shannon -> структурированный JSON (сверка ID с collector-файлами)
/usr/bin/python3 scripts/extract_findings.py "$WS" -o "$OUT/findings_src.json"

# 2) перевод на русский + привязка WSTG (OpenAI-совместимый шлюз; код-блоки PoC не меняются)
/usr/bin/python3 scripts/translate_findings.py "$OUT/findings_src.json" -o "$OUT/findings_ru.json" \
  --base-url https://<шлюз>/v1 --model <модель> --api-key-var <VAR> --batch 4
#    ускорить: несколько параллельных процессов с --shard k/n, затем --merge part*.json
#    шлюз недоступен: перевод поручается агенту по правилам references/report-html.md

# 3) самодостаточный HTML (CSS встроен, внешних ресурсов нет)
/usr/bin/python3 scripts/build_report_html.py "$OUT/findings_ru.json" -o "$OUT/<продукт>_<дата>_pentest.html" \
  --product "<продукт>" --version "<версия>" --shannon-version 3.7.0
```

Что в отчёте: титул и метаданные (цель, модель, дата, инструмент); карточки по критичности и
таблица «класс × критичность»; критические находки; раздел «Объём, методика и ограничения»;
находки по классам (описание, предусловия, воздействие, шаги эксплуатации, доказательства PoC,
меры устранения, OWASP/WSTG); **приложение А** — таблица недостатков по форме таблицы 6 методики
(столбцы: № п/п, наименование недостатка, компонент ОО, меры разработчика, вердикт лаборатории);
**приложение Б** — матрица OWASP WSTG со статусами «выявлено / проверяется Shannon / частично /
вне покрытия OSS». Детали структуры JSON и правила перевода — `references/report-html.md`.

Проверка результата: числа в HTML сходятся с `Security-Assessment-Report.md` (находки по
критичности и классам), нет английских заголовков находок (все `_ru: true`), блоки кода PoC
совпадают с исходными (скрипт перевода это гарантирует), HTML открывается без внешних запросов.

## Шаг 6. Комплект и что дальше

Сохранить рядом: HTML-отчёт, `findings_src.json`, `findings_ru.json`, `config.yaml`, `models.json`
(без ключа), лог запуска (`<имя>.log`), воркспейс Shannon целиком (`.shannon/`, `report.sarif`,
`agents/*.log`, `scratchpad/`), при необходимости — `docker inspect` образа. Это доказательная
база к отчёту; для п. 5.3 методики к ней добавляются скриншоты по PoC и разметка ложных
срабатываний. При исправлениях — повторный прогон и сравнение с прошлым `findings_ru.json`.

## Pitfalls

- **`docker compose` отсутствует при установленном Docker.** Проверять `docker compose version`;
  пакет `docker-compose-v2` ставится отдельно.
- **Префикс `openai:` ломает префлайт на не-OpenAI шлюзе.** Свой шлюз — только `--models-config`
  с `api: openai-completions`.
- **DeepSeek V4.1 на шлюзе требует `thinkingLevelMap`.** Без него pi шлёт недопустимый
  `reasoning_effort` (400 «must be low, high, xhigh, max, or an integer within [1, 100]»), а Shannon
  показывает только «provider rejected the model request with a non-retryable error». Карта:
  `{"off": null, "minimal": "low", "low": "low", "medium": "low", "high": "high", "xhigh": "xhigh", "max": "max"}`.
- **Диагностика ошибок провайдера.** `SHANNON_DEBUG_PROVIDER_ERRORS=1` текст ошибки в воркспейс не
  выводит; надёжнее — отдельный mjs-скрипт на pi-session (`createModelRuntime`/`resolveModel`/
  `createAgentSession`), смонтированный в `/app/apps/worker/` (рядом с node_modules), печатающий
  `message.errorMessage` события `turn_end`. Приём — в `references/shannon-deployment.md`.
- **`docker build` зависает на образе 3,6 ГБ** (legacy builder, buildx нет) → `docker commit`;
  `--entrypoint sleep` при создании контейнера портит образ (см. Шаг 3).
- **`SHANNON_FORWARD_HOSTS=false`** обязателен при большом `/etc/hosts` на хосте.
- **Цель на том же хосте** — публиковать на IP bridge-шлюза `<адрес-bridge-шлюза>`, URL `http://host.docker.internal:<port>`.
- **`--keep-container`** нужен, чтобы после сбоя посмотреть `docker logs` воркера.
- **`@latest` может принести предрелиз** — фиксировать версию CLI и тег образа.
- **Не путать SARIF `level` с критичностью:** `level` (error/warning/note) — не severity; брать
  severity из Markdown-отчёта (или `properties`).
- **`Total Cost: $0.0000`** при custom-провайдере без прайсинга — не показатель.
- **AGPL-3.0**: внутреннее применение допустимо; обязательства — при распространении доработок.
- **Не выдавать матрицу WSTG за полную проверку:** OSS Shannon покрывает 5 классов; в отчёте это
  оговорено, статусы «частично» и «вне покрытия» обязательны.
- **Перевод не должен добавлять находок:** агент/скрипт только переводит и классифицирует уже
  существующие ID; состав находок и severity не меняются (скрипт перевода это проверяет).

## Files

- `scripts/check-env.sh` — диагностика ВМ и зависимостей (`--install` доустановит Docker и Compose v2).
- `scripts/build-ca-image.sh` — локальный образ Shannon с корпоративными CA (docker commit, проверки).
- `scripts/shannon-run.sh` — обёртка `npx @keygraph/shannon@<версия>`: ключ из env-файла, модель,
  `SHANNON_FORWARD_HOSTS=false`.
- `scripts/extract_findings.py` — разбор `Security-Assessment-Report.md` Shannon в `findings_src.json`
  (сверка ID с `*_exploit_collector_renumbered.json`).
- `scripts/translate_findings.py` — перевод полей на русский через OpenAI-совместимый шлюз + привязка
  WSTG; контролирует неизменность блоков кода, поддерживает `--shard`/`--merge`, `--limit`, докачку.
- `scripts/build_report_html.py` — сборка HTML-отчёта (русский; приложения: таблица 6 и WSTG).
- `assets/models.json.example`, `assets/config.yaml.example` — шаблоны для шлюза и цели.
- `assets/wstg-checks.json` — каталог проверок OWASP WSTG (ID, русские наименования, покрытие Shannon).
- `references/shannon-deployment.md` — факты запуска воркера, мониторинг, провайдер, воркспейс.
- `references/report-html.md` — структура JSON, правила перевода, состав HTML-отчёта.
- `references/shannon-run-results.md` — пример полного прогона (Juice Shop 20.5.0): тайминги, 62 находки.
