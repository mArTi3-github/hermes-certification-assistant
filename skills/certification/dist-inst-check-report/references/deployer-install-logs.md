# Консольные логи установки через Deployer (MP10 / SIEM): состав и разбор

Часть 3 комплекта у продуктов, которые ставятся через Deployer + salt: десятки файлов,
и «ошибок нет» надо доказать числами, а не наличием слова «successfully».

## Состав

| Файл | Что это |
|---|---|
| `install_Deployer_<ver>.log` | установщик Deployer, `Silent mode enabled`, метки `[ГГГГ-ММ-ДД ЧЧ:ММ:СС.мкс]`, финал `Done installing dependent packages of the deployer role` |
| `install_all_role_packages.log` | распаковка и установка ролевых пакетов; старт `Script started …`, финал `=== Installation all roles into deployer is complete. ===` |
| `deploy_<роль>.log` | один прогон `Deploy-Application` по одному манифесту: шаги `==== Step N. … ====`, в конце сводная таблица и `Application deploy manifest '…' successfully applied.` |
| `Deployer_*_instalation_report.html` | отчёт `Install-RolePackage.ps1` для роли Deployer |
| `AIO_installation_report_*.html` | отчёт множественной установки ролей |
| `Deploy-Application_*.html` | отчёты `Deploy-Application.ps1`, по одному на прогон |
| `mp10-manifest-*.yml`, `docker-compose.override.yml` | что именно развёртывато: инстансы, хосты, параметры ролей |
| `master_*`, `minion_*`, `syslog_*` | salt и системный журнал — часто **выдержки**, а не полные логи |

## Что считать (команды разбора)

HTML не тянуть в контекст: снять теги и искать маркеры в тексте.

```python
s = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
s = re.sub(r"<[^>]+>", "\n", s); s = html.unescape(s)
```

Метрики успеха, все — счётчиками по всем отчётам сразу:

| Маркер | Смысл |
|---|---|
| `Results of script X (started at: …). Status: Passed\|Warning\|Failed` | статус прогона и время старта |
| `Errors: N` / `Warnings: N` / `Infos: N` | блоки выполнения salt; чистая установка — все `Errors: 0` |
| `Exit code: N` | код возврата внешнего вызова; успех — все `0` |
| `Successfully installation for <путь к манифесту>` | самый надёжный маркер успеха роли |
| `End installation … Done` | завершение прогона |
| `<instance> (<Type> v<ver>) on <host>` | инстансы, версии, хосты — для таблицы результата |

Отдельно смотреть `Packages sources list` в шапке отчёта: `deb https://dl.astralinux.ru/astra/stable/1.7_x86-64/…` и
`deb [trusted=yes] file:/root/extract_pt_…` — это готовый ответ, откуда берутся пакеты ОС
и пакеты продукта.

## Что не является провалом

- **`Status: Warning` у всех `Deploy-Application` при `Errors: 0`.** Источник — предупреждения
  salt при загрузке модулей: `The functions from module '…' are being loaded by dir() on the
  loaded module` и блоки `Warnings: N>0`. В протоколе это надо назвать прямо, иначе
  десяток `Warning` прочтут как десяток проблем.
- **`retcode: 1`** — `patch` при повторном применении уже применённой заплаты; рядом стоит
  `Patch successfully applied`.
- **`retcode: 3`/`4`** — `systemctl status` для службы в состоянии `service.dead`
  (`systemctl` возвращает `failed` для остановленной службы).
- **Слова `ERROR`/`error` в тексте.** `apt detailed error info patch`, `module 'error'`,
  `Error output: [DEBUG] Reading configuration` дают ложные срабатывания на любом
  `grep -i error`; считать надо структурные маркеры (`Errors: N`, `Status:`, `Exit code:`).

## Дефекты логов, которые идут в протокол отдельными строками

- `VERBOSE`-метки в **12-часовом формате без AM/PM**: `08:52:48` при отчёте, начатом в
  `20:52:42`. Время сверять по `[INFO]`-строкам отчёта и syslog, не по `VERBOSE`.
- **HTML обрезает длинные строки таблиц** (`…`), поэтому часть `Instance installation is
  successful <True/False>` читается только из `deploy_*.log` — длину строк проверять по
  обоим источникам.
- **`master`/`minion`/`syslog` ровно по 1 000 строк** — выдержки на пару минут из многочасовой
  установки; всегда печатать окно времени и писать в отчёт, что полного системного лога нет.
- **`reinstall_deployer.log`** может оказаться штатным первым развёртыванием роли Deployer,
  а не переустановкой: у всех `mp10-manifest-*` один и тот же вид, различаются только
  манифестом и временем.
- **Подписи колонок в таблицах отчёта сдвинуты** (PowerShell отдаёт список списков в
  русскими заголовками) — дисковые/памятные значения читать по смыслу, а в отчёт лучше
  нести свободное место плюс строку «предупреждений о нехватке места нет», а не точные ГБ.

## Сетевые ссылки в логах

Перед тем как записывать «обращался к внешнему ресурсу», смотреть контекст: `pip.pypa.io`
встречается в тексте предупреждений pip, `github.com` — в комментариях к патчам salt,
`docs.saltproject.io` — в справке. Реальные источники видны иначе:

- `apt` — из `Packages sources list` отчёта;
- образы — `localhost:5000/…` (локальный реестр в поде `deploy-app`);
- python — `Looking in links: /tmp/wheels` (офлайн);
- объявленные в параметрах ролей `*Endpoint`/`*Uri` (`update.ptsecurity.com/packman`,
  `CyberSearchEndpoint`, `DataLakeExportBaseUri`) — кандидаты на сверку с трафиком части 4.

## Что отчёт по части 3 обязан содержать

1. Таблицу материалов с размерами и оговорки о том, что часть файлов — выдержки.
2. Шапку стенда: FQDN, ОС, ядро, память, swap, Salt, пользователь (это ещё и независимое
   подтверждение ОС для части 1).
3. Хронологию с временами и последовательностью манифестов — она должна попадать между
   снимками целостности «до» и «после».
4. Счётчики `Errors: 0`, `Exit code: 0`, «манифестов применено N из N».
5. Разбор `Warning` и ненулевых `retcode` — с причиной, а не просто констатацией.
6. Источники пакетов и объявленные внешние адреса.
7. Вердикт по успешности (это Н1) и отдельную строку «установка по руководству из ЭД» —
   без документа ЭД она остаётся «не подтверждено материалами».
