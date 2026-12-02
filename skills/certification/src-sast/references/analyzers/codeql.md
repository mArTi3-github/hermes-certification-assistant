# Адаптер CodeQL: установка, захват кода, артефакты

CodeQL — один из адаптеров к контракту `adapter-contract.md`. Подробно проверено на C/C++
(CodeQL 2.27.6, Ubuntu 24.04, nginx 1.30.2); для других языков — раздел «Другие языки».

## Установка

```bash
# бинарь + CLI (~400 МБ); в zip 2.27.x нет qlpack'ов
curl -sSL -o /tmp/codeql-linux64.zip \
  https://github.com/github/codeql-cli-binaries/releases/download/v<X.Y.Z>/codeql-linux64.zip
unzip -q /tmp/codeql-linux64.zip -d ~/<проект>/tools
~/<проект>/tools/codeql/codeql version

# паки запросов обязательны отдельно (ставятся в ~/.codeql/packages)
codeql pack download codeql/cpp-queries codeql/cpp-all
codeql resolve packs            # должен появиться cpp-queries
ls ~/.codeql/packages/codeql/cpp-queries/*/codeql-suites/
```

Наборы для C/C++: `cpp-security-extended.qls` (рабочий выбор для САО.1),
`cpp-security-and-quality.qls` (добавляет качество кода — больше шума), `cpp-code-scanning.qls`
(то, что гоняет GitHub). Имена наборов для других языков аналогичны
(`<lang>-security-extended.qls`), проверять `codeql resolve queries`.

Сборочные зависимости nginx: `libpcre2-dev zlib1g-dev libssl-dev` (+ `build-essential`).

## Перехват сборки (C/C++)

```bash
cat > build.sh <<'EOF'
#!/bin/bash
set -e
./configure --with-http_ssl_module ...   # ровно флаги из nginx -V продукта
make -j"$(nproc)"
EOF
chmod +x build.sh

export PATH=~/<проект>/tools/codeql:$PATH
codeql database create work/db --language=cpp --command="./build.sh" \
  --overwrite 2>&1 | tee work/create.log
```

Особенности, которые ломают прогон:

- `--command` выполняется в текущем каталоге вызова; для autotools заходить в каталог
  исходников или писать `cd <src> && ./build.sh`.
- `configure` создаёт `objs/Makefile` и компилирует пробники — трассировщик видит их тоже;
  это нормально.
- Признак успешного извлечения — `Successfully created database` и непустой список файлов
  в диагностике. Строка `no source code seen` означает, что сборка не состоялась.
- Для большой сборки запускать фоном с уведомлением: таймаут инструмента рвёт прогресс,
  а база пишется в `<db>/` не атомарно.
- `--with-http_v3_module` требует OpenSSL ≥ 3.5 (QUIC API); в Ubuntu 24.04 системный 3.0.13
  и configure падает. Собирать OpenSSL нужной версии отдельно и подключать через
  `-I<prefix>/include -L<prefix>/lib -Wl,-rpath,<prefix>/lib`, но не `--with-openssl=<path>`:
  иначе исходники OpenSSL компилируются в базе и засоряют результаты.
- gcc Ubuntu по умолчанию определяет `_FORTIFY_SOURCE=3`; продуктовый `-D_FORTIFY_SOURCE=2`
  при `-Werror` в nginx даёт «redefined [-Werror]». Ставить `-U_FORTIFY_SOURCE` перед `-D`,
  а не отключать `-Werror`.
- `scanned N out of M` не означает потерю файлов: M включает сгенерированный
  `objs/ngx_modules.c` (у nginx 1.30.2 — 260 `.c` + 135 `.h` + 1 = 396, N = 216 TU + 105
  заголовков = 321). Заголовки из `objs/` в подсчёт не включать.
- `security-extended` на nginx с перехватом даёт около 9 срабатываний; расхождение с отчётом
  без сборки объясняется исключением `src/os/win32` — там была половина прошлых срабатываний.

## Другие языки

Режимы создания базы различаются — проверять `codeql database create --help` и
`codeql resolve languages` конкретной версии:

| Язык | `--language` | Захват | Что фиксировать в отчёте |
|---|---|---|---|
| C/C++ | `cpp` | `--command` (ручная сборка) или `autobuild` | флаги продукта, компилятор, единицы трансляции |
| Java/Kotlin | `java` | сборка maven/gradle или режим без сборки | версия JDK, режим (сборка / без сборки) и его ограничение |
| C# | `csharp` | `dotnet build` или режим без сборки | версия SDK, режим |
| Go | `go` | `autobuild` / `go build` | GOOS/GOARCH, теги сборки |
| JavaScript/TypeScript | `javascript` | сборка не нужна | список путей, исключённые `node_modules`, версия |
| Python | `python` | сборка не нужна | корни импорта, исключённые venv/tests |
| Ruby | `ruby` | сборка не нужна | список путей |
| Swift | `swift` | `xcodebuild`/`swift build` | toolchain, схема сборки |

Для интерпретируемых языков «перехват сборки» заменяется точным списком поставляемых файлов:
покрытие доказывается списком, а не режимом захвата. Режим без сборки (build-mode none)
допустим, но ограничение (нет сгенерированного кода, нет инстанцированных шаблонов) пишется
в README явно.

## Анализ

```bash
codeql database analyze work/db \
  codeql/cpp-queries:codeql-suites/cpp-security-extended.qls \
  --format=sarif-latest --output=work/sast.sarif --threads="$(nproc)" \
  2>&1 | tee work/analyze.log
```

Ресурсы: nginx (≈250 тыс. строк C/H) на 8 vCPU / 16 ГиБ укладывается; анализ идёт десятки
минут, память — единицы ГиБ. Если начался OOM — уменьшить `--threads`, а не добавлять
RAM вслепую.

## Артефакты для сдачи

| Что | Откуда |
|---|---|
| журнал создания БД, трассировки | `create.log` + `<db>/log/` (файлы трассировщика и экстрактора; имена проверить на конкретной версии) |
| журнал анализа | `analyze.log` |
| журнал ошибок извлечения | stderr `create` + `<db>/log/` → сводка `extraction-summary.md` (обработан / не обработан / почему) |
| машиночитаемые результаты | `sast.sarif` (+ опционально `--format=csv`) |
| перечень детекторов | `runs[].tool.driver.rules` из SARIF; полный список включённых — `codeql resolve queries <suite>` |
| конфигурация | `build.sh`, `nginx -V` (или манифест продукта), `config.log`, `objs/Makefile`, версии CLI и паков |

Выгрузка детекторов из SARIF (stdlib, работает и для чужих SARIF):

```python
import json, csv
r = json.load(open('sast.sarif'))['runs'][0]
rules = {x['id']: x for x in r['tool']['driver']['rules']}
counts = {}
for res in r['results']:
    counts[res['ruleId']] = counts.get(res['ruleId'], 0) + 1
with open('rules.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['id', 'name', 'severity', 'precision', 'tags', 'findings'])
    for rid, rule in sorted(rules.items()):
        p = rule.get('properties', {})
        w.writerow([rid, rule.get('name', ''), p.get('security-severity', ''),
                    p.get('precision', ''), ';'.join(p.get('tags', [])), counts.get(rid, 0)])
```

## Повторный прогон на новой версии компонента

- Новый тарбол (или новый коммит) — новая база: старую не переиспользовать, даже если
  конфигурация та же — номера строк и состав файлов меняются, и разметка перестаёт совпадать.
- Разметку прошлой версии переносить только после трёх проверок: то же правило, тот же
  фрагмент кода с `файл:строка` в новой версии, те же условия достижимости/сборки.
- Изменения в таблице показывать построчно (было/стало), а не «обновили отчёт»: проверяющие
  сверяют версии между собой.
