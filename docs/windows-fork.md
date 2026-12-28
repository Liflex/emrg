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
$Install = Join-Path $env:LOCALAPPDATA 'EMRG Liflex'
& .\.venv\Scripts\python.exe -I -B -S (Join-Path $Install 'launch.py') cli $Install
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

<a id="owner-controls"></a>
### Пауза, подтверждение и восстановление

Кнопка **На разбор** на боковой панели открывает очередь поручений и «Инициативы». Здесь видны режим, бюджет, состояние очереди и причина ожидания. «Стоп» ставит инициативы на паузу. В терминале доступны `/notes status`, `/notes stop` и `/notes resume`. Для полной остановки сбора диагностических признаков установите режим «Выключено».

[Самопроверка из обычного чата и просмотр предложения об исправлении](fork-acceptance.md#диагностика-владельца).

Оба способа установки сохраняют `launch.py`, `authority.py` и `owner_client.py` рядом с `install.json`. Если окно зависло или закрыто, используйте установленный клиент из локального сеанса Windows владельца. В примере для исходного режима команды выполняются из папки исходников. Для подготовленной установки возьмите Python из `venv\Scripts\python.exe` внутри её корня.

```powershell
$Install = Join-Path $env:LOCALAPPDATA 'EMRG Liflex'
$InstallPython = '.\.venv\Scripts\python.exe'
$OwnerClient = Join-Path $Install 'owner_client.py'
& $InstallPython -I -B -S $OwnerClient stop
& $InstallPython -I -B -S $OwnerClient pending
```

Для записи решения по существующему запросу выполните `& $InstallPython -I -B -S $OwnerClient confirm $ReviewId`, подставив идентификатор из `pending`, и проверьте данные в системном диалоге. Само подтверждение ещё не устанавливает редакцию. Возобновляйте работу командой `& $InstallPython -I -B -S $OwnerClient resume` после проверки показанных причин и разрешённых маршрутов. Независимая остановка отзывает прежние допуски и сохраняет расход. После неё может понадобиться свежая проверка и новое решение.

При обычной смене, в том числе для проверенного обновления upstream, дождитесь совпадения версии ядра, поколения и окна в «Изменениях». При неудачном старте загрузчик пытается восстановить предыдущую ревизию в новом поколении. После повторного сбоя проверьте состояние установки. После обрыва связи откройте текущую карточку или дождитесь нового запроса подтверждения. Прежнее решение через новое подключение не отправляется. Откат не возвращает отозванные разрешения. Штатный загрузчик блокирует защищённую активацию, пока нет проверенной границы ОС между кандидатом и полномочиями на запуск и восстановление. Согласие в системном диалоге и успешный лабораторный опыт имеют собственную область действия. Испытывайте смену и отказ в одноразовой установке. [Матрица приёмки](fork-acceptance.md#initiative-acceptance).

Загрузчик сверяет фактический коммит до загрузки кода. Ручной переход на зарегистрированный коммит инициативы без решения для текущего поколения остановит запуск и сохранит исходники. Для обычной работы вернитесь к своей ранее выбранной версии. Ручные правки в исходном режиме по-прежнему доступны на незарегистрированных версиях.

Откройте **Личность** на боковой панели. На соседней вкладке доступны **Знания**. Проверьте получателя перед включением и повторно после смены модели или проекта. После перезапуска контроллера повторно разрешите поиск для модели. При смене окна остаётся обычная история с сообщениями владельца и служебными отметками о личных ответах. Черновики центра держатся в текущем окне. **Журнал** на боковой панели и **Журнал функций** в «Изменениях» открывают каталог активного коммита и локальную историю доставки. Подготовленный в нём черновик можно скопировать локально. [Действия в окне](fork-reference.md#persona-reference).

В **Статистике** на боковой панели виден расход токенов за последние 24 часа на этой машине и в текущем сеансе. Ниже показаны активные задачи и разбивка по сеансам. Кэш уже входит во ввод, а прочерк означает отсутствие замера. Из доступной строки можно перейти к сеансу. При потере связи панель показывает последний полученный снимок и приостанавливает переходы.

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

For a closed or unresponsive window, use the installed owner client. Its independent stop survives a queue resume. The launcher can recover an ordinary failed source switch to the prior commit in a new generation. Protected activation requires a qualified OS boundary and is blocked by the stock launcher. [Windows controls](#owner-controls).

Use the ⇄ dialog to authorize the selected persona recipient and set a separate knowledge grant. Reauthorize retrieval after a controller restart. Use Changes to inspect the active catalog, review local proposals and make local community drafts. [Operator reference](fork-reference.md#persona-reference).

## Prepared variant / Дополнительный вариант

`Prepare-Fork.ps1` and `New-ForkShortcut.ps1` remain available for isolated release
tests with a separately built renderer and a fresh root. They are unnecessary for
the source shortcut. Для рабочего ярлыка из исходников эти два скрипта не нужны.
