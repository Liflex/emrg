# Optional fork modules / Модули форка

Copy [version-summary](../modules/version-summary) into a new directory under the fork's
`modules/`. Match the manifest id to the folder. API 1 displays a declarative panel with
the public commit and generation. Enable it locally and grant `version.read`. A missing
catalog is valid. Dependencies in `requires` use other module IDs. Disable dependants first.

Пример панели лежит в [version-summary](../modules/version-summary). Каталог можно убрать
целиком. При добавлении панели укажите имя папки в id и границы API в api. Параметры
включения хранятся вне Git. Установка не запускает код из открытого проекта.
Навыки, локальный MCP и шаблоны пока не имеют разрешённых адаптеров. Такие модули
останутся выключенными. Публикация общего кода не включает каталог личных модулей.

## Если панель не работает

Панель показывает недостающие зависимости и подсказывает порядок отключения.
Если модуль пропал или перестал загружаться, разрешение можно отозвать в «Модулях».
После восстановления файлов отключённый модуль останется выключенным. Поле
`fields` должно быть непустым массивом без дублей. Допустимы `commit` и `generation`.

Изменение набора активных модулей отменяет ожидающее применение. Система
перепроверит ожидавший патч локально. Для других подходящих карточек доступна
кнопка «Проверить заново». В обоих случаях итог требует нового решения.
Если поменялся сам патч, проверка остановится. Запросите новую редакцию.

## Troubleshooting

The panel lists missing dependencies and active dependants. Revoke a stored
grant even when the module is missing or incompatible. Restoring its files then
leaves it disabled. Use a nonempty array of unique `commit` and/or `generation`
entries in `fields`.

Changing the active set cancels waiting activation. Its candidate is rechecked
locally. Use «Проверить заново» on other eligible cards. Both paths need a new
decision. A modified candidate requires a fresh revision.

## Черновики / Drafts

После изменения файлов нажмите «Перечитать исходники». В «Модулях» откройте
«Предпросмотр без включения». Пока `module.json` или `panel.json` отличаются
от текущего коммита, панель не входит в проверки патчей. Разрешение ранее
включённой панели приостанавливается. Его можно отозвать. Для включения
сохраните оба файла в локальном коммите и перечитайте исходники. Публикация
не требуется. Пока в рабочей папке есть несохранённые в Git правки, переключение
версии отложено, чтобы сохранить вашу работу.

Reload source after editing. Open the draft preview in Modules. A panel stays out
of candidate checks while either JSON file differs from the current commit.
Existing grants are suspended and can be revoked. Commit both files locally
and reload source to enable the panel. No push is needed. A dirty checkout still
defers version switches to protect work in progress.
