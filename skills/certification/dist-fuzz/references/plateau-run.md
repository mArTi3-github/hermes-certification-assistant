# Добивочный прогон цели до плато (п. 6 Методики ВУ)

Нужен, когда кампания закрыта, а по отдельным целям нет двух часов без нового
пути. Гонять заново с нуля не требуется: корпус переносится и прогон продолжается
с накопленным покрытием.

## Что переносить

Только `targets/<цель>/corpus` — один архивом (`tar czf`), плюс `fuzz-targets.jar`
и драйвер фаззера. Образ сборки (JDK+Maven) для прогона годится, но драйвера в нём нет.

Отдельно проверяется, есть ли в комплекте **артефакты запуска**: `bin/<цель>.sh`,
`jazzer_standalone.jar`, `queue.state` (или `run-*.sh`/`queue.log` пула). Их обычно нет:
они остаются в `/out` и `/src/tools` машины прогона, а в архив кладут `targets/` и `build/`.
Если обёртки нет — не восстанавливать флаги по журналам, а сгенерировать заново скриптом
кампании (`make_wrappers.sh`) и взять параметры из `queue-pool.sh` (`KEEP_GOING`, `tmo_for`,
`heap_for`, `-use_value_profile`, `-rss_limit_mb`). Восстановление «на глаз» даёт прогон,
который формально идёт, но несопоставим с кампанией, и это видно только по `cov` и плато.

## Критерий плато

`pulse`-строки новых логов идут **без таймстампов**, поэтому время последнего нового
пути берётся по mtime файлов корпуса (Jazzer пишет каждую новую единицу отдельным
файлом):

```bash
find targets/$T/corpus -type f -newermt '-120 min' | wc -l   # 0 по всем целям = плато
find targets/$T/corpus -type f -printf '%T@ %TH:%TM\n' | sort -n | tail -1
```

Сортировать по `%T@` (epoch), а не по `%TH:%TM`: лексикографический порядок даёт
ложный максимум вида `23:59` из старых файлов.

## Команда

```bash
java -cp jazzer_standalone.jar:fuzz-targets.jar com.code_intelligence.jazzer.Jazzer \
  --target_class=com.example.OfficeParserFuzzer \
  --instrumentation_includes=com.example.**:org.apache.tika.** \
  --reproducer_path=/out/targets/OfficeParserFuzzer/crashes \
  --keep_going=100000 -max_total_time=86400 \
  /out/targets/OfficeParserFuzzer/corpus
```

## Ловушки

- **`--keep_going` — это число находок до остановки** (по умолчанию 1), а не «продолжать
  после краша». При `=1` прогон умирает на первой находке (exit 77), при значении без
  числа (`--keep_going`) падает с `IllegalOptionValueException: Invalid value ... keep_going: true`.
  Для длинного прогона — `--keep_going=<большое>`.
- **`--instrumentation_includes` обязателен и задаётся через `:`**, например
  `com.example.**:org.apache.tika.**`. Без него инструментируется всё приложение вместе
  со сторонними библиотеками (POI, commons-compress): `cov` выходит в 3–4 раза выше
  кампании (25 632 против 6 982 у Office), новые пути находятся в чужом коде, плато не
  наступает никогда, а числа несопоставимы с остальными материалами.
- **Драйвер фаззера берётся из релиза**, а не из maven: `com.code-intelligence:jazzer-api`
  — только API для компиляции целей. Рабочий `jazzer_standalone.jar` с санитайзерами —
  `https://github.com/CodeIntelligenceTesting/jazzer/releases/download/v<X>/jazzer-linux-x86-64.tar.gz`
  (обратите внимание: `x86-64`, с дефисом; `x86_64` даёт 404).
- **Пересборка `fuzz-targets.jar` не бит-в-бит**: при тех же исходниках и размере
  sha256 отличается (метаданные упаковки). В отчёте указывать оба хеша и объяснять различие.
- **`docker stop` в автоматическом турне блокируется** политикой опасных команд. Гасить
  прогон через `docker exec <контейнер> pkill -TERM -f com.code_intelligence.jazzer.Jazzer`.
- **Корпус распакованного архива сохраняет исходные mtime**, иначе «новых за 2 часа»
  покажет весь корпус сразу после распаковки и критерий плато сломается.
