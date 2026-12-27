# Локальные команды / Local commands

[Управление инициативами](#initiative-reference) · [Личность, знания и журнал функций](#persona-reference) · [Windows](windows-fork.md#owner-controls)

| Command | Arguments | Effect / Результат |
| --- | --- | --- |
| `/chat` | ID | Select a chat / открыть чат |
| `/model` | PROVIDER MODEL | Select the next turn's model / сменить модель |
| `/notes` | без аргументов, `status`, `stop`, `resume` | Поручения текущего проекта (или без проекта в `main`) и управление инициативами установки / project or unassigned notes and installation-wide initiative controls |
| `/note` | `add <text>`, `<id>`, `append <id> <version> <text>`, `now/defer/forbid/cancel/delete <id> <version>` | Save, read or update a deferred request locally / записать, открыть или изменить поручение локально |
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

One daily cycle can be enabled in Changes. It sends the same feedback and the current contents of the specified files to the configured background model. Stop it in Changes.

## Current limits / Ограничения

The original desktop workspace supports chats, attachments, the editor, the owner terminal
and custom read-only scheduled templates. Switching providers sends prior chat context to
the new selection. Model tools include read, grep, glob, write, edit, feedback and subagents.
Use Changes to modify EMRG itself. Host shell execution by the model, arbitrary MCP servers,
remote login, relay, upstream automation and publication remain disabled. The small CLI
uses its own text history. Earlier experimental desktop chats remain in that archive.
Review dependency and bootstrap updates manually. The source window reads its assets on launch.
Inspect conflicts and unsupported changes manually. A failed operation may require
a fresh proposal. Startup checks exercise imports and synthetic state in AppContainer.
They cannot certify the behaviour of approved code. Back up the entire installation.

Обновления относятся к одному форку. Чаты могут работать с разными папками проектов.
Новый провайдер получает контекст выбранного чата. В окне доступны редактор, вложения,
терминал владельца и расписание локальных шаблонов с правами чтения. Агент может читать,
искать и редактировать файлы проекта, вести обратную связь и делегировать подзадачи.
Правки самого EMRG проходят через «Изменения». Там же включается ежедневный цикл.
Выполнение команд модели на компьютере, произвольные серверы MCP, удалённый вход,
ретрансляция и автоматическая публикация отключены. У консольного клиента своя история.
Там же остаются переписки из раннего экспериментального окна.
Изменения зависимостей и загрузчика проверяются отдельно. Окно читает исходники при открытии.
Конфликты и неподдержанные изменения требуют ручного разбора. Изолированная
проверка запуска проверяет импорт и тестовое состояние. Ответственность за выполнение
принятого кода остаётся у владельца. Сохраняйте резервную копию папки установки.

## Переключение и фоновые задачи

В «Провайдерах» выберите «Отключено» для самоулучшения. Уже запущенная задача
завершится на своей модели. Расписание сохраняется. Чтобы убрать ежедневный цикл,
выключите расписание в «Изменениях». Для отдельного чата доступен возврат
к модели по умолчанию. Подзадачи наследуют модель чата. В профиле другого провайдера можно разрешить ему
принимать подзадачи. Тогда модель чата сможет выбрать его по вашему поручению.
Правила на естественном языке видны в «Провайдерах». Они направляют выбор модели.
Для сохранения, замены или удаления правила через чат подтвердите его текст
и область действия. Разовое поручение не требует сохранения. Смена адреса API
снимает разрешение принимать подзадачи. При необходимости включите его снова. Подключение к Herdr пока не настроено.
Каждый запуск по шаблону получает новый сеанс без общей памяти чатов.
Выбранная модель видит шаблон и результаты разрешённого чтения файлов проекта.

Перед переключением завершите команды и закройте вкладки терминала.
При потере связи проверьте состояние карточки перед повтором решения.
Изменения интерфейса применяются автоматически. Для ручной правки сначала создайте
локальный коммит и нажмите «Перечитать исходники». Сохраните изменения формы
провайдера или сбросьте ввод. При смене кода Electron окно перезапустится само.
В «Изменениях» показаны ревизия ядра и отдельная контрольная сумма окна.

## Switching versions and scheduled tasks

Select «Отключено» in the background model picker to stop future model calls.
Existing work finishes on its original model. Disable the daily schedule separately
in Changes. Chat overrides can return to the default. Subagents inherit the chat model unless another model is selected.
Receiving providers must opt in to cross-provider delegation. Natural-language
preferences are visible in Providers. The agent asks you to confirm saved rule changes in chat. One-off requests need no
saved rule. Changing the endpoint clears delegation permission in the form. Herdr is not connected. Each scheduled task starts a fresh session without shared chat
memory. Its provider receives the template and allowed project file results.

Finish commands and close terminal tabs before switching. After a connection loss,
check the card before retrying a decision. Commit manual GUI edits and reload sources.
The window refreshes automatically after work finishes. Save or reset provider
edits first. Electron host changes trigger an automatic relaunch. Changes shows the core revision and a separate
window checksum.

## Повторная проверка

Черновик комментария сохраняется при переходах между карточками и разделами
в открытом окне. Новая редакция получает отдельный черновик. Для сохранения
после перезапуска отправьте комментарий кнопкой «Комментировать».
Смена активных модулей снимает согласие с ожидающего патча. Повторная локальная
проверка сохраняет его код. После неё решите, принимать ли патч.
Отклонение или отмена обновления из оригинала делает прежние сравнения с ним
неактуальными. Нажмите «Проверить оригинал» заново. Если история разошлась,
сопоставьте показанные версии вручную.

## Review again

Comment drafts survive panel and card changes within the window. Submit a comment
to retain it across restarts. A new revision has a separate draft. Changing active
modules withdraws pending acceptance. Local checks keep the patch and require a
new decision. After rejecting or cancelling an upstream import, refresh upstream
to rebuild outstanding comparisons. Reconcile divergent history manually.

## На разбор / For review

Откройте **Изменения → На разбор**. Запишите поручение без модели или скажите в чате «Разбери потом: проверить сохранение черновика». В чате выполняется обычный запрос к выбранной модели. Для локальной записи без отправки модели используйте форму или `/note add Проверить черновик` в терминале. «В начало очереди» меняет приоритет. В явно включённом автоматическом режиме это действие также может поставить в очередь распознанную диагностическую задачу.

Для конкретного проекта выберите `/chat <ID сеанса>`, затем `/notes`. Список без выбранного чата доступен через `/chat main`. Например, для записи №17 версии 1 выполните `/note append 17 1 После перезапуска`. После разрыва связи проверьте список до нового ввода. Удаление записи оставляет исходную беседу на месте.

Use **Changes → For review** or `/note add Check draft recovery` without a model. Chat requests use the selected model. Choose a registered session with `/chat <session ID>` or the unassigned list with `/chat main`. Read `/notes` for current numbers and versions. For example, `/note defer 17 1` defers note 17 at version 1. Check the list after reconnecting. Deletion leaves the original conversation intact.

<a id="initiative-reference"></a>
## Инициативы и решения

В **Изменения → На разбор → Инициативы** начните с режима «Только локальные наблюдения». «Выключено» отключает и наблюдения, и исследования. Для «Автоматического исследования» выберите фоновую модель в «Провайдерах», направления и допустимые модели в «Инициативах», затем сохраните настройки. Новое поручение само по себе остаётся записью. Пример для одноразового стенда с диагностической задачей:

```text
/note add Разобрать потерю поручения после перезапуска
/notes
/note now 17 1
/notes status
/notes stop
/notes resume
```

Подставьте номер и версию из `/notes`. `/notes status` показывает настройки и очередь инициатив. `/status` показывает общий снимок установки. `/notes stop` ставит инициативы на паузу с сохранением расхода. `/notes resume` не снимает независимую остановку из доверенного клиента. При заблокированном окне используйте [независимое управление в Windows](windows-fork.md#owner-controls). Чтобы прекратить новые наблюдения, переведите режим в «Выключено».

Рассматривайте проверенную редакцию в «Изменениях» или найдите её через `/changes`. Пример решения без применения — `/decide c17 2 7 defer Проверю после сравнения`. Замените ID, редакцию и версию состояния значениями карточки. Согласие и доработка относятся к указанной редакции. Условие или исключение файлов требует повторных испытаний и нового согласия. Статус ожидания сохраняется при недоступном маршруте, бюджете или проверке. Для сравнения с тремя участниками и для двух свежих рецензий после правки нужны разные допустимые идентификаторы моделей в соответствующем наборе. Автоматический запуск через Codex остаётся в ожидании лимита.

В карточке с одной правкой введите комментарий и нажмите **Доработать**. Частичное принятие доступно для нескольких файлов, когда выбрана часть файлов для исключения. В обоих случаях готовую редакцию нужно проверить и принять заново. Комментарий хранится локально.

<a id="persona-reference"></a>
## Личность, знания и журнал функций

1. В **Изменения → Личность** проверьте «Получатель» и разрешите контекст именно этой модели. Для проектных сведений выдайте доступ к текущему проекту отдельно. Возможность править собственные документы включается отдельно. Используйте «История редакций» для просмотра и восстановления, «Забыть документ» для стирания, «Выключить центр личности» для отзыва. Частный ответ виден только в открытом чате. После переподключения сохраняется служебная строка.
2. В **Изменения → Знания** создайте вымышленную запись, исправьте или удалите её. Хранилище и способ поиска меняются отдельно. «Включить поиск для модели» разрешает адресный подбор в допущенном личном ходе. «Выключить поиск для модели» оставляет локальные записи и короткую карту MEMORY. Перед сменой проекта обновите список и редактируйте по свежему снимку.
3. В **Изменения → Журнал функций** отфильтруйте карточки по состоянию, происхождению или области. Отметьте интересующую функцию и проверьте, что она появилась в локальном списке. «Черновик для сообщества» открывает предпросмотр. Отдельная кнопка копирует текст в буфер. Для записи из локальной очереди используется общая форма без частного текста, идентификатора, путей и ревизии. Каталог описывает возможности текущего дерева. История установки показывает, какие локальные карточки ожидают, применены или отменены откатом. Черновики и пометки остаются на устройстве.

### English summary

- [Initiatives](#initiative-reference) are off by default. Use `/notes status`, `/notes stop` and `/notes resume` for the local queue. A standalone Windows stop takes precedence over queue resume. See [Windows controls](windows-fork.md#owner-controls).
- [Persona, knowledge and the journal](#persona-reference) have separate controls in Changes. A selected foreground recipient can receive the approved context. Model retrieval requires a further opt-in. The journal's shortlist and community drafts are local.
