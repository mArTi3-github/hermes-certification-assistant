---
name: stand-ptest
description: "Развёртывание Shannon, пентест веб-приложения, HTML-отчёт."
version: 1.3.1
author: mArTi3-github
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [appsec, certification, fstec, pentest, shannon, docker, deepseek, wstg]
    related_skills: [stand-asa, src-sast, dist-fuzz, stand-ftest, hermes-agent-notes]
---

# Пентест веб-приложения ИИ-агентом Shannon: развёртывание, прогон, русский HTML-отчёт

Проверка: **STAND.PTEST** (этап STAND) — тестирование на проникновение.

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
  (`src-sast`, `dist-fuzz`, `stand-asa`). Отчёт Shannon — **не замена** САО/ДАО/ЭБО.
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

## Шаг 0. Предварительное исследование материалов, стенда и инструментов

Делается до любого прогона одной сессией: пользователь обычно просит именно «изучить материалы,
проверить доступ и инструменты» и ждёт отчёт по фактам с командами-подтверждениями (без разделов
«рекомендации»).

1. **Исходники.** Распаковать архив в `/var/tmp/<проект>/src` (не в `/tmp` — это tmpfs). Архивы
   сервисов в поставке часто побайтно дублируют один и тот же монорепозиторий: перед распаковкой
   сгруппировать по `md5sum`, распаковать по одному из группы (иначе 700+ МБ копий). Зафиксировать
   стек и объём (`find -name '*.cs' | wc -l`, расширения), наличие `.git` (нет → `agentic_sast:
   enabled: "false"`), найти OpenAPI сервисов в исходниках (`find . -path '*openapi*' -name '*.json'`).
   Контроллеры разбирать по атрибутам: `[Route(...)]`, `[HttpPost/HttpGet("...")]`, `[Authorize(
   AuthenticationSchemes = ...)]` — это и есть карта входов и защиты. Атрибуты метода в ASP.NET
   стоят и НАД, и ПОД `[Http*]` (например, `[Authorize]` под `[HttpGet]`) — сканировать блок
   атрибутов в обе стороны, иначе защита метода посчитается отсутствующей. Извлечённую карту
   (маршрут + метод + AUTH/ANON/NONE) и живые пробы класть в `<каталог -r>/docs/` (`api-map.md`,
   `live-probe.md`, OpenAPI сервисов): агенты читают всё смонтированное `:ro`, и готовая карта
   заменяет пустую документацию продукта. Из распакованного исключать чужие файлы-инструкции
   ИИ-агентов (`AGENTS.md`, `CLAUDE.md`, `.claude/`, `.cursor/`, `.ai*`) — они читаются агентами как
   инструкции (путаница, лишние токены, prompt injection).
2. **Документация.** Вытащить текст `pdftotext -layout` и сверять с продуктом: PREP.INFO нередко
   оформлен под другую версию (шаблон, пустая «Архитектура», «tbd» у модуля, пример-заглушка в
   «Тестовых стендах», список API только у части модулей) — такие места перечислять в отчёте как
   расхождения, а факты (версия, роли, URL, наличие Swagger) брать со стенда и из исходников.
3. **Доступ к стенду.** `curl -o /dev/null -w '%{http_code}'` по `/`, `/ui/`, `/ui/version.json`,
   `/api/<сервис>/currentTime`, `/swagger/index.html`; `openssl s_client` — издатель сертификата и
   срок (от этого зависит `inject-tls-config.sh`). Помнить: `200` на `/swagger/index.html` ещё не
   спецификация продукта — Swagger UI может остаться с дефолтным `url: https://petstore.swagger.io/...`
   (`swagger-initializer.js`); смотреть его содержимое, а не только код ответа.
4. **Дешёвая проверка входа по API (минуты, без прогона).** Эндпоинт входа искать в исходниках, а не
   угадывать (`/api/auth/login` может не существовать): в ASP.NET один контроллер несёт и `[Route(
   "api/auth")]`, и версионированный `[Route("api/v{version:apiVersion}/auth")]` — рабочий префикс
   определяется живой пробой (`GET /api/auth/currentTime` → 200). Логин: `POST /api/auth/userLogin?
   scopeType=Web` с `{"login","password"}` → `accessToken` (истекает ~1 ч) + `refreshToken`;
   без токена защищённые ручки отдают 401. Логин/пароль читать из файла в коде, в чат и argv не
   выводить; claims JWT декодировать из base64url (name, sub, AuthScope). Подтверждение роли:
   `GET /api/auth/users/current` → `GET /api/auth/users/{id}/permissions` (число прав и их состав),
   `GET /api/auth/roles`, `/api/projects` — админ видит управление пользователями/ролями/токенами.
5. **Проверить деградацию стенда.** Часть API может отдавать 500 из-за недоступного внутреннего
   сервиса (`Status(StatusCode="Unavailable")`, `Connection refused` / `Name or service not known` в
   gRPC-вызовах BFF). `docker ps` на стенде (если дан SSH) обычно показывает контейнеры в
   `Restarting (139)`; причина — упавшая зависимость, а не защита эндпоинта. Если заказчик дал SSH,
   разобраться и по возможности восстановить стенд до прогона (SSH без sshpass/paramiko — через
   `SSH_ASKPASS_REQUIRE=force`, пароль не в argv; root-only каталоги читать одноразовым контейнером
   `docker run -v <путь>:/hp:ro`). Не восстановилось или восстанавливать не поручено —
   записать в отчёт как ограничение стенда (эти ручки Shannon проверит только на 500) и не путать
   с 401/404 при снятии карты доступа.
6. **UI и форма входа.** `/ui/` часто уводит на страницу SSO того же хоста (`/login/oauth/authorize?
   client_id=...`, Casgate: вкладки Password/LDAP, поля `Username, Email or Phone` и `Password`).
   Вход в браузере — только `fill_input` (настоящий ввод); присвоение `el.value=` + `input`-событие
   Angular-форму не проходит («Please input your Email or Phone!»). Навигацию и заполнение делать в
   одном вызове: к следующему вызову сессия может оказаться на `about:blank` (тогда `fill_input`
   падает `element not found` — лечится `goto_url` и вводом в том же вызове). Текст, появившийся
   только после входа (`location`/`body.innerText` SPA), — готовый кандидат в `success_condition`.
7. **Инструменты.** `bash scripts/check-env.sh`; `npx --yes @keygraph/shannon@<версия> version`;
   образ на месте (`docker images | grep shannon`); доступность из воркера: `node -e fetch(...)` до
   шлюза и до стенда; TLS-проба Chromium в образе двумя конфигами (с `ignoreHTTPSErrors: false` →
   `ERR_CERT_AUTHORITY_INVALID`, с `true` → страница входа в snapshot) — если так, на прогоне
   обязателен `scripts/inject-tls-config.sh`.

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
   Учётные данные в конфиге — права 600, в репозиторий не коммитить. Конфиг с русским текстом
   генерировать `yaml.safe_dump` (PyYAML), а не писать руками: двоеточие внутри значения
   («ASP.NET: маршруты…») в незакавыченной строке ломает YAML, а CLI выдаёт только generic
   «The scan configuration is invalid». Шаблон для `creds-to-config.py` делать с плейсхолдерами
   без кавычек (`username: {username}`) — скрипт подставляет уже закавыченные значения.
3. **Целевой стенд.** Если цель контейнеризована на этой же ВМ — публиковать порт на
   IP-адрес bridge-шлюза docker (`<адрес-bridge-шлюза>`, например из `docker network inspect bridge`,
   не наружу) и давать Shannon URL `http://host.docker.internal:<port>`:
   доступность цели проверяется из воркера, а не с хоста. Исходники кладутся в отдельный каталог
   и передаются `-r`. OpenAPI/документацию класть внутрь этого каталога (агенты читают всё
   смонтированное `:ro`; Entry Point Mapper прямо ищет OpenAPI/Swagger/GraphQL/JSON Schema),
   дополнительный контекст — в `description`, `rules`, `report.guidance`.
   **Цель по HTTPS с сертификатом, которому не доверяет браузер воркера** (самоподписанный или
   выданный собственным/корпоративным УЦ, которого нет в хранилище Chromium): preflight Shannon
   проверяет URL методом HEAD с `rejectUnauthorized: false`, поэтому его это не ломает, а вот
   браузер воркера (playwright-cli) на такое соединение выдаёт `ERR_CERT_AUTHORITY_INVALID` /
   `chrome-error`, и агенты не увидят страницу входа. Признак: `node fetch()` из образа может при
   этом работать (если корпоративный CA уже добавлен в `NODE_EXTRA_CA_CERTS` при сборке образа,
   см. Шаг 3) — для Chromium это не показатель, проверять именно `playwright-cli open`. Лечится без
   пересборки образа: после старта скана (~20–40 с) дождаться
   `<workspace>/.shannon/.playwright/cli.config.json` и дописать в него
   `browser.contextOptions.ignoreHTTPSErrors: true` (сохранив `initScript` и остальные ключи) —
   готовый скрипт `scripts/inject-tls-config.sh <имя-workspace>`. Файл, положенный в каталог `-r` до старта, бесполезен: эта папка
   перекрывается bind-mount'ом (см. Pitfalls). Проверка до прогона: `playwright-cli -s=t open --config=<cli.config.json> <URL>` в образе
   воркера (rw-монтирование каталога, `--user $(id -u):$(id -g)`, `--security-opt seccomp=unconfined`) —
   snapshot должен показать страницу входа, а не `Privacy error`.
4. **Ключ** не печатать и не передавать в командной строке: `scripts/shannon-run.sh` берёт его из
   env-файла Hermes (`~/.hermes/.env`) по имени переменной (`PTEST_API_KEY_VAR`, по умолчанию
   `DEEPSEEK_API_KEY`) и экспортирует `SHANNON_AI_API_KEY` только в окружение процесса.
   На PT-шлюзе ключ провайдера лежит в `.env` **профиля** под именем вида
   `HERMES_PROVIDER_<...>_API_KEY`, а `DEEPSEEK_API_KEY` из `~/.hermes/.env` шлюз отвергает:
   задавать `PTEST_ENV_FILE=<профиль>/.env PTEST_API_KEY_VAR=HERMES_PROVIDER_..._API_KEY`.
   `SHANNON_FORWARD_HOSTS=false` (по умолчанию в скрипте) отключает проброс `/etc/hosts` хоста —
   при большом `/etc/hosts` хоста (тысячи записей) иначе CLI добавит их все как `--add-host`.
5. **Учётные данные цели и признак входа.** Пароль в чат не принимается и в командной строке не
   появляется: заказчик кладёт файл (шара, 600-файл), а
   `scripts/creds-to-config.py --creds <файл> --template <шаблон> --role admin --out config.yaml`
   подставляет логин/пароль в шаблон и пишет конфиг с правами 600, печатая только логин и длину
   пароля. До 1,5–3-часового прогона проверить дёшево: (а) пробой API на 10 строк — `POST` логина с
   сохранением cookie → `GET` профиля → видит ли эта роль админские разделы (оператору — 403);
   рецепт для JWT-логина (userLogin → accessToken → permissions) — Шаг 0, п. 4;
   (б) `--validate-auth` (реальный вход браузером, ~1 мин). SSO на том же хосте, что и продукт
   (например, Casgate за `/login/oauth/authorize`), — это `login_type: form` с `login_url` на вход
   SPA (`/ui/`): агент сам проходит редирект на форму SSO, поля в `login_flow` описываются по
   placeholder/`id` (`input#input`, `#normal_login_password`, кнопка Sign In). `success_condition` не угадывать: брать
   текст элемента, видимого только после входа (пункт меню, заголовок), из ресурсов локализации
   клиента (файлы i18n/переводов SPA — искать по строке, видимой на скриншоте после входа) или из
   разметки дашборда; `url_contains` для SPA с хеш-роутингом плох — hash-часть присутствует и на
   странице логина.
6. **Вторая роль (разграничение доступа)** — отдельный прогон с отдельным конфигом
   (`config-<роль>.yaml`) и своим `rules.focus` на административные/привилегированные эндпоинты
   (пользователи, роли, настройки, служебные разделы, профиль), `rules_of_engagement` те же. Два воркера с
   браузерами на 4 vCPU параллельно не запускать — только последовательно, после завершения первого.
7. **Прогон от имени неавторизованного пользователя** (продукт с единственной ролью-администратором,
   внешний IdP, SSO): блок `authentication` **удаляется целиком** — в схеме он не обязателен
   (top-level `required` нет), preflight и `--validate-model` с таким конфигом проходят. Что учесть:
   - `login_url` не нужен; агенты начинают с SPA и переходят на внешний IdP при входе — домен
     IdP выносится в `rules.avoid` (`type: domain`) как вне объёма, а точки входа продукта
     (свой `/api/auth/*`, `/api/*`, прокси, MCP/служебные API) — в `rules.focus` (`type: url_path`).
   - В `description`/`guidance` прямо написать «от имени неавторизованного пользователя: обход
     аутентификации и действий до входа (ИАФ/УПД)», иначе агенты ищут способы войти.
   - До прогона снять карту API без cookie (`curl -sk -o /dev/null -w '%{http_code}'` по путям из
     OpenAPI и из исходников): что отвечает 200/401/404, какие эндпоинты помечены
     `AllowAnonymous`/без guard — это и есть фокус; ответы 404 на документированные пути означают
     другой префикс/BFF-маршрутизацию, а не отсутствие эндпоинта.
   - **Искать контроллеры без guard, включая write-методы.** Если в приложении нет глобального
     guard/middleware (у NestJS/ASP.NET его часто нет, защита ставится по методам), то любой
     контроллер без `@UseGuards`/`[Authorize]` доступен анонимно целиком — чекнуть `GET` и `PUT`/
     `POST`/`DELETE` без cookie; открытый write-эндпоинт (настройки, профиль, справочники) — прямая
     находка по ИАФ.1/УПД.11. Проверять мутацию безвредно (отправить те же текущие значения) —
     стенд одноразовый, но состояние лучше не ломать до снятия доказательств.
   - **Документация API может не описывать авторизацию:** в OpenAPI от Nest/Swagger нередко нет ни
     `securitySchemes`, ни `security` по операциям — по ней нельзя понять, какие ручки анонимные.
     Источник истины — код (guards/атрибуты) и живая проба без cookie; Shannon читает те же
     исходники, поэтому формат запросов (DTO, схемы) у него есть без всякой документации.
   - **Не добавлять `authentication` в unauth-прогон ради «полноты».** Один прогон Shannon — один
     контекст: с кредами агенты залогинятся, и анонимный взгляд станет побочным, а находки об обходе
     аутентификации получат предусловие «есть админский доступ». Без аутентификации Shannon
     проверяет только достижимость ручек без сессии (ИАФ.1/УПД.11); инъекции, XSS, SSRF, IDOR в
     авторизованной части он не сможет эксплуатировать, потому что защищённый обработчик отдаёт
     401 до бизнес-логики (а «no exploit — no report»). Это закрывается отдельным прогоном с
     учётной записью — его и планировать вторым этапом.
   - Браузеру всё равно нужен доверенный TLS (п. 3): вход от агентов не требуется, но страница
     входа SPA должна открываться.
   - `agentic_sast.enabled: "true"` не включать, если в каталоге `-r` нет `.git` (см. Pitfalls).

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
# проверка входа по authentication из конфига (без пентеста, ~1–2 мин)
PTEST_API_KEY_VAR=<VAR> SHANNON_AI_MODEL=<provider>:<id> scripts/shannon-run.sh start \
  -u http://host.docker.internal:3000 -r <каталог-исходников> \
  -c ./config.yaml --models-config ./models.json -w auth-01 --validate-auth
# полный прогон — в фоне, с уведомлением по завершении
PTEST_API_KEY_VAR=<VAR> SHANNON_AI_MODEL=<provider>:<id> scripts/shannon-run.sh start \
  -u http://host.docker.internal:3000 -r <каталог-исходников> \
  -c ./config.yaml --models-config ./models.json -w <имя> --follow > <имя>.log 2>&1
```

- `scripts/shannon-run.sh status` — чек-лист фаз (Preflight, Pre-Recon, Recon, Vulnerability
  Analysis, Exploitation, Reporting) с длительностями и ссылкой на Temporal workflow; первое, что
  смотреть при вопросе «где скан». Ключ для `status`/`logs` не нужен, но обёртка
  `scripts/shannon-run.sh` требует переменную модели и без неё падает «не задан
  SHANNON_AI_MODEL» — передавать `SHANNON_AI_MODEL=<provider>:<id> ./shannon-run.sh status`
  (или звать `npx @keygraph/shannon@<версия> status` напрямую).
  `logs`, `logs --agent <имя>`, `logs --list-agents` — живой лог.
- `--validate-model` и `--validate-auth` работают только с **свежим** workspace: на существующем
  имени CLI отказывает (`needs a fresh workspace`) — для повторной проверки входа брать новое
  имя (`-w auth-02`). При резюме (`start` с тем же `-w`) Preflight и Authentication прогоняются
  заново (~1 мин), готовые фазы помечаются `skipped`, перезапускаются только упавшие агенты;
  TLS-правка `.playwright/cli.config.json` в воркспейсе сохраняется, для нового воркспейса (вторая
  роль) её ставят заново — `scripts/inject-tls-config.sh <имя>`.
- Temporal Web UI — `http://127.0.0.1:8233` (только loopback: браузером на ВМ или
  `ssh -L 8233:127.0.0.1:8233 user@<ВМ>`): activities, ретраи, ошибки, event history; находок нет.
- **Хост перезагрузился посреди прогона.** `shannon-temporal` имеет `RestartPolicy=no` и остаётся
  `Exited (255)`, воркер-контейнер исчезает; `status` и Temporal при этом показывают workflow
  `running` с ретраями, но исполнять его некому. Восстановление: `docker start shannon-temporal`
  (состояние в volume `infra_temporal-data`), затем `stop <ws> --yes` на зависший workflow, затем
  обычный `start` с тем же `-w`. Чекпоинты фаз и scratchpad лежат на диске воркспейса: готовые
  фазы/агенты помечаются `skipped`, перезапускаются только недоделанные; TLS-правка
  `.playwright/cli.config.json` сохраняется вместе с воркспейсом.
- `bash failed`/`write failed` с миллисекундами в `workflow.log` — шум внутри цикла агента (например,
  запись в read-only `/repos`), не ошибка пайплайна. Признак сбоя — `Activity failed`, ретраи,
  `[ERROR]`, `Workflow failed`, застывшая фаза. Для разбора сбоя перезапускать с `--keep-container`,
  иначе воркер удаляется (`--rm`) вместе с логами.
- Цель на этой ВМ под нагрузкой рабочего стола (браузеры, агент защиты) идёт медленнее: полный прогон может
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
#    если Shannon уже написал по-русски (guidance «язык — русский»): поля остаются дословно из
#    исходника, у LLM запрашивается только WSTG (--no-auto-ru — принудительный перевод всего)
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

### Сводный отчёт по двум прогонам (роли или unauth + auth)

Нужен один дедуплицированный HTML по нескольким прогонам — например, без аутентификации (Шаг 2, п. 7) и от имени авторизованной роли: пересекающиеся находки (доступ без guard, параметры редиректа, cookie) сводятся в одну запись с максимальной критичностью, а разовые находки unauth-прогона остаются отдельными. Образец скрипта
(`build_consolidated_html.py`: `--admin reports/<a>/report.json --operator reports/<o>/report.json
-o output/<продукт>_…html`; приложения А — таблица 6, Б — WSTG, В — карта дедупликации; карты
`CLUSTERS`/`WSTG_MAP` правятся под продукт, `--redact-from` чистит пароли из PoC) зашит под
продукт и лежит в каталоге проекта, не в скилле. Для нового продукта образец берётся из каталога
**прошлого** проекта (`~/work/certification/STAND.PTEST/<проект>/tools/build_consolidated_html.py`)
и адаптируется скриптом замен с `assert`: карты `CLUSTERS`/`TITLE_OVERRIDES`/`MODULE_LABEL`/
`components_of()`, тексты шапки и методики; ключ второго прогона (`operator` → `unauth`) меняется
по всему файлу, включая CSS-класс чипа; привязка WSTG берётся не из `report.json`, а из
`findings_*_ru.json` (`--wstg-admin/--wstg-unauth`, `load_wstg()`). Скрипт адаптации и скрипт
проверки отчёта (пароль в HTML = 0 вхождений, число карточек и строк приложения А) оставлять в
`tools/` проекта. Правила сведения, состав приложений, чек-лист адаптации и
пример — `references/report-html.md`, раздел 4.

## Шаг 6. Комплект и что дальше

Сохранить рядом: HTML-отчёт, `findings_src.json`, `findings_ru.json`, `config.yaml`, `models.json`
(без ключа), лог запуска (`<имя>.log`), воркспейс Shannon целиком (`.shannon/`, `report.sarif`,
`agents/*.log`, `scratchpad/`), при необходимости — `docker inspect` образа. Это доказательная
база к отчёту; для п. 5.3 методики к ней добавляются скриншоты по PoC и разметка ложных
срабатываний. При исправлениях — повторный прогон и сравнение с прошлым `findings_ru.json`.

Забрать артефакты прогона к себе:

```bash
mkdir -p reports/<имя> && rsync -a --exclude='.git' \
  ~/.shannon/workspaces/<имя>/.shannon/deliverables/ reports/<имя>/
```

`-o <каталог>` у `start` копирует `deliverables` сам, но тогда тот же `-o` обязателен при каждом
резюме (иначе CLI откажет) — ручной `rsync` после завершения проще; `rm -rf` в автономном ходе
может быть заблокирован, поэтому чистят исключением при копировании, а не удалением. В отчёте
Shannon: `comprehensive_security_assessment_report.md` (текст заказчику), `.pdf` (производный
артефакт, в `report_finalization_manifest.json` помечен `derived_uncommitted`), `report.json`
(структурированные находки: `"severity": "critical|high|medium|low"` — считать через
`search_files`), `report.sarif`, `*_exploitation_evidence.md` (пары запрос/ответ),
`*_analysis_deliverable.md`, `recon_deliverable.md`, `entrypoint-map.md`.

## Шаг 7. Перепроверить находку на стенде и сделать пошаговый HTML-отчёт

Две сессии (атакующий/жертва) в разных профилях; сессию подставить cookie через CDP
(`Security.setIgnoreCertificateErrors`, `Network.setCookie`; драйвер видимого Chrome —
`scripts/cdp.mjs`). Зафиксировать состояние «до», затем триггер: хранимая XSS в виртуализированной
таблице стреляет только на отрисованной строке — сузить поиском и прокрутить грид; маркер проверять
в консоли или видимо — `document.title` (меняется без DevTools). Escalation подтверждать запросом к
API (появился ли объект, пускает ли в админский эндпоинт). После показа убирать созданное и удалять
строки журнала с payload — иначе они стреляют при каждом открытии. Диалог `alert` блокирует
страницу (снимок экрана — до закрытия, закрывать `dialog accept` или клавишей). Скриншоты шагов →
JSON-спецификация → `scripts/build_demo_report.py --spec steps.json --shots <каталог> --out <…html>`
(самодостаточный HTML с base64-картинками). Пошагово, ограничения пейлоада, уборка, текст ответа
заказчику — `references/finding-reproduction.md`.

## Pitfalls

- **Форма входа SPA не принимает значение, выставленное через JS.** Для Angular/React-форм входов
  (в т.ч. страницы Casgate) `el.value = ...; el.dispatchEvent(new Event('input'))` валидацию не
  проходит — форма пишет «поле не заполнено». Использовать `fill_input(selector, text)` (Playwright
  fill / вставка текста), а не присваивание значения.
- **`/swagger/index.html` → 200 не означает, что спецификация продукта существует.** У Swagger-модуля
  может остаться дефолтная конфигурация (`swagger-initializer.js` → `petstore.swagger.io`); проверять
  содержимое, иначе карта API будет взята из чужой спеки, а Shannon — из пустоты.
- **Часть ручек стенда отвечает 500 из-за недоступного внутреннего сервиса** (gRPC `Unavailable`,
  `Connection refused`, `Name or service not known`): это симптом, а не свойство эндпоинта.
  При наличии SSH к стенду — сначала выяснить причину (`docker ps -a`, `docker inspect`,
  `docker logs --tail`: счётчик рестартов, код возврата, текст исключения). Разовое восстановление
  конкретного стенда (рецепты под конкретный продукт) в скилл не записывать — узкий рецепт
  будет мешать другим пользователям; разбираться с ним по месту, результат — в отчёт заказчику.
  Разобраться не вышло или восстанавливать не поручено —
  фиксировать как ограничение стенда/покрытия; иначе в отчёте появится ложный вывод о защищённости.
- **Дубликаты архивов исходников.** Один монорепозиторий может лежать под именами каждого сервиса
  (одинаковый md5) — группировать `md5sum` перед распаковкой, иначе каталог `-r` раздувается и
  агенты читают один и тот же код N раз.
- **`docker compose` отсутствует при установленном Docker.** Проверять `docker compose version`;
  пакет `docker-compose-v2` ставится отдельно.
- **Префикс `openai:` ломает префлайт на не-OpenAI шлюзе.** Свой шлюз — только `--models-config`
  с `api: openai-completions`.
- **DeepSeek V4.1 на шлюзе требует `thinkingLevelMap`.** Без него pi шлёт недопустимый
  `reasoning_effort` (400 «must be low, high, xhigh, max, or an integer within [1, 100]»), а Shannon
  показывает только «provider rejected the model request with a non-retryable error». Карта:
  `{"off": null, "minimal": "low", "low": "low", "medium": "low", "high": "high", "xhigh": "xhigh", "max": "max"}`.
- **Диагностика ошибок провайдера.** `SHANNON_DEBUG_PROVIDER_ERRORS=1` текст ошибки в воркспейс не
  выводит; надёжнее — отдельный mjs-скрипт на pi-session (`createModelRuntime`/`resolveModel`/`createAgentSession`), смонтированный в `/app/apps/worker/` (рядом с node_modules), печатающий
  `message.errorMessage` события `turn_end`. Приём — в `references/shannon-deployment.md`.
- **«API key validation failed: The provider rejected the model request with a non-retryable error»**
  на префлайте — это чаще не про модель, а про ключ: у ptgate рабочий ключ лежит в `.env` профиля
  как `HERMES_PROVIDER_<...>_API_KEY`, а `DEEPSEEK_API_KEY` из `~/.hermes/.env` шлюз отвергает
  (`PTEST_ENV_FILE` + `PTEST_API_KEY_VAR`). В воркспейсе причина не пишется — перезапустить с
  `--keep-container` и смотреть `docker logs shannon-worker-…`.
- **Generic «The scan configuration is invalid. (ConfigurationError)» не называет причину.**
  Реальная — только в логе воркера (строка `error: ApplicationFailure: …`): перезапустить с
  `--keep-container` и читать `docker logs shannon-worker-…`; типовое — YAML-двоеточие,
  несовпадение `code_path`, схема конфига. `workflow.log` при этом показывает лишь
  «Preflight (LLM credentials, target URL) — FAILED».
- **Схема `config.yaml` закрытая** (`/app/apps/worker/configs/config-schema.json` в образе):
  `exploit` и `agentic_sast.enabled` — строки `"true"`/`"false"`, у правил `rules[].type` +
  `rules[].value` (ключ `path` переименован в `value`, парсер об этом предупреждает),
  `authentication` требует `login_type`, `login_url`, `credentials`, `success_condition`
  (`url_contains` / `url_equals_exactly` / `element_present` / `text_contains`). Длина текстовых
  полей ограничена: `description` и `report.guidance` — 500 символов, `rules_of_engagement` — 1000.
  Подстановки переменных окружения в конфиге нет — пароль входа целевого приложения лежит в самом
  файле (права 600), получать его лучше из отдельного 600-файла/формы, а не из чата.
  Плейсхолдеры вида `<...>` в `credentials` парсер отклоняет (`potentially dangerous pattern: [<>]`),
  и в реальном пароле символов `<` и `>` быть не должно — для такого пароля нужна другая учётная запись
  или смена пароля; для проверки схемы ставить осмысленную заглушку.
- **`code_path` в `rules` — glob от корня `-r`, и префлайт требует ≥1 совпадения с файловой системой.**
  Имя модуля из исходников (`AI.Enterprise.Auth`) не совпадает с путём, когда монорепозиторий лежит
  в `-r` в подкаталоге (`ApplicationInspector/src/…`) — писать `**/AI.Enterprise.Auth/**` или полный
  префикс; иначе `ConfigurationError: code_path rules don't match any file or directory in the repo`.
  Локальная проверка схемы (jsonschema по `config-schema.json` из образа) эту проверку НЕ покрывает —
  сверять glob по дереву каталога до запуска.
- **`.playwright` в каталоге цели перекрывается монтированием.** Воркер биндит
  `<workspace>/.shannon/.playwright` поверх `/repos/<цель>/.playwright`, поэтому файл, положенный в
  исходники (`-r`) до старта, не видно. Shannon при старте сам пишет туда stealth-конфиг
  (`cli.config.json` + `scripts/stealth.js`) — в него и надо дописать
  `browser.contextOptions.ignoreHTTPSErrors: true` (подождать появления каталога ~20–40 с после старта,
  правка видна контейнеру сразу — bind-mount). Альтернатива: агент сам копирует конфиг в `/tmp` и открывает
  `playwright-cli open --config=/tmp/...` (так он и делает, если забыть).
- **`agentic_sast.enabled: "true"` без `.git` в каталоге цели.** Шаг падает сразу: в логах воркера
  `Agentic SAST received invalid input` (REPOSITORY_HEAD) — архив исходников часто без `.git`.
  Либо `git init && git add -A && git commit` в `-r` (дороже по времени/диску), либо `enabled: "false"`;
  иначе в статусе остаётся `x Agentic SAST failed` и скан помечается `partial`.
- **Провайдер отказал на середине скана (квота/лимит токенов).** Признаки: несколько агентов
  (и даже report за 264 мс) падают практически одновременно с `AGENT_EXECUTION_FAILED`, в
  `.shannon/deliverables/error.log` — `"providerCategory":"context_limit","retryable":false`,
  в статусе — `Why this scan is partial: … could not be fully assessed`. Это не обязательно про
  контекст модели: у шлюза может кончиться квота токенов (почасовая/суточная или окно вида N млн
  за несколько часов). Диагноз — прямая проба шлюза `chat/completions` той же моделью: тело `429`
  вида `Token limit exceeded. Maximum N tokens per M hours for model … Please try again in S
  seconds` — квота и время до сброса, `200` — можно возобновлять. **Проба должна быть размером с
  первый вызов агента (~15–20k токенов текста в prompt), а не пинг `max_tokens: 5`**: окно
  катящееся, в его остатке пинг на ~10 токенов проходит и даёт ложный `200` — прогон стартует и
  падает на первых секундах (агенты и report гаснут за 0.1–1 с с тем же `context_limit`);
  добротная проба на ~17k токенов это отсекает, а её расход при `200` ничтожен против окна.
  Лечение — тот же `start` с тем же `-w <имя>` (и тем же `-u`, `-c`, `--models-config`, без `-o`): CLI видит
  существущую workspace и **авторезюмирует** (`<ws>_resume_<ts>`), Pre-Recon/Recon/Vulnerability
  пропускаются, перезапускаются только упавшие агенты; частичные находки уже в `deliverables`.
  Готовые фазы помечаются `skipped`, `start -w` требует совпадения URL и состояния текущей версии.
  Если квота восстанавливается по окну (например, «N млн токенов за 5 часов») — дождаться
  обнуления окна и возобновить на ИСХОДНОЙ модели, не переводя Shannon на резервную модель,
  куда могла переключиться основная сессия Hermes: модель Shannon задаётся `SHANNON_AI_MODEL`
  при каждом `start`, смешение моделей внутри одного прогона недопустимо. Ожидание сброса и
  возобновление автоматизируются `scripts/wait-quota.sh … -- <команда start>` (ключ — уже в
  `SHANNON_AI_API_KEY`, извлекает вызывающий, как для `shannon-run.sh`): проба — того же размера,
  что первый вызов агента; из тела `429` берётся «try again in N seconds» и скрипт спит до
  сброса (+30 с) вместо слепых проб по таймеру; `-i` — запасной интервал, если текст 429 не
  распознан; `-g <сек>` — дополнительный запас после первой `200` с перепроверкой; при `200`
  запускает переданную команду.
- **Unauth-прогон не доказывает отсутствие инъекций/XSS/SSRF:** защищённые ручки отдают 401 до
  бизнес-логики, поэтому в отчёте будут только находки про доступ без аутентификации. В тексте
  отчёта это надо писать как ограничение прогона, а не как «уязвимостей других классов нет»;
  для полного покрытия — отдельный прогон с учётной записью (Шаг 2, п. 6–7).
- **Один и тот же недостаток в прогонах admin и operator имеет разные ID и разную критичность** —
  сводить по смыслу (эндпоинт + код-символы + `overview`), а не по номеру; объединённая находка
  получает максимальную критичность, а per-run тексты сохраняются в свёрнутом блоке.
- **Пароль входа остаётся в логах и в самих отчётах Shannon.** `workflow.log`, `.shannon/agents/*.log`,
  `--follow`-лог (строка `fill .*"<пароль>"`), но также `report.json`,
  `comprehensive_security_assessment_report.md` и `report.sarif`: в блоках PoC Shannon пишет
  реальные значения (`{"password":"<реальный>"}`, `"password": "<реальный>"` в JSON-доказательствах),
  а не плейсхолдеры. Производный HTML обязан их вычищать — замена всех вхождений значений
  на `***` при экранировании (`--redact-from <файл учётки>` в сборщике отчёта, по умолчанию берётся
  тот же файл), после сборки проверять подсчётом вхождений значения из файла учётки (0). PDF (`derived_uncommitted`)
  вычистить нельзя — не сдавать или пересобирать из очищенного MD; первичные `.md`/`.json`/`.sarif`
  перед передачей чистить вручную.
- **`docker build` зависает на образе 3,6 ГБ** (legacy builder, buildx нет) → `docker commit`;
  `--entrypoint sleep` при создании контейнера портит образ (см. Шаг 3).
- **`SHANNON_FORWARD_HOSTS=false`** обязателен при большом `/etc/hosts` на хосте.
- **Цель на том же хосте** — публиковать на IP bridge-шлюза `<адрес-bridge-шлюза>`, URL `http://host.docker.internal:<port>`.
- **`--keep-container`** нужен, чтобы после сбоя посмотреть `docker logs` воркера.
- **`@latest` может принести предрелиз** — фиксировать версию CLI и тег образа.
- **Не путать SARIF `level` с критичностью:** `level` (error/warning/note) — не severity; брать
  severity из Markdown-отчёта (или `properties`).
- **Агент падает ровно на 7200 с (2 ч) с `AGENT_EXECUTION_FAILED`, `providerCategory: unknown`** — это
  дефолтный лимит времени агента Shannon (`SHANNON_AGENT_TIMEOUT_HOURS`, целое 1–12), не квота: в
  `error.log` `duration ≈ 7202xxx`, `errorMessageLength: 26`, в статусе `retry N`. Переменная
  передаётся при `start` (CLI валидирует и прокидывает в воркер — проверяется `docker inspect ... |
  grep AGENT_TIMEOUT`). Крупный Recon по монорепозиторию за 2 ч не укладывается и уходит в цикл
  ретраев; помогает подсказка в `description` (готовая карта API в `-r/docs/`, разведданные прошлых
  попыток в `.shannon/scratchpad/*.md`, «маршруты заново не перечисляй») и поднятый лимит (4 ч).
- **Не останавливать прогон (`stop`), не проверив статус и лог в ту же минуту.** Агент может
  завершиться за 1–2 минуты до `stop` (`Completed` → фаза уже ушла дальше), и отмена убивает уже
  следующие агенты; после резюма они перезапускаются с нуля. Перед `stop` смотреть `status` и
  время последней строки лога (таймстампы в логе UTC, +3 МСК), убеждаться, что фаза стоит.
  `stop --yes` — кооперативная отмена (`cancel`), а через grace-окно принудительное `terminate`:
  при мёртвом воркере workflow в Temporal получает статус **TERMINATED** (в CLI — `stopped`) —
  это штатный исход `stop`, а не сбой.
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
- `scripts/inject-tls-config.sh` — ждёт `cli.config.json` воркспейса и ставит `ignoreHTTPSErrors: true`
  (цели с самоподписанным или корпоративным сертификатом, которому не доверяет Chromium).
- `scripts/wait-quota.sh` — ожидание сброса квоты LLM-шлюза и запуск команды по успеху (авторезюм
  прогона): проба `chat/completions` той же моделью с промптом ~17k токенов (пинг даёт ложный
  `200` в остатке катящегося окна), из тела `429` берётся «try again in N seconds» и скрипт спит
  до сброса, `-i` — запасной интервал, `-g` — запас с перепроверкой после первой `200`; ключ —
  через `SHANNON_AI_API_KEY`.
- `scripts/creds-to-config.py` — сборка `config.yaml` из файла учётных данных стенда (шаблон с
  `{username}`/`{password}`/`{success_value}`; права 600; пароль не печатается; `--role admin|operator`).
- `scripts/cdp.mjs` — минимальный CDP-драйвер видимого Chrome (goto/eval/evalnet/click/drag/
  inserttext/key/shot/setcookie/waitdialog/dialog); запуск браузера — в `references/finding-reproduction.md`.
- `scripts/build_demo_report.py` — сборка пошагового HTML-отчёта воспроизведения находки из
  JSON-спецификации шагов (`--spec`, `--shots`, `--out`): текст, payload-блоки, скриншоты base64.
- `scripts/extract_findings.py` — разбор `Security-Assessment-Report.md` Shannon в `findings_src.json`
  (сверка ID с `*_exploit_collector_renumbered.json`).
- `scripts/translate_findings.py` — перевод полей на русский через OpenAI-совместимый шлюз + привязка
  WSTG; контролирует неизменность блоков кода, поддерживает `--shard`/`--merge`, `--limit`, докачку.
- `scripts/build_report_html.py` — сборка HTML-отчёта (русский; приложения: таблица 6 и WSTG).
- `assets/models.json.example`, `assets/config.yaml.example` — шаблоны для шлюза и цели.
- `assets/wstg-checks.json` — каталог проверок OWASP WSTG (ID, русские наименования, покрытие Shannon).
- `references/shannon-deployment.md` — факты запуска воркера, мониторинг, провайдер, воркспейс,
  модель взаимодействия агентов с целью (браузер vs прямой HTTP).
- `references/finding-reproduction.md` — перепроверка находки на стенде и пошаговый HTML-отчёт:
  две сессии, cookie через CDP, виртуализированная таблица, диалоги, видимый Chrome, сборка отчёта.
- `references/report-html.md` — структура JSON, правила перевода, состав HTML-отчёта, раздел 4 — сводный отчёт по двум прогонам и дедупликация.
- `references/shannon-run-results.md` — пример полного прогона (Juice Shop 20.5.0): тайминги, 62 находки.
