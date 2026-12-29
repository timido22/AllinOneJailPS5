# PS5 Jailbreak Installer — macOS (Apple Silicon) · сборка 1.3.0

macOS-сборка установщика **PS5 Jailbreak Installer v1.1** (`PS5JailbreakSetup.app`): тот же GUI и тот же
функционал, что у Windows-версии с 4PDA (пост #29118 / #29165, архив от 28.12.2026), плюс **режим «Служба» без Docker
для macOS** — его в оригинале не было.

Сборка **1.3.0** от 29.12.2026 сделана из `main` (коммит `5874ac4`): актуальные `macos/mac_ui.py`
(системные шрифты, нативная справка, чистое окно «Режим работы»), SSL-исправление для «Обновлений» (#10)
и обновлённая справка (#11).

## Два режима

При первом запуске установщик спросит «Как запускать PS5 Jailbreak?». Переключить можно потом в левом меню.

| | **Служба macOS** (без Docker) | **Docker** |
|---|---|---|
| Что нужно | полный комплект файлов для macOS | Docker Desktop |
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

> LaunchAgent запускает службу при входе пользователя в macOS без прав администратора.
> Закрытие окна установщика не останавливает службу. Она слушает все IPv4-интерфейсы
> (`0.0.0.0`), поэтому к ней могут обращаться другие устройства в сети.

## Режим Docker (как в оригинале)

Нужен Docker Desktop для Apple Silicon (`brew install --cask docker`) и запущенный Docker. Локальный стек и
удалённые Linux-серверы по SSH работают так же, как в Windows-версии — см. `docs/INSTALLER.md` и встроенную справку.

> В сборке 1.3.0 проверялся режим «Служба macOS». Docker-режим перенесён из upstream без изменений и в этом
> прогоне не проверялся (на машине сборки Docker Desktop не был запущен).

## Что ещё делает macOS-сборка

- В разделах «Главная», «Обновления» и «Помощь» сохранена навигация версии 1.1. В macOS текст из `docs/help.html` отображается в виджете Tk.
- Принудительно **светлая тема Aqua** (в тёмной теме macOS цветам upstream было бы нечитаемо), нативные ttk-виджеты.
- Окно подгоняется под экран 13" Retina (1120×820, на 1512×982 помещается целиком).
- «Как установить Docker» показывает `brew install --cask docker`; сообщение о незапущенном Docker — про Docker Desktop, а не systemctl.
- SSH-пароли для удалённых серверов сохраняются в **связку ключей macOS** (keyring), а не в файл.
- Режим «Служба» у macOS-сборки называется **«Служба macOS»**.

## Готовые сборки

Три компонента локальной сборки для macOS не входят в репозиторий из-за
[ограничений GitHub и Git LFS](https://github.com/timido22/AllinOneJailPS5/issues/7).

- `PS5JailbreakSetup.app` — установщик с графическим интерфейсом (1.3.0, arm64, ad-hoc);
- `native/PS5JailbreakServiceMac` — служба без Docker (arm64, пересобрана 29.12.2026 из `main`);
- `native/bin/ps5upload-engine-macos-arm64` — движок PS5Upload 14.0.14 для macOS arm64 (из релиза `phantomptr/ps5upload`).

Готовый архив для форума — `PS5-Jailbreak-Installer-macOS-1.3.0.zip` (около 117 МБ; 252 МБ после распаковки): приложение, служба,
движок, исходники, справка и лицензии. Распакуйте её целиком и не меняйте вложенность: установщик ищет
`native/PS5JailbreakServiceMac` и `native/bin/ps5upload-engine-macos-arm64` рядом с `.app` (в папке уровнем выше).

## Что внутри

- `PS5JailbreakSetup.app` — GUI-установщик (двойной клик), версия 1.3.0.
- `native/PS5JailbreakServiceMac` — служба (arm64 Mach-O, тот же `native/ps5_native_service.py` из `main`, собранный PyInstaller:
  DNS + HTTP/HTTPS ElNino + watcher + управление движком).
- `native/bin/ps5upload-engine-macos-arm64` — официальный движок PS5Upload 14.0.14 для macOS arm64 (из релиза `phantomptr/ps5upload`).
- `native/webui/` — WebUI PS5Upload, `web/site/`, `patches/`, `components.json` — как в оригинале.
- `native/ps5_native_service.py` — исходник службы с правкой для macOS (привязка к `0.0.0.0`, выбор arm64-движка).
- `macos/` — исходники macOS-обвязки: `entry.py` (запуск GUI, поиск Docker, патчи для macOS),
  `mac_service.py` (LaunchAgent: install/stop/uninstall/status), `mac_ui.py` (оформление), `screenshot.png`.
- `installer/`, `docker/`, `dns/`, `docs/`, `licenses/` и `web/` основаны на версии 1.1 из архива с 4PDA.
- Файлы Windows/Linux-версии (`*.exe`, `*.cmd`, `*.sh` для Linux, nssm, x64-движки) из macOS-пакета убраны.

## Безопасность и совместимость

Сборка `PS5JailbreakSetup.app` 1.3.0 рассчитана на **Apple Silicon (arm64)**.
Главный исполняемый файл указывает минимум macOS 11.0, но у встроенных библиотек
`libssl.3.dylib` и `libcrypto.3.dylib` указан минимум 27.0. Совместимость всего приложения
с более ранними версиями macOS не подтверждена. Версии для Intel в этой сборке нет.

Локальная подпись ad hoc не удостоверяет личность разработчика. У сборки нет подписи
Developer ID и нотариального заверения Apple. На другом Mac Gatekeeper может заблокировать
запуск. Если macOS сообщает о повреждении приложения или не может проверить его источник,
не запускайте эту копию. [Как macOS проверяет приложения](https://support.apple.com/ru-ru/102445).

Если вы скачали архив из этого репозитория и доверяете источнику, карантин снимается так:

```bash
# папка целиком, а не только .app: иначе macOS может не дать запустить службу или движок
xattr -dr com.apple.quarantine ~/Downloads/PS5-Jailbreak-Installer-macOS
```

Либо при первом запуске: **Системные настройки → Конфиденциальность и безопасность → «Всё равно открыть»**.
Совсем убрать предупреждения может только платный Apple Developer ID с нотаризацией.

## Ограничения

- LaunchAgent хранит полный путь к службе. При перемещении папки путь в настройках агента остаётся прежним —
  нажмите **«Установить службу»** (или «Переустановить») заново.
- Один Mac = одна служба. Если служба уже работает, второй экземпляр занятые порты не получит.
- Сборку проверяли на macOS 27.3 с Apple Silicon. На реальной PS5 её не проверяли: проверка PS5Upload показывает
  «Не отвечает» для тестового IP 192.168.1.50 — это ожидаемо без консоли в сети.
- Docker-режим (локальный Docker Desktop и удалённые серверы по SSH) в сборке 1.3.0 не проверялся.
- Прошивка PS5 не обновляется, PSN не используется — как и в оригинале. Это не постоянный джейлбрейк.

## Проверка сборки 1.3.0 (29.12.2026, macOS 27.3, Apple Silicon)

- `PS5JailbreakSetup.app/Contents/MacOS/PS5JailbreakSetup --check` и `--self-test` — OK (trust store, HTTPS к GitHub);
  `mac_ui.py --self-test` и `mac_service.py --self-test` — OK; `codesign --verify --deep --strict` — OK.
- Запуск из распакованной папки с чистым конфигом: диалог «Режим работы» без белых плашек; «Главная» (режим «Служба macOS»),
  «Помощь» (все 9 разделов, macOS-пункты на месте), «Обновления» — версии с GitHub загрузились
  (ElNino Autoloader 3, PM NG 1, kstuff 8, ShadowMountPlus 17, PS5Upload 30).
- «Установить службу» из GUI: LaunchAgent `com.ps5jailbreak.native` создан и запущен; DNS 53 (UDP/TCP) отвечает
  `manuals.playstation.net → IP Mac`, PSN-домены → `NXDOMAIN`, прочие домены проксируются; HTTP/HTTPS отдают страницу ElNino
  и `/payloads/kstuff.elf`; `http://127.0.0.1:19113` отдаёт WebUI PS5Upload 14.0.14, `/api/ps5/status` отвечает 502
  `ava1_unreachable` (PS5 не в сети). «Остановить» останавливает службу и движок, «Запустить службу» поднимает снова,
  «Удалить службу» убирает LaunchAgent и освобождает порты.
- Не проверялось: реальная PS5 (цепочка ElNino, отправка payload'ов, PS5Upload), Docker-режим, Intel/x86_64, macOS < 27.3.

## Пересборка (для разработки)

Так собрана 1.3.0: Homebrew Python 3.13.18 + Tk 9.1, PyInstaller 6.22.3, arm64, ad-hoc подпись.
Python 3.13.11 с python.org и Tk 8.6.17 — отдельная непроверенная заготовка для universal2;
сборка под Intel/x86_64 не проверялась.

Нужны: Python 3.13 с Tk (`brew install python-tk@3.13`), `pip install pyinstaller 'paramiko>=3.4' keyring tkinterweb pyobjc-framework-Cocoa`.

```bash
# GUI-бандл
pyinstaller --noconfirm --windowed --name PS5JailbreakSetup --icon ps5jailbreak.icns \
  --paths installer --paths macos --hidden-import paramiko --hidden-import keyring \
  --hidden-import keyring.backends.macOS --hidden-import tkinterweb --hidden-import mac_service \
  --hidden-import mac_ui --hidden-import AppKit --osx-bundle-identifier local.ps5jailbreak.installer macos/entry.py
# те же поля Info.plist, что в 1.3.0
PLIST=dist/PS5JailbreakSetup.app/Contents/Info.plist
/usr/libexec/PlistBuddy -c 'Set :CFBundleShortVersionString 1.3.0' -c 'Add :CFBundleVersion string 1.1' \
  -c 'Set :CFBundleDisplayName PS5 Jailbreak Installer' "$PLIST"
# xattr -cr обязателен ДО codesign: Finder-метаданные иначе ломают подпись
xattr -cr dist/PS5JailbreakSetup.app && codesign --force --deep -s - dist/PS5JailbreakSetup.app
xattr -cr dist/PS5JailbreakSetup.app && codesign --verify --deep --strict dist/PS5JailbreakSetup.app

# Служба macOS (arm64)
pyinstaller --noconfirm --console --onefile --name PS5JailbreakServiceMac --hidden-import cryptography \
  native/ps5_native_service.py   # результат положить в native/PS5JailbreakServiceMac
```
