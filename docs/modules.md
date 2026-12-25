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
