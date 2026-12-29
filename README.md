# PS5 Jailbreak Installer — macOS (Apple Silicon)

macOS-сборка установщика **PS5 Jailbreak Installer v1.1** (`PS5JailbreakSetup.app`): тот же GUI и тот же
функционал, что у Windows-версии с 4PDA (пост #29118 / #29165, архив от 28.12.2026), плюс **режим «Служба» без Docker
для macOS** — его в оригинале не было.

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

- `PS5JailbreakSetup.app` — установщик с графическим интерфейсом
- `native/PS5JailbreakServiceMac` — служба без Docker
- `native/bin/ps5upload-engine-macos-arm64` — движок PS5Upload для macOS

## Что внутри

- `PS5JailbreakSetup.app` — GUI-установщик (двойной клик).
- `native/PS5JailbreakServiceMac` — служба (arm64 Mach-O, тот же `native/ps5_native_service.py`, собранный PyInstaller:
  DNS + HTTP/HTTPS ElNino + watcher + управление движком).
- `native/bin/ps5upload-engine-macos-arm64` — официальный движок PS5Upload 14.0.14 для macOS arm64 (из релиза `phantomptr/ps5upload`).
- `native/webui/` — WebUI PS5Upload, `web/site/`, `patches/`, `components.json` — как в оригинале.
- `native/ps5_native_service.py` — исходник службы с правкой для macOS (привязка к `0.0.0.0`, выбор arm64-движка).
- `macos/` — исходники macOS-обвязки: `entry.py` (запуск GUI, поиск Docker, патчи для macOS),
  `mac_service.py` (LaunchAgent: install/stop/uninstall/status), `mac_ui.py` (оформление), `screenshot.png`.
- `installer/`, `docker/`, `dns/`, `docs/`, `licenses/` и `web/` основаны на версии 1.1 из архива с 4PDA.
- Файлы Windows/Linux-версии (`*.exe`, `*.cmd`, `*.sh` для Linux, nssm, x64-движки) из macOS-пакета убраны.

## Безопасность и совместимость

Проверенная локальная сборка `PS5JailbreakSetup.app` рассчитана на **Apple Silicon (arm64)**.
Главный исполняемый файл указывает минимум macOS 11.0, но у встроенных библиотек
`libssl.3.dylib` и `libcrypto.3.dylib` указан минимум 27.0. Совместимость всего приложения
с более ранними версиями macOS не подтверждена. Версии для Intel в этой сборке нет.

Локальная подпись ad hoc не удостоверяет личность разработчика. У сборки нет подписи
Developer ID и нотариального заверения Apple. На другом Mac Gatekeeper может заблокировать
запуск. Если macOS сообщает о повреждении приложения или не может проверить его источник,
не запускайте эту копию. [Как macOS проверяет приложения](https://support.apple.com/ru-ru/102445).

## Ограничения

- LaunchAgent хранит полный путь к службе. При перемещении папки путь в настройках агента остаётся прежним.
- Один Mac = одна служба. Если служба уже работает, второй экземпляр занятые порты не получит.
- Сборку проверяли на macOS 27.3 с Apple Silicon. На реальной PS5 её не проверяли.
- Прошивка PS5 не обновляется, PSN не используется — как и в оригинале. Это не постоянный джейлбрейк.

## Пересборка (для разработки)

Команды ниже относятся к локальной сборке arm64 на Homebrew с Tk 9.1.
На Python 3.13.11 с python.org и Tk 8.6.17 проверены диалог выбора режима и все девять
разделов справки. Полная сборка universal2 для Apple Silicon и Intel не проверялась.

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
