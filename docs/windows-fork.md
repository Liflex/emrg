# Windows · EMRG Liflex

## Русский

Основной режим запускает Python и тёмное окно Electron прямо из одной папки Git.
Окно Electron использует [основной интерфейс EMRG](../emrg/gui/renderer/src/components/Shell.tsx).
Vite автоматически преобразует TSX в JavaScript в памяти. Отдельная сборка, сервер разработки
и установщик не нужны. При первом запуске нажмите «Выбрать модель» над полем ввода.
Кнопка ⇄ открывает изменения, провайдеры и модули.

На новом компьютере понадобятся Git, PowerShell 7, uv и Node.js 24 с npm.
Один раз выполните в папке исходников

```powershell
uv sync --frozen --no-install-project
npm.cmd --prefix emrg/gui ci
npm.cmd --prefix emrg/gui/renderer ci
./scripts/Enable-Source.ps1
```

Команды устанавливают зависимости, создают локальный профиль и ярлык **EMRG Liflex**.
Готовые профиль и ярлык не перезаписываются. Повторный запуск открывает прежнее окно.
В «Провайдерах» укажите адрес API, модели и при необходимости ключ. Выберите модель
для новых чатов и отдельно для самоулучшения. Для терминала из той же папки

```powershell
& .\.venv\Scripts\python.exe -I -B .\bootstrap\launch.py cli "$env:LOCALAPPDATA\EMRG Liflex"
```

### Правки и обновления

- За исходники отвечает папка Git, куда указывает ярлык. Профиль, ключи, очередь,
  черновики и служебные деревья проверки находятся в `%LOCALAPPDATA%\EMRG Liflex`.
  Не перемещайте эти папки, пока ими пользуется приложение.
- После ручной правки Python нажмите **Перечитать исходники**. Контроллер дождётся завершения
  работы и загрузит файлы с диска. Закройте вкладки терминалов, когда закончите работу в них. Изменения интерфейса сначала зафиксируйте в Git.
  Окно обновится автоматически. Если изменился сам Electron-код, приложение перезапустит окно. Для правок зависимостей обновите их отдельно.
- **Принять** разрешает смену исходников. После завершения задач программа переключает
  чистую папку Git на новую локальную ветку `liflex/run-…` с проверенным коммитом.
  Откат создаёт локальную ветку от предыдущей версии. Ни одна старая ветка не удаляется.
  Если вы изменили файлы, сохраните свою работу и пересмотрите решение.
- Закрытие окна оставляет контроллер доступным терминалу и расписанию. Для диагностики
  используйте команду терминала выше. Не перезаписывайте профиль при ошибке запуска.

## English

The default desktop shortcut starts Python and Electron from one Git checkout.
Install Git, PowerShell 7, uv and Node.js 24, then run the first block above once.
Electron opens the original EMRG React shell in dark mode. Vite transforms the checkout's
TSX in memory without a manual build, installer or dev server. Click the model picker above
the input to configure a provider. The ⇄ button opens Changes. The second block opens the CLI.

Use **Перечитать исходники** after editing Python locally. Active work drains first. Finish commands and close live terminal tabs to allow a switch.
Commit manual UI edits before reloading. The renderer refreshes in place. Electron host changes relaunch the window automatically. Accepting a checked revision
switches this clean checkout to a new local branch. Rollback preserves the current
chat database. The previous branch remains available. Settings, keys, review trees
and drafts stay in the local Windows profile. Keep the checkout and profile paths stable.

## Prepared variant / Дополнительный вариант

`Prepare-Fork.ps1` and `New-ForkShortcut.ps1` remain available for isolated release
tests with a separately built renderer and a fresh root. They are unnecessary for
the source shortcut. Для рабочего ярлыка из исходников эти два скрипта не нужны.
