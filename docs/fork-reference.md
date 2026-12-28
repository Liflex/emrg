# Локальные команды / Local commands

[Управление инициативами](#initiative-reference) · [Личность, знания и журнал функций](#persona-reference) · [Windows](windows-fork.md#owner-controls) · [Диагностические скрипты](#guard-reference)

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
and custom read-only scheduled templates. Switching providers can send ordinary chat history,
including owner messages, to the new selection. Personal answers stay within their authorized
live connection. Model tools include read, grep, glob, write, edit, feedback and subagents.
Use Changes to modify EMRG itself. Host shell execution by the model, arbitrary MCP servers,
remote login, relay, upstream automation and publication remain disabled. The small CLI
uses its own text history. Earlier experimental desktop chats remain in that archive.
Review dependency and bootstrap updates manually. The source window reads its assets on launch.
Inspect conflicts and unsupported changes manually. A failed operation may require
a fresh proposal. Startup checks exercise imports and synthetic state in AppContainer.
They cannot certify the behaviour of approved code. Back up the entire installation.

Обновления относятся к одному форку. Чаты могут работать с разными папками проектов.
Новый провайдер может получить обычную историю выбранного чата, включая ввод владельца. Личные ответы остаются в допущенном открытом соединении. В окне доступны редактор, вложения,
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

После возврата на ранее применённую версию её файлы снова участвуют в сравнении.
Прежние явные исключения и запись об откате сохраняются. Новая карточка требует
отдельного решения. Если плановая сверка уже прошла, явное включение разбора
позволяет разобрать ещё доступный результат при первом простое, в том числе после
перезапуска контроллера. Следующая плановая сверка остаётся на прежнем сроке.

## Review again

Comment drafts survive panel and card changes within the window. Submit a comment
to retain it across restarts. A new revision has a separate draft. Changing active
modules withdraws pending acceptance. Local checks keep the patch and require a
new decision. After rejecting or cancelling an upstream import, refresh upstream
to rebuild outstanding comparisons. Reconcile divergent history manually.

After restoring a previously applied revision, its files participate in comparisons
again. Explicit exclusions and recorded rollbacks remain in place. The next card
requires a separate decision. If a scheduled comparison has already completed,
enabling agent review can use a result that is still available at the first idle
tick, including after a controller restart. The next scheduled check remains due
at the same time.

## На разбор / For review

Откройте **Изменения → На разбор**. Запишите поручение без модели или скажите в чате «Разбери потом: проверить сохранение черновика». В чате выполняется обычный запрос к выбранной модели. Для локальной записи без отправки модели используйте форму или `/note add Проверить черновик` в терминале. «В начало очереди» меняет приоритет. В явно включённом автоматическом режиме это действие также может поставить в очередь распознанную диагностическую задачу.

Для конкретного проекта выберите `/chat <ID сеанса>`, затем `/notes`. Список без выбранного чата доступен через `/chat main`. Например, для записи №17 версии 1 выполните `/note append 17 1 После перезапуска`. После разрыва связи проверьте список до нового ввода. Удаление записи оставляет исходную беседу на месте.

Use **Changes → For review** or `/note add Check draft recovery` without a model. Chat requests use the selected model. Choose a registered session with `/chat <session ID>` or the unassigned list with `/chat main`. Read `/notes` for current numbers and versions. For example, `/note defer 17 1` defers note 17 at version 1. Check the list after reconnecting. Deletion leaves the original conversation intact.

<a id="initiative-reference"></a>
## Инициативы и решения

Откройте ⇄, затем **На разбор → Инициативы**. Начните с режима «Только локальные наблюдения». «Выключено» отключает и наблюдения, и исследования. Для «Автоматического исследования» выберите фоновую модель в «Провайдерах», направления и допустимые модели в «Инициативах», затем сохраните настройки. При смене адреса провайдера или ключа обновите список и подтвердите показанные маршруты. Новое поручение само по себе остаётся записью. В автоматическом режиме наблюдатель может обнаружить потерю ранее подтверждённого поручения независимо от приоритета. Пример для одноразового стенда с диагностической задачей:

```text
/note add Разобрать потерю поручения после перезапуска
/notes
/note now 17 1
/notes status
/notes stop
/notes resume
```

Подставьте номер и версию из `/notes`. `/notes status` показывает настройки и очередь инициатив. `/status` показывает общий снимок установки. `/notes stop` ставит инициативы на паузу с сохранением расхода. `/notes resume` не снимает независимую остановку из доверенного клиента. При заблокированном окне используйте [независимое управление в Windows](windows-fork.md#owner-controls). Чтобы прекратить новые наблюдения, переведите режим в «Выключено».

Рассматривайте проверенную редакцию в «Изменениях» или найдите её через `/changes`. Пример решения без применения — `/decide c17 2 7 defer Проверю после сравнения`. Замените ID, редакцию и версию состояния значениями карточки. Согласие относится к показанной редакции и поколению. Для новой редакции или изменившейся привязки обновите карточку. Статус ожидания показывает, какой маршрут, бюджет или проверка нужны. Автоматический Codex ждёт подтверждённого ограничения расхода. Автоматический HTTP ждёт проверяемой идентичности, если ответ повторяет запрошенный ID модели или не выдаёт отличимого имени. Таймаут с неизвестным исходом удерживает отправку при возобновлении и перезапуске. [Правила бюджета и рецензий](fork-architecture.md#initiative-runtime).

В карточке с одной правкой введите комментарий и нажмите **Доработать**. Частичное принятие доступно для нескольких файлов, когда выбрана часть файлов для исключения. В обоих случаях готовую редакцию нужно проверить и принять заново. Комментарий хранится локально.

<a id="persona-reference"></a>
## Личность, знания и журнал функций

1. Откройте нужный чат и выберите модель над полем ввода. Нажмите **Личность** на боковой панели, проверьте «Получатель» и нажмите «Разрешить этому получателю». Для доступа к сведениям текущего проекта выберите одноимённое действие и проверьте область в системном диалоге. Самоправка модели включается отдельно. При смене модели или проекта снова проверьте область и получателя. Ввод владельца сохраняется как обычное сообщение. Личный ответ виден только в исходном открытом чате, после переподключения видна служебная строка.
   Принятые в личную очередь сообщения обрабатываются по одному. Если соединение отправителя закрылось до начала обработки, запрос отменяется. Пока соединение открыто, для каждого сообщения заново проверяются разрешение и выбранная модель. После отзыва допуска или смены модели запрос может быть обработан в отдельном обычном ходе.
2. Используйте «История редакций» для просмотра и восстановления. «Забыть документ» показывает затронутые редакции документа и зависимых записей. Сверьте список в системном диалоге. Если проект или редакция изменились, откройте новый предпросмотр. Для отзыва выдачи выберите «Выключить центр личности».
3. В **⇄ → Знания** можно создавать, исправлять и удалять записи локально, в том числе при выключенной выдаче. «Включить поиск для модели» требует отдельного подтверждения для показанного получателя и области. После перезапуска контроллера, изменения допуска личности или получателя разрешите поиск заново. «Выключить поиск для модели» оставляет локальные записи и короткую карту MEMORY. После выдачи знаний личный ход может ответить в открытом чате. Сохранение моделью результата подбора или ответа на его основе в документах центра блокируется. Явная правка владельца доступна в этой панели.
4. Откройте **Журнал** на боковой панели или нажмите **Журнал функций** в «Изменениях». Обе кнопки открывают вкладку с функциями активной версии и историей локальных изменений. Фильтруйте по состоянию, источнику или компоненту. Для пропущенных обновлений оригинала выберите состояние «Пропущено». Журнал различает отклонённое обновление, отменённую карточку и пропуск переписанной истории. У записи видны диапазон и время решения. После успешного запуска также виден SHA локального коммита интеграции. В «Истории применения» показаны сохранённые события отката. Метка «Запущенная версия» сверяется с текущим коммитом, в том числе при повторном возврате к уже применённой версии. В журнале могут отсутствовать отдельные события повторного отката.
5. Для записей каталога и доступных локальных изменений используйте «Отметить для сообщества», «Черновик для сообщества» и «Скопировать черновик». Для пропущенных обновлений этих действий нет. Текст для локальной карточки создаётся по общей форме, без её описания, идентификатора, путей и редакции. Для каталожной функции используется текст активного коммита. При сообщении об изменившейся записи обновите журнал и выберите её заново. Пометки и созданный в окне черновик локальны.

Чтобы предложить новую функцию для своей установки, обратитесь в обычном чате владельца без личного режима с конкретным результатом. Например, «Предложи правку EMRG, чтобы в „На разбор“ можно было фильтровать поручения по состоянию. Покажи, как проверить фильтр». Поддерживаемый инструментарий готовит локальное предложение в «Изменениях». Согласие на применение относится к проверенной редакции карточки. Поручение «Разобрать потом» сохраняет идею для дальнейшего разбора. Журнал позволяет подготовить текст для сообщества локально. Публикацию владелец выполняет отдельно.

### English summary

- [Initiatives](#initiative-reference) are off by default. Use `/notes status`, `/notes stop` and `/notes resume` for the local queue. A standalone Windows stop takes precedence over queue resume. See [Windows controls](windows-fork.md#owner-controls).
- Open **Persona** from the rail to approve the shown model and scope. Use **Knowledge** to approve retrieval separately. Reauthorize retrieval after a controller restart. Owner messages remain in ordinary history. Personal answers disappear on reconnect and are never handed to a newly selected model. Requests admitted to the private queue run one at a time. If the sending connection closes before processing, the request is cancelled. While it stays open, EMRG rechecks consent and model selection for each request. After revocation or a model change, EMRG may handle the request in a separate ordinary turn. Review the affected revisions before confirming **Forget document**. [Persona controls](#persona-reference).
- Open **Journal** from the rail or **Feature journal** from Changes to see features of the running revision and local delivery history, including applied and skipped upstream ranges. Select **Skipped** to view rejection, cancellation and rewritten-history decisions. Applied entries show the local merge commit and recorded rollbacks. Shortlist, preview and copy community drafts locally for eligible entries. To propose a new feature for your installation, ask in an ordinary owner chat and review the exact proposal under Changes. [Feature journal workflow](#persona-reference).

<a id="guard-reference"></a>
## Диагностические скрипты форка

[Локальная диагностика в Agent.md](../Agent.md#optional-local-diagnostics) содержит необязательные команды для исходников и синтетических данных. Остальные имена ниже приведены для навигации по унаследованному коду. Эти скрипты не входят в проверки Liflex. По этому каталогу их не запускают, в сеть не обращаются, данные и учётные сведения никому не передают. Решения по изменениям принимает владелец локально.

### Служебные записи исходного проекта

| Файл | Назначение в исходном проекте |
| --- | --- |
| `scripts/check-cited-designs.py` | Наличие в домашнем каталоге документов проекта, на которые ссылаются штатные шаблоны. |
| `scripts/check-cycle-record.py` | Заголовки снимков и перенесённые блоки в журнале циклов и его архиве. |
| `scripts/check-extra-prompt-rotation.py` | Изменения блоков `extra_prompt` относительно таблицы учёта. |
| `scripts/check-memory-rotation.py` | Изменения памяти зарегистрированных агентов после контрольной отметки. |
| `scripts/check-rant-citations.py` | Ссылки на публичные записи обратной связи в инструкциях исходного проекта. |
| `scripts/check-task-interval.py` | Соответствие интервала в старой конкурсной задаче расчёту из суточной квоты. |

### GitHub и очередь слияний исходного проекта

| Файл | Назначение в исходном проекте |
| --- | --- |
| `scripts/check-issue-links.py` | Взаимные ссылки между открытыми задачами и запросами на слияние. |
| `scripts/check-pr-base.py` | Принадлежность ветки назначения запроса пути к основной ветке. |
| `scripts/check-vote-count.py` | Подсчёт действительных голосов для текущей ревизии запроса. |
| `scripts/check-merge-freshness.py` | Соответствие успешных результатов CI дереву, которое получится при слиянии. |
| `scripts/check-merge-landed.py` | Соответствие фактически влитого дерева проверенной ревизии запроса. |
| `scripts/check-merge-landing-diff.py` | Изменения, которые слияние добавило бы к целевой ветке. |
| `scripts/check-merge-order.py` | Влияние каждого слияния на конфликты оставшихся открытых запросов. |
| `scripts/check-merge-pairs.py` | Проверка обоих порядков пары запросов на чистые слияния с ошибкой в итоговом дереве. |
| `scripts/check-merge-plan-suite.py` | Запуск набора тестов на дереве, полученном для плана слияний. |
| `scripts/check-merge-sequence.py` | Проверка заявленного числа тестов в документации после каждого шага плана слияний. |
| `scripts/check-merge-tree-health.py` | Та же проверка итогового дерева для отдельного запроса на слияние. |
| `scripts/check-staged-inverse.py` | Сопоставление подготовленного дерева с историей для выявления случайного возврата к более раннему состоянию. Построение дерева может записывать объекты и индекс Git. |

### Пакеты и релизы исходного проекта

| Файл | Назначение в исходном проекте |
| --- | --- |
| `scripts/check-extension-load.py` | Установка тестового пакета и пробный импорт нативного расширения в упакованном Python. |
| `scripts/check-notary-credentials.py` | Проверка учётных данных для нотариального заверения macOS через сервис Apple. |
| `scripts/check-pkg-relocation.py` | Проверка правил перемещения приложений внутри пакета macOS. Содержит режим правки метаданных. |
| `scripts/check-release-artifact-version.py` | Соответствие версии внутри артефакта версии релиза. |
| `scripts/check-release-orphan-tags.py` | Поиск тегов без объекта GitHub Release. |
| `scripts/check-release-owed.py` | Поиск версии из исходников, которой ещё не соответствует тег. |
| `scripts/check-release-prompt.py` | Сверка шаблона внутри артефакта с шаблоном в исходном дереве. |
| `scripts/check-release-published.py` | Состояние публикации и сборки для указанного тега. |
| `scripts/check-release-tag.py` | Соответствие имени тега версии в помеченном дереве. |

**English summary.** [Agent.md](../Agent.md#optional-local-diagnostics) lists optional offline diagnostics for disposable checkouts and synthetic inputs. The tables here identify inherited upstream memory, merge and release tooling for source navigation only. Liflex approvals remain local to the owner.
