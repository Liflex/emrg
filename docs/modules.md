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
