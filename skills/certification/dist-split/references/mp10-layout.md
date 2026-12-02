# Разбор архива MP10 (пример: pt_MP10-Application_distro_28.0.49603)

Структура повторяется между версиями; размеры и номера версий — только для сверки, не для расчётов.

## Верхний уровень (1641 член, 24,25 ГиБ)

| Каталог | Объём | Что это |
|---|---|---|
| `MP10-Application_<ver>/` | 8,75 ГиБ | ядро платформы: `pt_core`, `pt_rmqmessagebus`, `pt_ucs`, `pt_feeds`, агенты linux/windows, `pt_vm`, `pt_hcc`, `pt_documentation`, `packages/` |
| `Siem-Application_100.2.6199/` | 6,52 ГиБ | `pt_siemcore`, `pt_siemserver-linux`, `pt_siemserver-windows`, `pt_siemstorage`, `pt_eventstorage`, `pt_retrocorrelator`, `packages/` (SDK) |
| `MC-Application_102.6.26512/` | 4,14 ГиБ | management&configuration: `pt_managementandconfiguration`, `pt_observability`, `pt_sqlstorage`, `pt_grafana`, `pt_logconnector`, `pt_communication` |
| `Bad-Application_28.1.1576/` | 1,74 ГиБ | `pt_bad`, `pt_bad-core` — входит в SIEM-сборку |
| `KB-Application_28.0.7320/` | 1,25 ГиБ | `pt_kb` |
| `os_packages/` | 1,23 ГиБ | deb/rpm для astra, debian, redos (`common_OS-Packages`) |
| `Deployment-Application_2.10.10695/` | 0,48 ГиБ | `pt_deployer` |
| `DeployerDaemon-Application_1.0.56/` | 0,13 ГиБ | демон деплоера |
| `deploy_manifests/` | КБ | `SIEM-Elasticsearch-AIO-*`, `SIEM-LogSpace-AIO-*`, `SIEM-VM-HCC-*`, `VM-AIO-RU.yaml` |
| `tools/`, `windows_ca/` | КБ | `checksum-tool*.deb`, `whiptail`; CA для виндовых агентов |
| `install-aio.sh`, `install_all_role_packages.sh` | КБ | скрипты установки |

## Что означает «только SIEM»

По `deploy_manifests/SIEM-*.yaml` SIEM ставит четыре приложения:
- `MP10-Application`: `Core`, `RmqMessagebus`, `AgentLinux`
- `MC-Application`: `ManagementAndConfiguration`, `Observability`, `LogConnector`, `SqlStorage`
- `KB-Application`: `KB`
- `Siem-Application`: `SiemCore`, `SiemServer`, `SiemStorage`

`VM-AIO-RU.yaml` ставит `Hcc` и `Vm` из `MP10-Application` — единственное, что в комплекте
относится к MaxPatrol VM. Ссылки на artifact-имена и сборки — в `pt_minidistro_config.yaml`
(`mini_distributions.MP-VM-SIEM_distro`, `individual_archives`, `exceptions`).

## Windows-компоненты (выносятся и исключаются из архива)

| Член архива | Содержимое |
|---|---|
| `MP10-Application_*/pt_siemserver-windows_*.tar.gz` | `MPXSiemSetup_<ver>.exe` (в конфиге — `pt_siemserver_light`) |
| `MP10-Application_*/pt_agent-windows_*.tar.gz` | `MPXAgentSetup_<ver>.exe` |
| `MP10-Application_*/pt_agent-gen2-windows*.tar.gz` | `AgentGen2Setup.<ver>.exe` |
| `Siem-Application_*/packages/evt-sdk.<ver>-windows.tar.gz` | `*.exe`, `*.dll`, `cli/` — 36 файлов SDK |
| `Siem-Application_*/packages/PTSIEMSDK_GUI.<ver>.tar.gz` | `packages/build-tools/release-*/*` с `*_win_amd64.pyd`, `VCRUNTIME140.dll` |
| `MP10-Application_*/packages/AuditExtensionSDK.<ver>.zip` | `run_extension.cmd`, `run_scan.cmd` (рядом лежит `AuditExtensionSDKLinux` — его оставить) |
| `MP10-Application_*/packages/GuardantActivationWizard.exe` | мастер активации лицензии (`guardant-activation-wizard-exe`) |
| `windows_ca/windows-selfsigned-default-<year>.crt` | `legacy_windows_ca` |

## Документация

`pt_documentation_<ver>.tar.gz` → `Documentation/{SIEM,MaxPatrol10,VM,HCC}/{en-US,ru-RU}/*.pdf`.
Нарезка по `destination` из конфига: SIEM→`SIEMdoc`, MaxPatrol10→`MaxPatrol10doc`,
VM→`VMdoc`, HCC→`HCCdoc`. «Только SIEM» = SIEM + MaxPatrol10.

## Инструменты проверки

```bash
# список членов и разбор кодом
tar -tvf distro.tar > list-tv.txt
# состав вложенного архива без распаковки
tar -xOf distro.tar "Siem-Application_*/packages/evt-sdk.1.1.2826-windows.tar.gz" | tar -tzf -
# состав zip внутри tar
tar -xf distro.tar "MP10-Application_*/packages/AuditExtensionSDK.0.1.98.zip" && unzip -l <zip>
```
