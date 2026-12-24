---
name: stand-crc
description: "Съём КС исполняемых файлов продукта на тестовом стенде."
version: 1.1.0
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [fstek, сертификация, crc, gostsum, sha256sum, docker, стенд, appsec]
    category: certification
    related_skills: [stand-ftest, dist-crc]
---

# Контрольные суммы продукта на тестовом стенде

## When to Use

- Нужны эталонные КС (`gostsum`/`sha256sum`) продукта на тестовом стенде ФСТЭК.
- Повторная проверка неизменности продукта по готовым эталонным `.crc`.

Два независимых вида съёма — их можно делать вместе или по отдельности, спрашивай/уточняй, какой нужен:

| Часть | Что считаем | Скрипт | Нужен docker |
|---|---|---|---|
| **A** | исполняемые файлы продукта на хосте (`/opt/...`) | `crc_calc.sh` | нет |
| **B** | исполняемые файлы внутри запущенных контейнеров | `crc_calc_docker.sh` | да |

Скрипты лежат в самом скилле в `scripts/` и запускаются **на стенде** (скопировать через `stand.sh put` или `scp`):

| Файл | Назначение |
|---|---|
| `scripts/crc_calc.sh` | часть A — КС исполняемых файлов на хосте |
| `scripts/crc_calc_docker.sh` | часть B — КС исполняемых файлов в контейнерах |
| `scripts/stand.sh` | доступ к стенду по роли: `run \| put \| get \| ip <role>` |
| `scripts/mk_images_list.py` | сборка `product_images.list` по инвентарю контейнеров/образов |

Если заказчик прислал собственные копии `crc_calc*.sh` (в общей папке `stand.crc/`) — можно использовать их вместо вложенных. Креды — в `stand_info.txt` (`ssh access: root/<пароль>`); пароль не хардкодить:

```bash
SSHPASS=$(awk -F'root/' '/ssh access/{print $2}' stand_info.txt | tr -d ' \r\n')
sshpass -e ssh -o StrictHostKeyChecking=accept-new root@<ip>
```

Локально нужен `sshpass` (`sudo apt install -y sshpass`) — в базовом образе его нет. Общая папка хоста — `/mnt/hgfs/ubuntu-hermes-shared-folder` (если пусто: `sudo vmhgfs-fuse .host:/ /mnt/hgfs -o allow_other -o uid=1000 -o gid=1000`).

Общее для обеих частей: утилиты `gostsum`, `sha256sum`; `file` и `xargs` нужны, когда скрипт сам строит список исполняемых файлов. Ставятся: `apt install gostsum coreutils binutils findutils`. Долгие прогоны запускать через `setsid nohup ... > run.log 2>&1 < /dev/null &` — иначе ssh-сессия висит и обрывается.

## Входные данные

- `stand_info.txt` — IP стенда и строка `ssh access: root/<пароль>`; для нескольких стендов — по файлу в подпапке-роли.
- Каталоги продукта × `product_directories.list` — либо сам файл, либо список каталогов, из которого его собрать (обычно `/opt` или конкретные подпапки продукта). Файл всегда должен быть в каталоге эталонов (`reference/`).
- Для части B: список образов (`product_images.list`) заказчик может не давать — он собирается на стенде из запущенных контейнеров (шаг 2 части B).
- Имя продукта и версия для `-p` / `--product-version` — **спросить у пользователя, запустившего скилл** (точную версию не угадывать и не подменять значением, вычисленным на стенде без его подтверждения).
- Режим: первичный съём эталонов (`--generate-references` / `--add-missed-references`) или повторная сверка по готовым `.crc`/`.files`.

---

## Часть A — исполняемые файлы на хосте (`crc_calc.sh`)

1. `mkdir -p ~/test/stand.crc_host/reference`; скопировать `crc_calc.sh` в `~/test/stand.crc_host/`, `product_directories.list` — в `reference/`, `chmod +x ./crc_calc.sh`.
2. Первый прогон (создание эталонов) — **обязательно** с `--generate-references`:
   ```bash
   cd ~/test/stand.crc_host && setsid nohup ./crc_calc.sh -o ./results -a gostsum,sha256sum \
     -p <product> --product-version <ver> -r ./reference --generate-references \
     --crc-calc-type executables > run.log 2>&1 < /dev/null &
   ```
   Где `<product>` — имя продукта, `<ver>` — его версия (например `myprod 1.2`).
3. Контроль: `tail run.log`, `grep -c "^Total files" run.log`, `wc -l results/crc_calc_results/*/*.crc`; финал — строка `CRC calculation is done`.
4. Результат: `reference/<product>_<ver>.files`, `reference/gostsum/<product>_<ver>_gostsum_reference.crc`, `reference/sha256sum/...`. Скачать и сверить `sha256sum` локальной и стендовой копий.

### Подводные камни A

- **Без `--generate-references` скрипт молча выходит**: `Error: File with product files list ('./reference/<product>_<ver>.files') not found` — в этом режиме он только сверяет с готовым эталоном. Первый прогон на стенде — всегда с флагом; повторные (контроль неизменности) — без него.
- `-o PATH` — родитель: фактически пишет в `PATH/crc_calc_results/<algo>/`.
- Скрипт при старте делает `rm -rf` на `OUTPUT_DIR` и `tmpdir` — прошлые результаты пропадут, сохранять заранее.
- Список файлов строится `find | xargs -P nproc | file` по каталогам из `product_directories.list` (ориентир: `/opt` ≈ 86k файлов, ~7 мин на 8 vCPU), затем два последовательных цикла КС (ориентир: ~10k исполняемых файлов ≈ 8 мин).
- `pgrep -f crc_calc.sh` из ssh-команды ложно срабатывает на собственную командную строку — проверять по `ps -eo pid,cmd` или по финальной строке лога.
- Пути в `.crc` абсолютные (`/opt/...`) — файлы валидны только при той же раскладке продукта.

---

## Часть B — исполняемые файлы в docker-контейнерах (`crc_calc_docker.sh`)

Если на стенде нет запущенных контейнеров — часть B неприменима, делай только A и скажи об этом.

1. `mkdir -p ~/test/stand.crc_docker_host/reference`; скопировать `crc_calc_docker.sh` в `~/test/stand.crc_docker_host/`, `chmod +x`.
2. **Собрать актуальный `reference/product_images.list`** — по одному образу в строке, формат `[REGISTRY/]IMAGE_NAME[:TAG]`, как в примере заказчика. Источник — сами запущенные контейнеры:
   ```bash
   docker ps -q | while read c; do printf '%s\t%s\t%s\n' "$c" \
     "$(docker inspect -f '{{.Config.Image}}' $c)" "$(docker inspect -f '{{.Image}}' $c)"; done
   docker images --format '{{.Repository}}:{{.Tag}}\t{{.ID}}'
   ```
   Сопоставить контейнер → image ID → repository:tag; в список берётся только то, что соответствует **запущенному** контейнеру (образы без контейнеров не включать, `<none>` отбрасывать).
3. Проверить разрешимость каждого имени (ровно как делает скрипт, иначе контейнер будет «не найден»):
   ```bash
   while read n; do id=$(docker images --format '{{.ID}}' "$n"); \
     printf '%-70s id=%-14s running=%s\n' "$n" "${id:-NONE}" \
     "$(docker ps --filter="ancestor=$id" --format '{{.ID}}' | wc -l)"; done < reference/product_images.list
   ```
   Каждая строка должна дать непустой `id` и `running>=1`. Требуется root или членство в группе `docker`.
4. Прогон (создание эталонов — `--add-missed-references`):
   ```bash
   cd ~/test/stand.crc_docker_host && setsid nohup ./crc_calc_docker.sh -a gostsum,sha256sum \
     -m export -r ./reference --add-missed-references \
     -o ./results_docker > run.log 2>&1 < /dev/null &
   ```
   `-m export` не включает содержимое маунтов (в отличие от `-m cp`) и меньше ест RAM.
5. Контроль: `grep -c "^Processing docker container" run.log` (= числу контейнеров), `grep -c Error run.log` (= 0), количество файлов в `reference/{gostsum,sha256sum,file_lists}` (по файлу на образ). Для каждой пары убедиться, что число строк в `.files` = числу строк в `.crc`.
6. Результат: `reference/file_lists/<image>_<tag>.files`, `reference/<algo>/<image>_<tag>_<algo>_reference.crc` (имя образа с `/`,`:`,`.` → `_`, плюс `_1_` при нескольких контейнерах от одного образа).

### Подводные камни B

- `product_images.list` — не список контейнеров, а список **образов**; имя обязано совпадать с `docker images`. Имя из `docker ps` (`{{.Image}}`) — это алиас, которым создавался контейнер, и его может не быть среди репозиториев `docker images`; мост — image ID из `docker inspect -f '{{.Image}}'`. Неразрешимое имя даёт `Error: There are no running containers created from the image "..."` и пропуск образа без падения скрипта.
- Образы в `docker images`, у которых нет запущенных контейнеров, в список включать не надо — это шум и лишние ошибки (в одном из прогонов таких было 9 из 31).
- Без `--add-missed-references` отсутствующий эталон даёт `Error: Reference list of files for this container not found` и контейнер **молча пропускается** (`continue`) — легко получить неполный комплект.
- `--add-missed-references` дополняет только **отсутствующие** эталоны; существующие лишь сравнивает (`Success`/`Warning`) и не перезаписывает. Чтобы пересоздать эталон — удалить старый файл в `reference/<algo>/` и в `reference/file_lists/`.
- Пути в `.crc` относительные, с префиксом `./tmpdir/cur_container_exported_files_dir/...` (чистка путей в скрипте закомментирована). Это нормально: сравнение работает при повторном прогоне тем же скриптом, но по этим путям нельзя искать файлы на хосте.
- `-o PATH` — снова родитель (`PATH/crc_calc_docker_results/<algo>/`); если в команде написать `-o ./results_docker`, каталог вложится внутрь рабочей папки — безвредно, но выкладывать результаты надо из реального пути.
- Экспорт идёт последовательно по контейнерам (`docker export` + `tar -xf` + `file` по всем файлам): ориентир — 22 контейнера / ~5 ГБ ≈ 11 мин на 8 vCPU; пик по диску = размер крупнейшего контейнера (в `tmpdir`, чистится после каждого).
- Скрипт сам вычисляет `REGISTRY_ADDRESS` по плейсхолдеру `<REGISTRY_ADDRESS>`; если в списке его нет, значение не используется — можно не задавать `--registry_address`.

---

## Несколько стендов сразу

Когда стендов несколько (узлы одного продукта или разные продукты), их можно сканировать параллельно: стенды независимы, части A и B на разных машинах можно вести одновременно — агент сам раскладывает работу по стендам и опрашивает статусы одним циклом.

1. В локальной папке на каждый стенд — своя подпапка с `stand_info.txt` и `product_directories.list`; имя подпапки = роль стенда (задаёт пользователь, например `node1`, `node2`, `web`, `db`). Если стенд один — файлы можно держать в корне папки, роль `root`.
2. Доступ — обёртка `scripts/stand.sh` (`run|put|get|ip <role>`), пароль читается из `stand_info.txt`:
   `bash scripts/stand.sh run node1 'docker ps -q | wc -l'`, `bash scripts/stand.sh put node1 ./crc_calc.sh /root/test/...`, `bash scripts/stand.sh get node1 /root/a_node1.tgz ./`
3. Подготовить все стенды, запустить часть A на всех, опрашивать статусы одним циклом `for r in ...` (по одному ssh на стенд в итерации — это секунды). Когда A завершилась на конкретном стенде, сразу запускать там B.
4. Инвентарь контейнеров снимать в файл (`<role>_docker.txt`), список образов строить `scripts/mk_images_list.py <inventory>` — он сам отбрасывает `<none>` и образы без запущенных контейнеров и ругается в stderr, если имя из `docker ps` не разрешается в `docker images`.
5. Временные tar-архивы на стендах (в `/root`) после скачивания удалять.

Раскладка локально — подпапка на стенд, чтобы не смешивать одинаковые имена файлов:

```
<role>/gostsum/, <role>/sha256sum/, <role>/<product>_<ver>.files   # часть A
<role>/docker/{gostsum,sha256sum,file_lists,product_images.list}   # часть B
```

### Подводные камни мультистендового прогона

- **Запуск `setsid nohup ... &` через ssh вешает канал**: ssh ждёт EOF и вызов обрывается по таймауту (наблюдалось на 90–180 с). Оборачивать запуск в `timeout 25`, а прогресс проверять отдельным вызовом (иначе теряется и вывод, и подтверждение, что процесс пошёл).
- Если имя продукта и версия на всех стендах одинаковые, `-p <product> --product-version <ver>` даёт одинаковые имена эталонов (`<product>_<ver>_gostsum_reference.crc`) — различаются они только папкой стенда, в один каталог не сваливать.
- Набор каталогов в `product_directories.list` на разных узлах разный: у одного узла хостовых исполняемых файлов может быть всего несколько (остальное — в контейнерах), у другого продукт размазан по нескольким каталогам под `/opt` — тогда в список пишут общий родитель (`/opt`), а не конкретную подпапку. Проверять фактическую раскладку на стенде, а не копировать список с другого узла.
- Время прогона сильно зависит от узла: узел с ~67k файлов в `/opt` — ~6–7 мин на обход и КС, узел с ~17 контейнерами добавляет ещё ~10 мин, узел с единичными файлами укладывается в минуту. Не полагаться на одинаковое время по стендам.
- **Не на всех стендах есть docker**: если продукт ставится пакетом и контейнеров не предполагает, docker может быть вообще не установлен — проверять `command -v docker`, а не только `docker ps -q | wc -l`; часть B там просто пропускается и это не ошибка. На стендах со смешанным составом (продукт + сервисные контейнеры: мониторинг, трейсинг и т.п.) набор контейнеров может меняться между прогонами — список образов всегда собирать заново.
- Имя продукта и точная версия для `-p`/`--product-version` **спрашиваются у пользователя, который запускает скилл**: не угадывать и не брать молча со стенда. Значение со стенда (файл версии в каталоге установки, `dpkg-deb -f <пакет>.deb Package Version`, `rpm -q <пакет>`) можно предложить как вариант, но использовать только после подтверждения пользователем. Версия с точками в имени (например `1.2.332`) попадёт в имя `.files`/`.crc` — это норм, но при переименовании потом менять все три файла согласованно.
- `stand_info.txt` может содержать `ip:` в нижнем регистре — `scripts/stand.sh` разбирает регистронезависимо.

---

## Выкладка результатов локально

Не смешивать две части в одной папке — у них одинаковые имена `gostsum/` и `sha256sum/`:

```
stand.crc/gostsum/, stand.crc/sha256sum/, stand.crc/<product>_<ver>.files   # часть A
stand.crc/docker/{gostsum,sha256sum,file_lists,product_images.list}          # часть B
```

Передавать целиком `tar czf refs.tgz gostsum sha256sum file_lists product_images.list` + `scp`, затем сверять `find ... | xargs sha256sum` на обеих сторонах (diff должен быть пустым).
