# Local commands / Локальные команды

| Command | Arguments | Effect / Результат |
| --- | --- | --- |
| `/chat` | ID | Select a chat / открыть чат |
| `/model` | PROVIDER MODEL | Select the next turn's model / сменить модель |
| `/changes` | | List proposals / список предложений |
| `/decide` | ID REV VERSION ACTION [COMMENT] | Record a decision / решение владельца |
| `/status` | | Show installation state / состояние установки |
| `/quit` | | Close the terminal / закрыть клиент |

Actions are accept, reject, defer, revise, condition, comment and cancel. A comment without
an action never approves code. Enter ordinary text in the terminal to chat. Use the GUI to
set keys, review diffs, request an update, enable panels or roll back. Never paste secrets into chat.

В терминале используйте идентификатор, номер редакции и версию состояния из /changes.
В окне открывайте карточку из раздела «Изменения». Для однозначного исключения
отметьте файлы и оставьте только пояснение к исключению. Иные условия формулируйте
без отметок. Полученная правка потребует повторного просмотра.

One daily cycle can be enabled in the composer. It sends the same feedback and the current contents of the specified files to the configured background model. Stop it in Changes.

## Current limits / Ограничения

The local client supports streamed text and scoped file proposals. The installation is
one project. A model change sends prior conversation context to the newly selected model.
The original terminal tools, remote access, attachments,
arbitrary MCP plugins and external publication are outside the active interface.
Review dependency and bootstrap updates manually. The source window reads its assets on launch.
Inspect conflicts and unsupported changes manually. A failed operation may require
a fresh proposal. Startup checks exercise imports and synthetic state in AppContainer.
They cannot certify the behaviour of approved code. Back up the entire installation.

Установка обслуживает один проект. Смена модели передаёт историю выбранного чата
новому провайдеру. Доступны потоковый текст и предложения по указанным файлам.
Фоновый цикл можно запустить вручную или повторять каждые 24 часа. Повтор выключается в разделе «Изменения». Полный набор инструментов оригинала, вложения,
удалённый доступ, произвольные плагины MCP и публикация из окна пока отсутствуют.
Изменения зависимостей и загрузчика проверяются отдельно. Окно читает исходники при открытии.
Конфликты и неподдержанные изменения требуют ручного разбора. Изолированная
проверка запуска проверяет импорт и тестовое состояние. Ответственность за выполнение
принятого кода остаётся у владельца. Сохраняйте резервную копию папки установки.
