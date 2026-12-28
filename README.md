# PS5 Jailbreak Installer — macOS (Apple Silicon)

macOS-сборка установщика **PS5 Jailbreak Installer v1.1** (`PS5JailbreakSetup.app`): тот же GUI и тот же
функционал, что у Windows-версии с 4PDA (пост #29118 / #29165, архив от 28.12.2026), плюс **режим «Служба» без Docker
для macOS** — его в оригинале не было.

## Два режима

При первом запуске установщик спросит «Как запускать PS5 Jailbreak?». Переключить можно потом в левом меню.

| | **Служба macOS** (без Docker) | **Docker** |
|---|---|---|
| Что нужно | ничего дополнительно | Docker Desktop |
| Права | обычный пользователь, **без пароля администратора** | — |
| Где работает | только этот Mac | этот Mac или удалённый Linux-сервер по SSH |
| Обновления ElNino/PM NG/kstuff/ShadowMountPlus | да | да |
| Обновление PS5Upload | вместе с установщиком | в окне «Обновления» |
| Порт DNS | 53 | 53 |

## Быстрый старт — режим «Служба macOS» (рекомендуется, Docker не нужен)

1. Убедитесь, что в меню слева выбран режим **Служба** (кнопка в блоке «Режим»).
2. Впишите **IP PlayStation 5** (Настройки PS5 → Сеть → Состояние подключения). IP Mac подставляется сам.
3. Нажмите **«Установить службу»**. Установщик создаст `~/Library/LaunchAgents/com.ps5jailbreak.native.plist`
   и запустит локальную службу: DNS (53), HTTP/HTTPS (80/443) и PS5Upload (19113).
4. На PS5: `Настройки → Сеть → Настройки сети → Настроить подключение → DNS вручную` = **IP Mac** (второй DNS оставьте пустым).
5. На PS5: `Настройки → Руководство пользователя` → должна открыться страница ElNino.
   При ошибке `P12FD_ENTRY_MISS` перезагрузите PS5 и повторите.
6. После цепочки нажмите **«Установить ElNino на PS5»**, перезагрузите PS5 и запустите **ElNino eymenhuda's Fork**.
7. В обычной работе: включаете PS5 → запускаете ElNino → через 10–20 секунд открываете
   `http://IP_MAC:19113` (кнопка «Открыть PS5Upload») — kstuff, ShadowMountPlus и helper уходят сами.

Кнопки состояния: «Установить службу» → «Остановить» / «Открыть PS5Upload» / «Установить ElNino на PS5»;
в блоке «Дополнительно» → «Удалить службу». «Удалить службу» убирает LaunchAgent, сертификат и логи;
`downloads/`, `pkgs/` и `native-data/` сохраняются.

> Служба не требует администратора: macOS разрешает обычному пользователю слушать порты 53/80/443
> на адресе `0.0.0.0` (DNS при этом отвечает IP из настроек). Конфликты с системным DNS у macOS нет
> (mDNSResponder на 53 не висит).
> Служба запускается как LaunchAgent ‎(внутри сессии пользователя) и автоматически поднимается
> при входе в систему (RunAtLoad + KeepAlive).

## Режим Docker (как в оригинале)

Нужен Docker Desktop для Apple Silicon (`brew install --cask docker`) и запущенный Docker. Локальный стек и
удалённые Linux-серверы по SSH работают так же, как в Windows-версии — см. `docs/INSTALLER.md` и встроенную справку.

## Что ещё делает macOS-сборка

- **Интерфейс как в upstream v1.1**: тёмный сайдбар, «Главная / Обновления / Помощь», встроенная HTML-справка (tkinterweb).
- Принудительно **светлая тема Aqua** (в тёмной теме macOS цветам upstream было бы нечитаемо), нативные ttk-виджеты.
- Окно подгоняется под экран 13" Retina (1120×820, на 1512×982 помещается целиком).
- «Как установить Docker» показывает `brew install --cask docker`; сообщение о незапущенном Docker — про Docker Desktop, а не systemctl.
- SSH-пароли для удалённых серверов сохраняются в **связку ключей macOS** (keyring), а не в файл.
- Режим «Служба» у macOS-сборки называется **«Служба macOS»**.

## Готовые сборки

В git лежат исходники и скрипты; готовые бинарники в репозиторий не входят, потому что GitHub
отклоняет файлы больше 100 МБ, а бесплатный LFS-бюджет аккаунта уже исчерпан (подробности — в issue
«Двоичные файлы сборки не входят в репозиторий»).

Локальная сборка со всеми бинарниками: `PS5-Jailbreak-Installer-macOS/` на машине, где она собиралась.

- `PS5JailbreakSetup.app` — GUI-установщик (Apple Silicon, macOS 27+, ad-hoc подпись);
- `native/PS5JailbreakServiceMac` — служба без Docker;
- `native/bin/ps5upload-engine-macos-arm64` — официальный движок PS5Upload 14.0.14 для macOS;
- `web/site/payloads/ps5upload.elf` — payload для PS5 (в репозитории есть).

Без `native/bin/ps5upload-engine-macos-arm64` и `native/PS5JailbreakServiceMac` режим «Служба macOS»
не запустится: положите их на место рядом с `PS5JailbreakSetup.app`.

## Что внутри

- `PS5JailbreakSetup.app` — GUI-установщик (двойной клик).
- `native/PS5JailbreakServiceMac` — служба (arm64 Mach-O, тот же `native/ps5_native_service.py`, собранный PyInstaller:
  DNS + HTTP/HTTPS ElNino + watcher + управление движком).
- `native/bin/ps5upload-engine-macos-arm64` — официальный движок PS5Upload 14.0.14 для macOS arm64 (из релиза `phantomptr/ps5upload`).
- `native/webui/` — WebUI PS5Upload, `web/site/`, `patches/`, `components.json` — как в оригинале.
- `native/ps5_native_service.py` — исходник службы с правкой для macOS (привязка к `0.0.0.0`, выбор arm64-движка).
- `macos/` — исходники macOS-обвязки: `entry.py` (запуск GUI, поиск Docker, патчи для macOS),
  `mac_service.py` (LaunchAgent: install/stop/uninstall/status), `mac_ui.py` (оформление), `screenshot.png`.
- `installer/` — исходники upstream v1.1 без изменений; `docker/`, `dns/`, `docs/`, `licenses/`, `web/` — как в архиве с 4PDA.
- Файлы Windows/Linux-версии (`*.exe`, `*.cmd`, `*.sh` для Linux, nssm, x64-движки) из macOS-пакета убраны.

## Если macOS ругается на неподписанное приложение

Бандл подписан ad-hoc (не Developer ID). При первом запуске: **Системные настройки → Конфиденциальность и безопасность**
→ внизу «Всё равно открыть»; либо в Терминале `xattr -dr com.apple.quarantine PS5JailbreakSetup.app`.
Если после копирования macOS скажет, что бандл повреждён: `codesign --force --deep -s - PS5JailbreakSetup.app`.

## Ограничения

- Только **Apple Silicon (arm64)**. На Intel Mac нужно пересобирать (в `native/bin` тогда кладут macos-x64 движок, а `PS5JailbreakServiceMac` собирают под x86_64).
- Служба macOS привязана к пути папки: если перенести папку, нажмите «Установить службу» заново (переустановка с тем же входом).
- Один Mac = одна служба. Если служба уже работает, второй экземпляр занятые порты не получит.
- Проверено на macOS 27.3 (Apple Silicon, Tk 9.1): native-служба отдаёт DNS (manuals.playstation.net → IP Mac, PSN-домены → NXDOMAIN),
  HTTPS ElNino-страницу, ELF payload'ы и UI PS5Upload на 19113. Реальная PS5 и установка ElNino на консоль не проверялись.
- Прошивка PS5 не обновляется, PSN не используется — как и в оригинале. Это не постоянный джейлбрейк.

## Пересборка (для разработки)

Нужны: Python 3.13 с Tk (`brew install python-tk@3.13`), `pip install pyinstaller 'paramiko>=3.4' keyring tkinterweb pyobjc-framework-Cocoa`.

```bash
# GUI-бандл
pyinstaller --noconfirm --windowed --name PS5JailbreakSetup --icon ps5jailbreak.icns \
  --paths installer --paths macos --hidden-import paramiko --hidden-import keyring \
  --hidden-import keyring.backends.macOS --hidden-import tkinterweb --hidden-import mac_service \
  --hidden-import mac_ui --hidden-import AppKit --osx-bundle-identifier local.ps5jailbreak.installer macos/entry.py
xattr -cr dist/PS5JailbreakSetup.app && codesign --force --deep -s - dist/PS5JailbreakSetup.app

# Служба macOS (arm64)
pyinstaller --noconfirm --console --onefile --name PS5JailbreakServiceMac --hidden-import cryptography \
  native/ps5_native_service.py   # результат положить в native/PS5JailbreakServiceMac
```
