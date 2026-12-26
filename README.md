# [EMRG — оригинальный README / Original README](https://github.com/argszero/emrg/blob/master/README.md)

**Liflex** — форк EMRG, который развивает философию самоулучшения агента. Агент может менять собственный код и проверять результат. Вы решаете, какие изменения войдут в вашу версию и когда они начнут работать.

**Liflex** is a fork of EMRG that extends its philosophy of self-improvement. The agent can edit its own code and test the result. You decide which changes become part of your version and when they go live.

[Русский](#ru) · [English](#en) · [MIT](LICENSE)

<a id="ru"></a>

## Русский

### Как устроен форк

EMRG от [argszero и участников проекта](https://github.com/argszero/emrg) развивается по правилам своего сообщества. В Liflex у каждого владельца есть своя копия Git, свои модели и свой набор модулей. Можно попросить агента изменить привычный рабочий процесс, даже если такая функция нужна только вам.

Предположим, вы хотите видеть расходы по моделям рядом с чатом. Опишите это агенту. Он может изучить исходники, подготовить правку в отдельной рабочей копии и показать её вместе с результатами проверок. Пока вы обсуждаете предложение, открытые чаты продолжают работать. Для локального решения достаточно вашего согласия. Создавать задачу или запрос на слияние в GitHub не требуется.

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

### Как принимать изменения

В разделе **⇄ Изменения** собраны ваши поручения, предложения агента и обновления оригинала. Здесь можно запустить цикл самоулучшения и вернуться к результатам в удобный момент. В карточке видны различия по файлам и результаты проверок.

- **Принять** применяет проверенную редакцию. **Комментировать** сохраняет замечание без согласия на применение.
- **На доработку** возвращает правку агенту с вашим комментарием. Новая редакция снова проходит проверку и ждёт вашего решения.
- **Принять с условием** позволяет исключить отмеченные файлы после проверки. Для другого условия оставьте список пустым и опишите задачу. Агент покажет новую редакцию для повторного решения.
- Можно **отложить** или **отклонить** предложение, а начатую операцию — **отменить**, пока это доступно.

### Обновления оригинала и личные модули

Попросите в чате «Проверь оригинал» или нажмите **Проверить оригинал**. В разделе **Изменения** можно выбрать интервал 3, 6, 12 или 24 часа. По умолчанию автопроверка выключена. Первая сверка пройдёт при ближайшем простое. Следующие выполняются, пока EMRG запущен. Сама сверка не требует модели или дополнительного подтверждения.

Чтобы получить заключение, выберите модель **Самоулучшение** в «Провайдерах» и включите **Разбор обновлений агентом**. Для нового диапазона EMRG откроет отдельный сеанс без инструментов и отправит модели публичные изменения и результаты проверок. Заключение появится в карточке. Переписка, локальные правки и комментарии в запрос не входят. Отключение расписания или фоновой модели сбрасывает разрешение на разбор. Применить обновление можете только вы.

Посмотрите список коммитов и замечания по совместимости. Если конфликтует только Agent.md, EMRG попробует подготовить черновик с правилами форка без потери остальных изменений. При других конфликтах попросите агента адаптировать обновление. Для защищённых частей ядра нужна проверка в отдельной ветке. Если история оригинала переписана, можно пропустить версию, сохранив местный код и прежние исключения.

Исходники [личных модулей](docs/modules.md) открыты в этом форке. Каждый сам выбирает, какие панели включить. Черновик можно посмотреть сразу, а для включения нужен локальный коммит. Публикация в Liflex и предложение общей функции оригиналу требуют отдельных решений. Для оригинала готовьте отдельную историю без личных модулей.

### Как переключается версия

После завершения активных задач ядро переключается на принятую версию. Изменения React загружаются в открытом окне. При обновлении оболочки Electron окно автоматически открывается заново с прежним чатом, черновиками сообщений, вкладками редактора и комментариями к правкам. Перед переключением закончите работу с вложениями и формами, закройте вкладки терминала. При откате история чатов сохраняется. После успешного перехода на более новый коммит окно подтверждает готовность ядра и интерфейса и показывает версию EMRG, коммит и номер запуска.

Если вы меняли исходники вручную, создайте локальный коммит и нажмите **Изменения → Перечитать исходники**. Проверяйте код перед применением, поскольку он выполняется с правами вашей учётной записи.

Это версия для разработки. Задачи выполняет изолированный локальный планировщик. Таймер и пересылка сообщений между чатами из EMRG 0.4.53 в этом профиле отключены. Оболочка Liflex не загружает страницы и изображения с других машин через EMRG.

[Команды и ограничения](docs/fork-reference.md) · [Проверки](docs/fork-acceptance.md) · [Архитектура](docs/fork-architecture.md)

---

<a id="en"></a>

## English

### How the fork works

[argszero and the EMRG contributors](https://github.com/argszero/emrg) continue to develop the original project under their own community rules. In Liflex, each owner has a Git checkout, a choice of models and a set of optional modules. You can ask the agent to change a workflow even if you are the only person who needs it.

Suppose you want a breakdown of model costs next to your chat. Describe it to the agent. It can inspect the source, prepare a patch in a separate working tree and show you the changes and test results. Your chats stay available while you review the proposal. Your approval is enough for a local change. GitHub issues and pull requests are optional.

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

### Reviewing changes

**⇄ Изменения** (Changes) collects your requests, agent proposals and upstream updates. Start an improvement cycle here and return when convenient. Each card shows file differences and check results.

- **Принять** applies the reviewed revision. **Комментировать** records a comment without approving the change.
- **На доработку** sends the patch back to the agent with your instructions. The revised patch goes through checks and awaits your decision.
- **Принять с условием** can exclude selected files after verification. For any other condition, leave the file selection empty and describe your request. The agent will present the revised patch for another decision.
- **Отложить** defers a proposal, **Отклонить** rejects it and **Отменить** cancels an operation while cancellation is available.

### Upstream updates and personal modules

Ask the agent to check upstream or select **Проверить оригинал**. Choose a 3, 6, 12 or 24 hour interval in Changes. Automatic checks start disabled. Once enabled, the first check runs at idle and repeats while EMRG is running. Git comparison alone needs no model or additional approval.

For an advisory report, select the background model in Providers and enable **Разбор обновлений агентом**. A new range opens a separate tool-free EMRG session with the public patch and check results. No owner chat, local diff or comments are included. Disabling the timer or clearing the background model revokes this opt-in. When only Agent.md conflicts, EMRG can rehearse keeping the fork policy if no clean incoming changes would be lost. Applying an update still requires your decision.

Review the commits and compatibility notes. Ask the agent to adapt a conflicting update. Changes to protected core files require a tested integration branch. If upstream history is rewritten, you can skip that version while keeping your code and previous exclusions.

[Personal modules](docs/modules.md) are public in this fork. Each user chooses which panels to enable. Preview a draft immediately and commit it locally before enabling it. Publishing to Liflex and contributing a shared improvement upstream are separate decisions. Prepare a separate history without personal modules for upstream contributions.

### Switching versions

The core switches to the approved version after active work finishes. React changes load in the open window. Electron host changes reopen the window automatically with your chat, message drafts, editor tabs and pending review comments. Finish attachments and forms and close terminal tabs before switching. Rollback preserves chat history. After a successful update to a newer commit, the window confirms that the core and interface are ready and shows the EMRG version, commit and generation.

For manual edits, commit locally and choose **Изменения → Перечитать исходники**. Review code before applying it as it runs with your account permissions.

This is a development version. An isolated local scheduler runs desktop tasks. The EMRG 0.4.53 cross-session delivery tools and timer are disabled in this profile. The Liflex shell does not fetch remote pages or images through other EMRG machines.

[Commands and limits](docs/fork-reference.md) · [Verification](docs/fork-acceptance.md) · [Architecture](docs/fork-architecture.md)
