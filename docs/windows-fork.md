# Windows · EMRG Liflex

Use PowerShell 7, Git, uv and Node.js 24 with npm. Select a reviewed local commit.
Preparation downloads dependencies and builds the Electron window once.
The installation directory must be new, outside the repository and private to your user.

В PowerShell 7 откройте папку форка. Нужны Git, uv и Node.js 24 с npm.
Выберите проверенный локальный коммит. Первый запуск подготовки скачивает зависимости,
создаёт отдельное дерево Git и собирает окно. Повторный запуск с ярлыка не требует сборки.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'EMRG Liflex'
./scripts/Prepare-Fork.ps1 -Repository (Get-Location).Path -Commit (git rev-parse HEAD) -Root $root
./scripts/New-ForkShortcut.ps1 -Root $root
& "$root/venv/Scripts/python.exe" -I -B "$root/launch.py" cli
```

Open **EMRG Liflex** on your desktop. A second launch focuses the window.
Use the terminal command above for the same installation. Keep the Git repository,
installation folder and Windows account. The profile, history and keys live here.
Closing a window leaves the controller available to the terminal.

Ярлык открывает окно, повторный запуск возвращает фокус. Закрытие окна оставляет
контроллер доступным терминалу. Не удаляйте исходный репозиторий и папку установки.
При сбое проверьте наличие install.json, launch.py и venv. Не заменяйте базу и ключи.
Попробуйте запустить команду терминала для диагностики. При неизвестном формате
остановитесь и сохраните всю папку установки для локального восстановления.
