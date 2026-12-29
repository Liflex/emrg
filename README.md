# [EMRG — оригинальный README / Original README](https://github.com/argszero/emrg/blob/master/README.md)

**Liflex/EMRG** — открытый форк EMRG. Мы развиваем его как личного компаньона, с которым можно вести проекты, поручать работу другим моделям и менять сам инструмент по мере того, как меняются ваши задачи.

**Liflex/EMRG** is an open fork of EMRG. We are building a personal companion to help you carry projects forward, delegate work to other models and reshape the tool as your needs change.

[Русский](#ru) · [English](#en) · [MIT](LICENSE)

<a id="ru"></a>

## Русский

### Зачем этот форк

У [оригинального EMRG](https://github.com/argszero/emrg) мы переняли идею, что агент может улучшать собственный код. В Liflex у этого процесса есть личная цель. Если вы каждую неделю объясняете одно и то же, стоит разобраться, чего не хватает. Иногда достаточно записать принятое решение в проекте. Иногда пора изменить поведение самого агента. Оба решения могут быть полезны даже одному человеку.

**Что остаётся с вами при смене модели.** EMRG ведёт сеанс, предоставляет инструменты и управляет поручениями. Модель можно поменять прямо в чате. В [центре личности](docs/owner-persona-mode.md) Кай начинает с редактируемого описания своей роли. У предпочтений владельца, карты знаний, рабочих приёмов и решений проекта есть отдельные документы. Вы выбираете, какой модели и в какой области их открыть. Поиск по знаниям включается отдельно. Обычная беседа сама по себе не пополняет эти документы. При смене провайдера новая модель может получить историю обычного чата, включая ваши сообщения. Личные ответы доступны только в исходном соединении.

**Как ошибка становится улучшением.** Например, после очистки чата при возврате к старому сообщению снова появляется прежнее резюме. Вот как разобрать такую ошибку в EMRG.

1. Сохраните задачу в **На разбор** и продолжайте работу. Позже отправьте в обычном чате отдельную команду `Проведи самопроверку EMRG`. [Встроенные проверки](docs/self-checks.md) воспроизводят известные сценарии на вымышленных данных. Сценарий `history_rewind` проверяет, как EMRG выбирает резюме по сохранённой отметке очистки. Ошибки записи и повторное открытие чата проверяются отдельно.
2. Если сбой воспроизвёлся, отдельно попросите агента найти причину и предложить исправление. В **Изменениях** можно изучить правку и результаты испытаний в отдельной копии. Хорошая проверка ловит исходную ошибку, проходит после исправления и снова замечает ошибку, если её вернуть.
3. Выберите конкретную редакцию или отправьте её на доработку. Перед переключением EMRG ждёт завершения активных задач. В **Журнале функций** можно посмотреть, что вошло в запущенную версию. Решение о публикации принимается отдельно.

**Куда идём.** Мы хотим, чтобы компаньон помогал восстановить, как и почему менялись решения по проектам, и координировал внешних исполнителей через Herdr. Сегодня [AI TEAM](docs/owner-skills.md) внутри EMRG может запросить независимую оценку синтетического примера у одной или двух доступных моделей в режиме «Только чтение». Постоянная память обо всех разговорах и самостоятельное управление внешней командой в этот режим не входят.

**Что общее, что личное.** В открытый репозиторий входят код, переиспользуемые модули, документация и тесты с вымышленными данными. У каждого владельца своя установка. Переписка, личные документы, настройки, ключи и журналы остаются вне Git. Перед коммитом проверьте содержимое файлов, описание и сведения об авторе по [правилам проекта](AGENTS.md). `.gitignore` не уберёт данные из уже отслеживаемого файла или прошлых коммитов.

### Первый запуск в Windows

1. [Подготовьте исходники и создайте ярлык](docs/windows-fork.md). Понадобятся Git, PowerShell 7, uv и Node.js 24 с npm.
2. Откройте **EMRG Liflex** с рабочего стола. Запустится штатное окно EMRG с чатами, редактором, вложениями и терминалом. По умолчанию включены тёмная тема и русский язык. Язык меняется в **Настройки → Оформление → Язык**.
3. Откройте **⇄ Изменения → Провайдеры**. Выберите тип подключения и сохраните профиль. Назначьте модель для новых чатов. Фоновое самоулучшение и получение подзадач от других провайдеров включаются отдельно.

**Codex через ChatGPT.** В Windows установите Codex CLI и выполните `codex login`, если ещё не вошли. Нажмите **Подключить Codex**. EMRG проверит вход и загрузит доступные модели. Отметьте нужные модели, выберите общий уровень рассуждений, нажмите **Сохранить** и назначьте модель для новых чатов. Вводить ключ в EMRG не нужно. [Экспериментальный режим](docs/fork-architecture.md#managed-codex) проверен на CLI 0.180.0 и поддерживает текст. EMRG управляет историей и инструментами, а Codex получает контекст каждого шага. Ответ появляется целиком после проверки. История чата сохраняется, дополнительная фоновая обработка памяти для Codex отключена. При несовместимой версии подключение останавливается.

Над полем сообщения откройте список моделей. Пока чат не создан, выбор действует для новых чатов. В открытом чате модель и уровень рассуждений меняются только для этого чата со следующего сообщения. Пункт **Как в новых чатах** возвращает общие настройки. Уровни зависят от модели. Для старого профиля без списка уровней нажмите **Проверить Codex** и сохраните профиль повторно. В «Провайдерах» отдельно выберите модель и уровень для **Самоулучшения**, если хотите разрешить фоновую работу.

**HTTP.** Укажите адрес API, совместимого с OpenAI, названия моделей и при необходимости ключ.

Ярлык запускает код из папки Git. Vite преобразует интерфейс в памяти при запуске. Установщик и ручная сборка не нужны.

### Модели и личные данные

Профиль, ключи, настройки и история чатов хранятся на компьютере. Выбранный провайдер получает запрос и контекст задачи. Для фоновой правки укажите, какие файлы разрешено передать модели. Чтобы другой провайдер мог получать подзадачи, отдельно разрешите это в его настройках.

Модель над полем ввода можно сменить со следующего сообщения. Правила делегирования задаются в чате, например «В этом проекте поручай ревью второй модели». Если область действия неясна, агент должен её уточнить. Перед сохранением подтвердите текст и область действия. Правила можно посмотреть в **Провайдерах**.

**Личный режим.** В **⇄ → Личность** разрешите выдачу выбранной модели. Личный ход ограничен операциями центра. Доступ к документам проекта, самоправка и поиск по локальным знаниям требуют отдельных разрешений. Ваш ввод остаётся в истории. Личный ответ виден только в исходном открытом чате и после переподключения заменяется служебной строкой. Ожидающие сообщения идут отдельными ходами. Изменение настроек провайдеров, выбора модели в текущем чате или наследуемого общего выбора сбрасывает краткое продолжение и допуск к поиску. Возврат к прежней модели их не восстанавливает. [Личность и знания](docs/fork-reference.md#persona-reference).

**Навыки и AI TEAM.** В обычном чате владельца отправьте `Покажи локальные навыки` или `Прочитай навык example`. Список показывает имена, а пригодность текста проверяется при чтении. Прочитанный текст входит в историю обычного чата и доступен выбранной модели. Указания из навыка сами по себе не дают разрешений.

Чтобы продолжить исследование адаптера памяти, зафиксируйте редакцию и подготовьте синтетический пример с критериями. Отправьте `Покажи AI TEAM`, затем в режиме «Только чтение» отправьте `Запусти AI TEAM для проверки адаптера памяти` с кратким заданием. Штатные SOL и ASTRA проверяют контракт и изоляцию по переданному тексту. Нужны настроенные доступные модели и разрешение принимающего провайдера при делегировании между провайдерами. При недоступной роли отчёт будет неполным. У этой проверки нет доступа к профилю, внешнему Herdr и полноценному поиску в интернете. Дальнейшие изменения требуют вашего решения. [Команды и ограничения AI TEAM](docs/owner-skills.md).

### Как принимать изменения

В разделе **⇄ Изменения** собраны ваши поручения, предложения агента и обновления оригинала. Здесь можно запустить цикл самоулучшения и вернуться к результатам в удобный момент. В карточке видны различия по файлам и результаты проверок.

- **Принять** применяет проверенную редакцию. **Комментировать** сохраняет замечание без согласия на применение.
- **На доработку** возвращает правку агенту с вашим комментарием. Новая редакция снова проходит проверку и ждёт вашего решения.
- **Принять с условием** позволяет исключить отмеченные файлы после проверки. Для другого условия оставьте список пустым и опишите задачу. Агент покажет новую редакцию для повторного решения.
- Можно **отложить** или **отклонить** предложение, а начатую операцию — **отменить**, пока это доступно.

В **На разбор** можно сохранить поручение без модели. При действующем автоматическом допуске новое повышение приоритета распознанной диагностики сохраняет проверяемое намерение вместе с квитанцией. После сбоя постановка восстанавливается по нему без дубликата. Для прежнего приоритета без действительного намерения снова выберите «В начало очереди» на текущей версии поручения.

### Обновления оригинала и личные модули

Попросите в чате «Проверь оригинал» или нажмите **Проверить оригинал**. В разделе **Изменения** можно выбрать интервал 3, 6, 12 или 24 часа. По умолчанию автопроверка выключена. Первая сверка пройдёт при ближайшем простое. Следующие выполняются, пока EMRG запущен. Сама сверка не требует модели или дополнительного подтверждения.

Чтобы получить заключение, выберите модель **Самоулучшение** в «Провайдерах» и отдельно включите **Разбор обновлений агентом** при включённом расписании. Для подходящего диапазона EMRG откроет отдельный сеанс без инструментов и отправит модели публичные изменения и результаты проверок. В карточке будет обоснованная рекомендация и список недостающих проверок, если данных мало. Переписка, локальные правки и комментарии в запрос не входят. Отключение расписания или фоновой модели сбрасывает разрешение на разбор. Применение требует вашего решения.

Посмотрите список коммитов и замечания по совместимости. Если конфликтует только Agent.md, EMRG попробует подготовить черновик с правилами форка без потери остальных изменений. При других конфликтах попросите агента адаптировать обновление. Для защищённых частей ядра нужна проверка в отдельной ветке. Если история оригинала переписана, можно пропустить версию, сохранив местный код и прежние исключения.

В **Изменения → Журнал функций** видны локальные квитанции по диапазонам. Применённая запись показывает время завершённого запуска и SHA локального коммита. Отметка активной версии сверяется с запущенным коммитом. В истории видны записанные откаты и восстановленные коммиты. Фильтр **Пропущено** показывает отклонение, отмену и пропуск переписанной истории. Эти записи доступны только для просмотра. После отказа или отмены обновите сравнение. Доступный откат в «Изменениях» требует вашего подтверждения и проверяет предыдущую версию. В исходном режиме также нужна чистая рабочая копия запущенного коммита.

Исходники [личных модулей](docs/modules.md) открыты в этом форке. Каждый сам выбирает, какие панели включить. Черновик можно посмотреть сразу, а для включения нужен локальный коммит. Публикация в Liflex и предложение общей функции оригиналу требуют отдельных решений. Для оригинала готовьте отдельную историю без личных модулей.

### Как переключается версия

После завершения активных задач ядро переключается на принятую версию. Изменения React загружаются в открытом окне. При обновлении оболочки Electron окно автоматически открывается заново с прежним чатом, черновиками сообщений, вкладками редактора и комментариями к правкам. Перед переключением закончите работу с вложениями и формами, закройте вкладки терминала. При откате история чатов сохраняется. После успешного перехода на более новый коммит окно подтверждает готовность ядра и интерфейса и показывает версию EMRG, коммит и номер запуска.

Если вы меняли исходники вручную, создайте локальный коммит и нажмите **Изменения → Перечитать исходники**. Проверяйте код перед применением, поскольку он выполняется с правами вашей учётной записи.

Это версия для разработки. Задачи выполняет изолированный локальный планировщик. Таймер и пересылка сообщений между чатами из EMRG 0.4.53 в этом профиле отключены. Оболочка Liflex не загружает страницы и изображения с других машин через EMRG.

[Команды и ограничения](docs/fork-reference.md) · [Проверки](docs/fork-acceptance.md) · [Архитектура](docs/fork-architecture.md)

---

<a id="en"></a>

## English

### Why this fork exists

We inherited the idea that an agent can improve its own code from [the original EMRG project](https://github.com/argszero/emrg). Liflex gives that work a personal purpose. If you explain the same thing every week, what would help next time? Sometimes the answer is a project decision worth recording. Sometimes it is a change to the agent itself. Helping one person is enough reason to make either change.

**What stays with you when you change models.** EMRG manages the session, tools and delegation. You can switch models in the chat. In [Persona](docs/owner-persona-mode.md), Kai starts with an editable description of its role. Owner preferences, a knowledge map, working practices and project decisions have separate documents. You choose the recipient model and the scope it can access. Knowledge retrieval needs a separate opt-in. Ordinary conversation alone does not populate these documents. If you switch providers, the new model may receive ordinary chat history, including your messages. Personal replies stay on the original connection.

**How a failure leads to an improvement.** Suppose a previous summary reappears when you rewind a conversation after clearing it. Here is how to investigate that in EMRG.

1. Save a task in **For review** and keep working. Later, send `Проведи самопроверку EMRG` as a standalone message in an ordinary chat. The [built-in checks](docs/self-checks.md) replay known scenarios with synthetic data. The `history_rewind` scenario checks which summary EMRG selects given a saved marker for clearing history. Write failures and reopening the chat need separate tests.
2. If the check reproduces the failure, ask the agent separately to investigate and propose a fix. Open **Changes** to inspect the patch and the results of testing in a separate checkout. A useful test catches the original failure, passes with the fix and fails again if the fault is reintroduced.
3. Choose a specific revision or return it for another pass. EMRG waits for active tasks to finish before switching. The **Feature journal** shows what is in the running version. Publication requires a separate decision.

**Where we are headed.** We want a companion that helps reconstruct the reasons behind project decisions and coordinates external workers through Herdr. Today the built-in [AI TEAM](docs/owner-skills.md) can ask up to two available models to review a synthetic example you provide in read-only mode. It does not maintain a permanent memory of every conversation or manage an external team.

**What belongs in public.** This repository contains code, reusable modules, documentation and synthetic tests. Each owner has a separate installation. Keep conversations, personal documents, settings, credentials and logs out of Git. Follow the [project rules](AGENTS.md) to review file contents, commit messages and author details. `.gitignore` cannot remove data from tracked files or earlier commits.

### First launch on Windows

1. [Prepare the source and create the shortcut](docs/windows-fork.md). You will need Git, PowerShell 7, uv and Node.js 24 with npm.
2. Open **EMRG Liflex** from the desktop. It runs the original EMRG window with chats, editor, attachments and terminal. The defaults are dark mode and Russian. Switch languages under **Настройки → Оформление → Язык**.
3. Open **⇄ Изменения → Провайдеры**, choose the connection type and save the profile. Pick a default for new chats. Background improvement and delegation from other providers are separate choices.

**Codex with ChatGPT.** Install Codex CLI on Windows and run `codex login` if needed. Choose **Подключить Codex** to check your sign-in and load the available models. Select models and a shared reasoning effort, save the profile and pick a default for new chats. EMRG needs no API key for this connection. The [experimental integration](docs/fork-architecture.md#managed-codex) supports text with CLI 0.180.0. EMRG owns history and tool execution. Codex receives the context for each step. Answers appear after validation. Chat history persists, with background memory reflection disabled for Codex. An incompatible version stops the connection.

Use the model menu above the composer. Before a chat exists, it changes the default for new chats. In an open chat it changes only that chat from the next message. Choose **Как в новых чатах** to restore inheritance. The effort selector shows the levels supported by that model. Recheck and save older Codex profiles to load their capabilities. Background work requires its own model selection in Providers and has an independent effort setting.

**HTTP.** Enter an OpenAI-compatible API base URL, model names and an optional key.

The shortcut runs the source in your Git checkout. Vite transforms the interface in memory at startup. No installer or manual build is required.

### Models and personal data

Your profile, keys, settings and chat history are stored on your computer. The selected provider receives your request and the task context. For background edits, specify which files the model may receive. Enable delegation separately for each additional provider that may receive subtasks.

Switch models above the input to change the next turn. Set delegation rules in conversation, for example “Use the second model for reviews in this project.” The agent should ask if the scope is unclear. Confirm the wording and scope before saving. Review saved rules under **Провайдеры**.

**Personal mode.** In **⇄ → Личность** (Persona), authorize the selected model. A personal turn can use only Persona and Knowledge operations. Project documents, model self-editing and local knowledge retrieval require separate permissions. Your messages remain in ordinary history. A personal reply reaches only the original live chat and is replaced by a status line on reconnect. Queued messages run as separate turns. Provider configuration changes, a new choice in the current chat or a change to its inherited default invalidate private continuity and the retrieval grant. Returning to the previous model leaves them expired. [Persona and knowledge](docs/fork-reference.md#persona-reference).

**Skills and AI TEAM.** In an ordinary owner chat, send `List local skills` or `Read skill example`. Listing shows names. The content is checked when read and becomes part of ordinary chat history visible to the selected model. Skill guidance grants no permissions on its own.

To follow up on a memory adapter study, pin the revision and prepare a synthetic example with review criteria. Send `Show AI TEAM`, then switch to read-only mode and send `Запусти AI TEAM для проверки адаптера памяти` with a short brief. The built-in SOL and ASTRA reviewers check the contract and isolation using the supplied text. Their models must be available, with receiving-provider opt-in for cross-provider delegation. A missing reviewer leaves the report incomplete. This review has no access to the profile, external Herdr or general Internet search. Further changes require your decision. [AI TEAM commands and limits](docs/owner-skills.md).

### Reviewing changes

**⇄ Изменения** (Changes) collects your requests, agent proposals and upstream updates. Start an improvement cycle here and return when convenient. Each card shows file differences and check results.

- **Принять** applies the reviewed revision. **Комментировать** records a comment without approving the change.
- **На доработку** sends the patch back to the agent with your instructions. The revised patch goes through checks and awaits your decision.
- **Принять с условием** can exclude selected files after verification. For any other condition, leave the file selection empty and describe your request. The agent will present the revised patch for another decision.
- **Отложить** defers a proposal, **Отклонить** rejects it and **Отменить** cancels an operation while cancellation is available.

Save a request in **На разбор** (For review) without a model. With automatic research authorized, a fresh priority action for a supported diagnostic saves a verifiable intent with its receipt. Recovery can complete that enqueue after a restart without duplicating it. For an older priority without a valid intent, prioritize the current request revision again.

### Upstream updates and personal modules

Ask the agent to check upstream or select **Проверить оригинал**. Choose a 3, 6, 12 or 24 hour interval in Changes. Automatic checks start disabled. Once enabled, the first check runs at idle and repeats while EMRG is running. Git comparison alone needs no model or additional approval.

For an advisory report, select the background model in Providers and opt in to **Разбор обновлений агентом** while the schedule is enabled. An eligible range opens a separate tool-free EMRG session with the public patch and check results. The card shows a reasoned recommendation and follow-up checks if evidence is missing. Owner chat, local diffs and comments stay local. Disabling the schedule or clearing the background model revokes this opt-in. When only Agent.md conflicts, EMRG can rehearse keeping the fork policy if all clean incoming changes are preserved. Applying an update requires your decision.

Review the commits and compatibility notes. Ask the agent to adapt a conflicting update. Changes to protected core files require a tested integration branch. If upstream history is rewritten, you can skip that version while keeping your code and previous exclusions.

Open **Changes → Feature journal** for local receipts by upstream range. Applied entries show the completed launch time and local integration commit SHA. The active badge matches the running commit. The history shows recorded rollbacks and restored commits. **Skipped** lists read-only entries for rejection, cancellation and rewritten-history skips. Refresh the comparison after rejecting or cancelling an update. When available, rollback in Changes requires your confirmation and checks the previous version. Source mode also requires a clean checkout of the running commit.

[Personal modules](docs/modules.md) are public in this fork. Each user chooses which panels to enable. Preview a draft immediately and commit it locally before enabling it. Publishing to Liflex and contributing a shared improvement upstream are separate decisions. Prepare a separate history without personal modules for upstream contributions.

### Switching versions

The core switches to the approved version after active work finishes. React changes load in the open window. Electron host changes reopen the window automatically with your chat, message drafts, editor tabs and pending review comments. Finish attachments and forms and close terminal tabs before switching. Rollback preserves chat history. After a successful update to a newer commit, the window confirms that the core and interface are ready and shows the EMRG version, commit and generation.

For manual edits, commit locally and choose **Изменения → Перечитать исходники**. Review code before applying it as it runs with your account permissions.

This is a development version. An isolated local scheduler runs desktop tasks. The EMRG 0.4.53 cross-session delivery tools and timer are disabled in this profile. The Liflex shell does not fetch remote pages or images through other EMRG machines.

[Commands and limits](docs/fork-reference.md) · [Verification](docs/fork-acceptance.md) · [Architecture](docs/fork-architecture.md)
