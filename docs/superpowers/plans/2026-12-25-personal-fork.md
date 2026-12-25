# EMRG Personal Fork Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Владелец запускает Liflex/emrg из Git одним ярлыком, выбирает модели и модули, принимает изменения локально и продолжает работу после автоматической смены версии.

**Architecture:** Отдельная стартовая программа запускает один контроллер, который хранит решения, очередь и выбранную версию. Сервер EMRG выполняет работу текущего поколения, GUI и терминал наблюдают одну запись. Команды агента, тесты кандидата и модули получают ограниченную среду, публикацией распоряжается владелец.

**Tech Stack:** Python ≥3.11, uv, SQLite, Git worktree, Windows 11 Home x64, Electron, React, TypeScript, pytest, node:test, Vitest.

**Spec:** [Утверждённая спецификация 2.1](../specs/2026-12-25-personal-fork-design.md) · исходная редакция `c7b0e18e` · база приложения `93e129a4` (0.4.46).

## Global Constraints

- Один репозиторий Git, отдельные рабочие деревья для разработки, проверки и запуска. Основная папка владельца остаётся доступной для ручных правок.
- Обязательных GitHub Issues и PR нет. Владельцу принадлежат решения о применении и отдельно о публикации. Личные модули публичны в форке и не предлагаются оригиналу.
- «Принять с условием» разрешает однозначную доработку в указанных пределах без второго согласования после успешных проверок. Во всех спорных случаях решение возвращается владельцу.
- Профиль хранится исключительно локально. Выбранная для задачи модель получает её обычный рабочий контекст без дополнительных ограничений и запросов согласия.
- Смена принятой версии автоматическая, когда завершена активная работа. Автоматического принудительного завершения нет. Старт из исходников без установщика.
- При неподтверждённой изоляции остановить автоматическое исполнение непроверенного кода. До подтверждения изоляции реальные личные данные в испытаниях не используются.
- Сохранить микроядро, лицензирование, авторство и рекурсивную самоэволюцию. Обновлять правила, архитектуру и проверки вместе с соответствующим поведением.

## Review Focus

1. Два клиента одновременно решают одну карточку, затем один повторяет команду после потери ответа. Одна запись решения и одно применение (06).
2. Выбор модуля меняется на границе активации. До фиксации новый состав требует решения, после неё выбор действует на новой версии (09).
3. Изменился адрес провайдера во время длинного ответа. Ключ и адрес не расходятся даже при сжатии и создании заголовка (05).
4. Сервер получил сообщение, но не успел подтвердить его до аварии. Получатель восстанавливает ровно одно задание без повторения внешнего действия (03, 14).
5. Публичный итог совпадает, в одном из промежуточных коммитов осталось исключённое содержимое. Отправка невозможна до очистки истории и нового разрешения (12).

---

## Маршрут реализации

[А. Данные и права](#a) → [Б. Решения и самоэволюция](#b) → [В. Переключение](#c) → [Г. Клиенты и поставка](#d) → [Приёмка](#accept).

Это один план из четырёх проверяемых этапов. Их связывают один журнал решений и один протокол смены поколения. Номера обозначают порядок интеграции. Каждый этап проверять на синтетических данных до передачи на следующий. Состав исполнителей отделён от кода форка. Исследователи проверяют решения и результаты, права на изменение и принятие им не передаются. Каждый этап заканчивается работающим сценарием на изолированных данных. Завершение задачи означает локальный коммит в рабочей ветке. Слияние, отправка и смена рабочего экземпляра в эти команды не входят.

| Этап | Ответственность и файлы | Что показать после этапа |
|---|---|---|
| А · 01–05 | Новые `emrg/fork/` и `emrg/sandbox/win32/appcontainer.py`, адаптеры в `emrg/server/` | Два раздельных профиля, три адреса, безопасная остановка без изоляции, очередь переживает сбой |
| Б · 06–12 | Контроллер решений в `emrg/fork/`, шаблоны, `modules/`, инструменты Git | Два локальных цикла и два импорта, отзыв решения, добровольный модуль, чистая история |
| В · 13–15 | `emrg/server/daemon.py`, клиенты, `bootstrap/launch.py` | Смена и откат при работающих чатах, восстановление после падения контроллера |
| Г · 16–20 | `emrg/gui/`, `emrg/client/`, `scripts/`, правила, EN/RU | Сценарии владельца через настоящий ярлык и оба клиента |

### Рабочие решения исполнителя

- Предлагается каталог `%LOCALAPPDATA%\Liflex\EMRG\<installation_id>` вне Git. Один `control.sqlite3` с транзакциями `BEGIN IMMEDIATE` и `synchronous=FULL`. Запись только через контроллер, отдельная блокировка экземпляра, номер поколения и проверка права записи. Корень не выбирается по текущему каталогу. Переопределение пути в тестах только через явный параметр.
- В Python `db` означает `sqlite3.Connection`, `Path` из `pathlib`, `Record` означает `dict[str, object]` с проверкой полей на входе. Протокол v1 передаёт JSON по локальному каналу владельца. `Request` содержит `v, installation, request_id, op, payload`. `Reply` содержит `request_id, status, data`. Право на операцию определяет контроллер по подключению. Данные запроса сами по себе прав не дают. Канал сервера отделён от команд владельца.
- Первым кандидатом для стенда Windows служит [AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation). Для локальных секретов проверить пользовательскую [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata). Выбор механизма зависит от положительных и отрицательных испытаний на Windows 11 Home. Не считать наличие API доказательством изоляции.
- Граница тестов — временный корень, одноразовые базы, локальные репозитории и вымышленные профили. Для проверки внешних действий использовать управляемые имитаторы. Не запускать исходный клиент с обычным домашним каталогом. Не загружать кандидат в доверенный процесс даже для чтения манифеста.
- В PowerShell 7 из чистого рабочего дерева реализации проверить `git status --short --branch` и `git rev-parse HEAD`. Базу сверить с согласованным коммитом. Для подготовки зависимостей выполнить `uv sync --frozen`, `npm.cmd --prefix emrg/gui ci` и `npm.cmd --prefix emrg/gui/renderer ci` только в подготовительной среде. Не обновлять файлы фиксации версий заодно. Зафиксировать исходные результаты затронутых тестов. При изменении поведения заменить только конфликтующие утверждения, сохранить проверки отрицательных исходов.
- В задачах Test обозначает и новые, и существующие проверки. Если тестовый файл отсутствует, создать его. В каждой задаче первым делом написать указанный тест. Блоки показывают ключевые утверждения, импорты и фикстуры добавляются в названном тестовом файле. Для повторного запуска использовать ту же команду, ожидать код 0 и отсутствие пропусков обязательных сценариев. В PowerShell читать `$LASTEXITCODE` сразу после команды. При несовпадении ожидаемого результата остановить соответствующий шаг. При появлении чужой правки в перечисленных файлах отделить свою работу до индексации. Коммитить только названные пути и проверять `git diff --cached --check` перед коммитом.

<a id="a"></a>

## А. Данные и права

### Task 01: Отдельная установка и постоянные идентификаторы

**Files:**
- Create: `emrg/fork/__init__.py`, `emrg/fork/state.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Modify: `emrg/home_layout.py`, `emrg/config.py`, `emrg/agent.py`, `emrg/session.py`, `emrg/sessions_index.py`, `emrg/connect.py`, `emrg/__main__.py`, `emrg/server/__main__.py`, `DEVELOPMENT.md`
- Test: `tests/test_fork_state.py`, `tests/test_home_layout.py`, `tests/test_session.py`

**Interfaces:**
- Consumes: `config_dir() -> Path`, `session_dir(cwd: Path, session_id: str) -> Path`. Сохранить публичные сигнатуры.
- Produces: `open_state(root: Path, installation: str) -> sqlite3.Connection`, `bind(db: sqlite3.Connection, project: str, tree: Path) -> None`, `chat_dir(root: Path, installation: str, project: str, sid: str) -> Path`.

- [ ] В `test_tree_is_not_identity` связать два дерева одного проекта, открыть соседнюю установку, положить маркер в фиктивный исходный профиль.

```python
bind(db, "p", tree1)
before = session_dir(tree1, "s")
bind(db, "p", tree2)
assert session_dir(tree2, "s") == before
assert before == chat_dir(root, "a", "p", "s") != chat_dir(root, "b", "p", "s")
assert original.read_bytes() == marker
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_state.py tests/test_home_layout.py tests/test_session.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] В `state.py` зарегистрировать версию схемы, установку и отображение дерева в проект. Хранить память на уровне проекта, диалоги по идентификатору, соединение на уровне установки. Неизвестный путь не получает чужой проект автоматически.
- [ ] Перевести вычисление каталогов и индекса на привязку. Отключить старую миграцию домашнего каталога до первого чтения в обоих входах. При удалённом дереве разрешить чтение истории и остановить команду до перепривязки.
- [ ] Записать в AGENTS.md границы прямого поручения, локального решения и публикации, а в архитектуре и DEVELOPMENT.md владельцев данных и правило одной записи. В следующих задачах обновлять соответствующий раздел вместе с контрактом.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_state.py tests/test_home_layout.py tests/test_session.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/__init__.py emrg/fork/state.py AGENTS.md docs/fork-architecture.md emrg/home_layout.py emrg/config.py emrg/agent.py emrg/session.py emrg/sessions_index.py emrg/connect.py emrg/__main__.py emrg/server/__main__.py DEVELOPMENT.md tests/test_fork_state.py tests/test_home_layout.py tests/test_session.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: isolate installation and project state" -- $files
```

### Task 02: Проверяемая изоляция команд и потомков

**Files:**
- Create: `emrg/sandbox/win32/appcontainer.py`, `emrg/fork/execution.py`
- Modify: `emrg/sandbox/providers/win32.py`, `emrg/sandbox/contract.py`, `emrg/tools/bash_tool_v2.py`, `emrg/tools/pwsh_tool_v2.py`, `emrg/tools/file_policy.py`, `emrg/tools/registry.py`, `emrg/server/terminal.py`, `docs/fork-architecture.md`, `emrg/tools/base.py`, `emrg/sandbox/policy.py`
- Test: `tests/test_fork_isolation.py`

**Interfaces:**
- Consumes: Корень из 01 и `SandboxUnavailableError`. В тесте только синтетические файлы и служебные адреса стенда.
- Produces: `run_isolated(argv: list[str], workspace: Path, timeout: float) -> subprocess.CompletedProcess[bytes]`. При неподтверждённой защите исключение `SandboxUnavailableError` до запуска.

- [ ] В `test_untrusted_job` создать локальный тестовый процесс, который пишет итог проверок в JSON. Отдельно в `test_missing_isolation` подменить проверку доступности механизма на отрицательную. Последние две строки относятся к этому тесту.

```python
report = json.loads(run_isolated(probe, work, 30).stdout)
assert report["own_write"] is True
assert report["denied"] == ["profile", "other_chat", "git", "controller", "network", "child_network"]
with pytest.raises(SandboxUnavailableError):
    run_isolated(probe, disabled_workspace, 30)
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_isolation.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] В `appcontainer.py` проверить запуск с отдельными правами на каталог задания и необходимые компоненты среды. Передавать минимум окружения, без профиля и рабочих соединений. Использовать внешний наблюдатель стенда для сверки запрещённых обращений и успешный контроль самого наблюдателя.
- [ ] В `execution.py` централизовать применение политики к командам, тестам, инструментам, дочерним процессам и модулям. Отделить ручной терминал владельца от запуска агентом. При отказе исключить повтор без защиты. Права на доверенные операции и общие данные Git остаются у контроллера.
- [ ] Записать в архитектуре фактический результат испытания на Home. При провале оставить только просмотр и ручную работу, продолжить независимые проверки без выполнения непроверенного кода. Не объявлять автоматический путь готовым.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_isolation.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/sandbox/win32/appcontainer.py emrg/fork/execution.py emrg/sandbox/providers/win32.py emrg/sandbox/contract.py emrg/tools/bash_tool_v2.py emrg/tools/pwsh_tool_v2.py emrg/tools/file_policy.py emrg/tools/registry.py emrg/server/terminal.py docs/fork-architecture.md emrg/tools/base.py emrg/sandbox/policy.py tests/test_fork_isolation.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: confine candidate jobs and fail closed" -- $files
```

### Task 03: Очередь и запись поколения на диске

**Files:**
- Create: `emrg/fork/journal.py`
- Modify: `emrg/fork/state.py`, `docs/fork-architecture.md`
- Test: `tests/test_fork_journal.py`

**Interfaces:**
- Consumes: `open_state(root: Path, installation: str) -> sqlite3.Connection` из 01.
- Produces: `Journal(db)` с `enqueue(rid: str, sid: str, text: str) -> str`, `receive(rid: str, generation: int) -> bool`, `switch(expected: int, bundle: str) -> int`, `recover() -> Record`.

- [ ] В `test_restart_after_receive` закрыть процесс сразу после подтверждённой записи, до ответа. Создать новый Journal из той же базы.

```python
assert j.enqueue("r", "s", "текст") == "r"
assert j.receive("r", 1)
j = reopen()
assert not j.receive("r", 1)
assert j.recover()["jobs"] == ["r"]
assert j.switch(1, "next") == 2
with pytest.raises(ValueError):
    j.switch(1, "old")
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_journal.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Ввести строки `active(generation,bundle,previous,phase)`, `messages(rid,sid,text,state)`, `jobs(rid,state,result)` и сроки расписания с уникальным `task_id,slot`. В пределах установки `rid` уникален, повтор с другим телом отвергается. Фиксировать приём и задание одной транзакцией.
- [ ] Менять поколение только сравнением текущего номера в транзакции. Проверять поколение на каждой выдаче. После сбоя вернуть состояния ожидающих и принятых заданий, начатый неизвестный эффект перевести в `inspect`. Не восстанавливать пустую базу поверх неизвестной схемы.
- [ ] Проверить перезапуск с сохранённой базой для обеих сторон фиксации. Получение сообщения не подтверждать до записи. Для `switch` не оставлять публичной команды прямой смены поколения. Связать переход с решением и составом в 14.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_journal.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/journal.py emrg/fork/state.py docs/fork-architecture.md tests/test_fork_journal.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: persist generation and idempotent inbox" -- $files
```

### Task 04: Локальный профиль без облачного входа

**Files:**
- Create: `emrg/fork/profiles.py`, `emrg/fork/secrets.py`
- Modify: `emrg/server/remote_config.py`, `emrg/server/config_apply.py`, `emrg/server/relay.py`, `emrg/server/daemon.py`, `emrg/server/upgrade.py`, `emrg/server/__main__.py`, `emrg/client/login_flow.py`, `emrg/config.py`, `emrg/skills/installer.py`, `emrg/server/llm.py`
- Test: `tests/test_fork_profiles.py`, `tests/test_config_apply.py`, `tests/test_remote_config.py`, `tests/test_relay_link.py`

**Interfaces:**
- Consumes: `open_state` (01). Поля провайдера `id, url, models, capabilities, key_ref`. Модель без ключа допустима.
- Produces: `Profiles(db, vault)` с `save(provider: Record, secret: str | None) -> str`, `list_public() -> list[Record]`, `select(scope: str, provider: str, model: str) -> None`. `Vault.put(ref: str, value: str) -> None`, `Vault.get(ref: str) -> str`.

- [ ] В `test_offline_first_start` вызвать входы старта, сохранения и завершения на фальшивом профиле оригинала. Перехватить транспорт, журнал и публичный ответ.

```python
assert profiles.save(provider, "TEST_ONLY") == "A"
assert "TEST_ONLY" not in repr(profiles.list_public()) + caplog.text
assert original.read_bytes() == marker
assert requests_seen == []
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_profiles.py tests/test_config_apply.py tests/test_remote_config.py tests/test_relay_link.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Хранить адреса, модели, выбранные профили и версии ссылок в локальной базе. В Vault зашифровать секрет для текущего пользователя, хранить отдельно от базы и Git. Никогда не возвращать секрет через протокол настроек. При смене адреса требовать явную новую привязку ключа.
- [ ] Вывести из рабочих входов вход через сервис оригинала, перенос TOML, relay, сетевые проверки релиза и обновления навыков. Старые команды возвращают локальное объяснение. Сохранить автономные настройки, историю и просмотр карточек при пустом списке. Действия с моделью показывают `needs_model`.
- [ ] Разделить тесты исторических обработчиков и тесты недостижимости из запущенного форка. Проверить ошибки, повторный вход и отсутствие самопроизвольных обращений.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_profiles.py tests/test_config_apply.py tests/test_remote_config.py tests/test_relay_link.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/profiles.py emrg/fork/secrets.py emrg/server/remote_config.py emrg/server/config_apply.py emrg/server/relay.py emrg/server/daemon.py emrg/server/upgrade.py emrg/server/__main__.py emrg/client/login_flow.py emrg/config.py emrg/skills/installer.py emrg/server/llm.py tests/test_fork_profiles.py tests/test_config_apply.py tests/test_remote_config.py tests/test_relay_link.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: store profiles locally and retire cloud startup" -- $files
```

### Task 05: Маршрут модели на весь ход

**Files:**
- Create: `emrg/fork/routes.py`
- Modify: `emrg/server/model_scope.py`, `emrg/server/llm.py`, `emrg/server/daemon.py`, `emrg/server/scheduler.py`, `emrg/server/redaction.py`, `emrg/tools/session_model_tool.py`
- Test: `tests/test_fork_routes.py`, `tests/test_llm.py`, `tests/test_session_model_and_messages.py`

**Interfaces:**
- Consumes: `Profiles.select(scope: str, provider: str, model: str) -> None`, `Vault.get(ref: str) -> str`. Области `default`, `chat/<sid>`, `background`.
- Produces: Неизменяемый `Route(provider, model, url, key_ref, context_window, vision)`. `resolve(profiles: Profiles, scope: str, parent: Route | None = None) -> Route`.

- [ ] В `test_interleaved_routes` запустить два чата и фоновый цикл на трёх локальных имитаторах. Между частями ответа поменять выбор первого чата. В `test_refusal` вернуть ошибку модели.

```python
assert seen["A"] == ["turn", "title", "compact", "child"]
assert seen["B"] == ["second_chat", "next_turn"]
assert seen["C"] == ["evolution", "assessment"]
assert background_payload == [feedback, comment, tool_result]
assert wrong_keys == retries_elsewhere == []
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_routes.py tests/test_llm.py tests/test_session_model_and_messages.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Решать маршрут при старте хода и передавать его при вызовах заголовка, сжатия, оценки и потомков. Ребёнок наследует снимок, кроме явно заданного более узкого правила. Для независимого вызова вне хода разрешать выбор по исходному диалогу или фоновому процессу.
- [ ] В `llm.py` брать адрес, параметры и ссылку на ключ из одного снимка. Не пересылать ключ при смене адреса. Не менять глобальную конфигурацию между запросами. Ошибка, удаление и недоступность останавливают запрос без перехода к другому получателю. Журналировать назначение и исход без тела и секретов.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_routes.py tests/test_llm.py tests/test_session_model_and_messages.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/routes.py emrg/server/model_scope.py emrg/server/llm.py emrg/server/daemon.py emrg/server/scheduler.py emrg/server/redaction.py emrg/tools/session_model_tool.py tests/test_fork_routes.py tests/test_llm.py tests/test_session_model_and_messages.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: pin provider and credentials to each turn" -- $files
```

<a id="b"></a>

## Б. Решения и самоэволюция

### Task 06: Карточки и решения владельца

**Files:**
- Create: `emrg/fork/cards.py`, `emrg/fork/control.py`
- Modify: `emrg/fork/state.py`, `emrg/protocol.py`, `docs/fork-architecture.md`
- Test: `tests/test_fork_cards.py`, `tests/test_protocol.py`

**Interfaces:**
- Consumes: `Journal(db)` и `Request`, `Reply` из общего контракта. Идентификатор редакции и номер состояния различаются.
- Produces: `Cards(db).create(source: str, base: str, summary: str) -> str`, `Cards.get(cid: str) -> Record`, `Cards.decide(cid: str, rev: int, version: int, action: str, rid: str, comment: str = "", scope: Record | None = None) -> str`. `dispatch(peer: str, request: Record) -> Record`.

- [ ] В `test_racing_decisions` соединить два клиента с одной проверенной редакцией. Сымитировать потерю ответа и повтор, затем перезапуск. В `test_non_owner` подать цитату и запрос из фонового канала.

```python
assert sorted(race_results) == ["accepted", "stale"]
assert replay == original_reply
assert reopened.get(cid)["applications"] == 0
assert non_owner_reply["status"] == "denied"
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_cards.py tests/test_protocol.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Ввести таблицы карточек, редакций, комментариев, решений и квитанций команд. Сохранять источник, тему, базу, сравнения, проверки, риски, обсуждение, диалог, причину ожидания и хронологию отдельно от Git. Сравнить версии, записать решение и квитанцию одной транзакцией. Повтор того же rid с иным содержимым отклонить.
- [ ] В `control.py` обслуживать запросы владельца через локальный именованный канал установки из доверенных клиентов. Внутренний peer брать из установленного подключения. Запретить агенту, модулям, чату как тексту и удалённым интерфейсам операции владельца. Поддержать `list, detail, comment, decide, history`.
- [ ] Реализовать переходы `reject → rejected`, `revise → editing`, `accept → waiting`, `condition → checking`, `defer → deferred`, `cancel → cancelled` до фиксации. После неё возвращать `rollback_required`. Разрешать повторное рассмотрение отложенных. Комментарий сам не меняет согласие. Для accept требовать действительную проверенную редакцию. Состояние waiting означает ожидание активации. Проверить восстановление после сбоя после записи решения до ответа клиенту.
- [ ] Закрепить схему `Card`. Обязательные поля — `id, rev, version, source, state, base, summary, paths, diff, previous_diff, checks, risks, permissions, modules, comments, dialog, blockers, applications`. Для решения передавать `id, rev, version, action, comment, scope`. В ответе на устаревшее решение возвращать текущую запись.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_cards.py tests/test_protocol.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/cards.py emrg/fork/control.py emrg/fork/state.py emrg/protocol.py docs/fork-architecture.md tests/test_fork_cards.py tests/test_protocol.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: serialize local decisions across clients" -- $files
```

### Task 07: Изолированные деревья и поручения владельца

**Files:**
- Create: `emrg/fork/trees.py`
- Modify: `emrg/server/git_utils.py`, `emrg/server/scheduler.py`
- Test: `tests/test_fork_trees.py`

**Interfaces:**
- Consumes: `Cards(db).create(source: str, base: str, summary: str) -> str`, `bind(db: sqlite3.Connection, project: str, tree: Path) -> None`.
- Produces: `Trees(repo: Path, root: Path).prepare(base: str, cid: str) -> Path`, `Trees.capture(work: Path, paths: list[str], before: Record) -> str`, `Trees.sync(target: str) -> str`.

- [ ] В `test_dirty_checkout` создать временный репозиторий с подготовленной, незавершённой и неотслеживаемой правками. В `test_direct_order` изменить только явно порученную часть.

```python
assert trees.prepare(base, cid) != repo
assert owner_snapshot(repo) == before
assert changed_paths(candidate) == ["owned.py"]
assert trees.sync(candidate) == "deferred"
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_trees.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Создать контроллером отдельное detached-дерево от последней успешно запущенной версии. Для первого запуска потребовать конкретный выбранный локальный коммит. Не выдавать исполнителю доступ к общим служебным файлам Git. Операции вести из доверенного процесса. Отключить старое автоматическое подтягивание и stash планировщика.
- [ ] Прямую правку в указанной владельцем папке разрешать только в записанных пределах поручения. Сравнить исходный снимок, порученную разницу и текущие файлы до записи. При пересечении остановиться с конфликтом. Для проверки воспроизвести только собственную разницу в дереве предложения. При синхронизации основной папки по запросу разрешить только чистое совпадающее направление без расхождения истории. При перекрытии пользовательского и агентского изменений в одном файле отдельно проверить сохранение исходного индекса и незатронутых фрагментов.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_trees.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/trees.py emrg/server/git_utils.py emrg/server/scheduler.py tests/test_fork_trees.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: preserve owner edits while preparing proposals" -- $files
```

### Task 08: Сборка, доказательство условия и отзыв согласия

**Files:**
- Create: `emrg/fork/bundles.py`, `emrg/fork/conditions.py`
- Modify: `emrg/fork/cards.py`, `emrg/fork/control.py`
- Test: `tests/test_fork_conditions.py`

**Interfaces:**
- Consumes: `run_isolated` (02), `Cards.decide` (06), `Trees.prepare` (07). `scope` содержит разрешённые пути и части, ожидаемый результат, затрагиваемые правила и идентификаторы доверенных проверок.
- Produces: `prepare_bundle(tree: Path, modules: Record, policy: Record) -> Record`, `verify_bundle(bundle: Record) -> bool`, `resolve_condition(db: sqlite3.Connection, cid: str, child: Record, checks: Record) -> str`.

- [ ] В `test_conditional_revision` проверить исключение кнопки и модуля, добавление обязательного теста, затем провал и успешный повтор. В `test_bundle_changed` заменить только собранный интерфейс.

```python
assert successful["active_candidate"] == child_id != original_id
assert decision_count == 1
assert failed_then_passed == outside_scope == missing_check == "review"
assert not verify_bundle(tampered)
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_conditions.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Зафиксировать базу, коммит и дерево, версию контроллера и схемы, контрольные суммы фактических зависимостей, интерфейса и включённых модулей с правами. Связать с версией проверок и их выводом. Собирать из lock-файлов отдельно при изменении входов. Загрузку зависимостей отделить от выполнения кода сборки. Локальный выбор модели в состав не включать. Команды подготовки соответствуют 19. На данном этапе проверить на двух локальных комплектах без сети.
- [ ] В `conditions.py` сравнить разрешённую разницу с итогом, неизменность прочих частей и результат заданных до начала испытаний проверок. Использовать правила работающей версии, в том числе для прямо порученной правки правил. Слова модели не заменяют результат. Применим только проверенный потомок.
- [ ] При неопределённости, изменении базы, состава, границ либо провале, отсутствии или пропуске обязательного теста снять право применения с причиной. Повторный успех его не возобновляет. Возврат на доработку всегда создаёт новую редакцию той же карточки.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_conditions.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/bundles.py emrg/fork/conditions.py emrg/fork/cards.py emrg/fork/control.py tests/test_fork_conditions.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: bind consent to the checked bundle and condition" -- $files
```

### Task 09: Каталог модулей и смена прав

**Files:**
- Create: `emrg/fork/modules.py`, `modules/version-summary/module.json`, `modules/version-summary/panel.json`, `docs/modules.md`
- Modify: `emrg/mcp/manager.py`, `emrg/skills/loader.py`, `emrg/fork/control.py`, `emrg/fork/cards.py`, `docs/skills.md`
- Test: `tests/test_fork_modules.py`, `tests/test_mcp.py`

**Interfaces:**
- Consumes: `run_isolated` (02), `prepare_bundle` (08), база и журнал контроллера. Формат JSON v1 с `id, version, api_min, api_max, kinds, requires, permissions, entry`.
- Produces: `catalog(root: Path, api: int) -> list[Record]`, `set_enabled(db: sqlite3.Connection, mid: str, enabled: bool, grants: list[str]) -> str`, `acquire(mid: str) -> ContextManager[Record]`. Для вызова в тесте `existing_call` — запись, возвращённая контекстным менеджером.

- [ ] В `test_disable_between_accept_and_activate` удерживать незавершённый вызов. В `test_catalog_errors` проверить пустую поставку, цикл, конфликт имени, расширение прав и несовместимость.

```python
assert catalog(absent, 1) == []
assert existing_call["version"] == old_version
assert new_call_denied and card["state"] == "review"
assert same_choice == "unchanged"
assert after_activation["generation"] == 2
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_modules.py tests/test_mcp.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Обнаруживать только поставленные манифесты каталога форка. По умолчанию всё выключено. Проверять диапазон API, зависимости и права до подключения, возвращать причину и последнюю ошибку. Для навыка, локального MCP, шаблона и панели указать отдельные адаптеры. Не выполнять код из открытого проекта. Пример панели читает только публичную сводку версии без сети.
- [ ] Сохранять выбор отдельно от исходников. Закрыть новые вызовы сразу при отключении, дождаться старых до освобождения реализации. При невозможности изоляции версий отложить замену. При новых правах запросить согласие, отказ сохраняет действующий состав.
- [ ] Предварительно показывать предупреждение. При смене состава до фиксации в одной транзакции сохранить выбор и отменить ожидающее применение. Вернуть обычную работу и запустить перепроверку без автоматического восстановления согласия. После фиксации менять состав новой версии. Тот же выбор ничего не отменяет. Описать интерфейс модуля и проверку без каталога.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_modules.py tests/test_mcp.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/modules.py modules/version-summary/module.json modules/version-summary/panel.json docs/modules.md emrg/mcp/manager.py emrg/skills/loader.py emrg/fork/control.py emrg/fork/cards.py docs/skills.md tests/test_fork_modules.py tests/test_mcp.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: load optional modules and serialize local selection" -- $files
```

### Task 10: Самоэволюция без внешних поручений

**Files:**
- Create: `emrg/fork/evolution.py`, `emrg/server/fork_evolution.md`
- Modify: `emrg/server/scheduler.py`, `emrg/server/rants.py`, `emrg/tools/submit_rant_tool.py`, `emrg/server/prompts/system.j2`, `emrg/server/prompts/vibe_check.j2`, `emrg/skills/registry.py`, `Agent.md`, `AGENTS.md`, `emrg/fork/control.py`
- Test: `tests/test_fork_evolution.py`, `tests/test_scheduler.py`, `tests/test_prompt_templates.py`, `tests/test_evolution_prompt_issue_rule.py`, `tests/test_evolution_prompt_merge_condition.py`

**Interfaces:**
- Consumes: `Cards.create` (06), `Trees.prepare` (07), проверки (08), `resolve` (05), каталог (09).
- Produces: `async cycle(db: sqlite3.Connection, task: Record) -> str | None`, `render_task(kind: str, context: Record) -> str`. Цикл возвращает номер карточки или `None` для пустого результата.

- [ ] В `test_two_cycles_without_github` отдать фоновому имитатору отзыв, отклонить исправление и начать следующий цикл. Отдельно проверить доработку, условие, отсутствие улучшения и неизвестный тип.

```python
assert next_context["last_decision"] == "rejected"
assert repeated_proposal is None
assert outbound_except_selected_model == []
assert pending_model_calls == 0
with pytest.raises(ValueError):
    render_task("unknown", {})
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_evolution.py tests/test_scheduler.py tests/test_prompt_templates.py tests/test_evolution_prompt_issue_rule.py tests/test_evolution_prompt_merge_condition.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Привязать `_run_evolution_cycle` и `_build_evolution_prompt` к локальной цепочке отзыв → анализ → предложение → проверка → карточка. Сохранять итог, отказ, применение и откат для следующего цикла. Не занимать поток модели при ожидании решения. Запускать доработку с историей комментариев.
- [ ] Разрешать шаблоны принятой версии по явному списку и проверять собранный запрос с инструментами, навыками и локальными дополнениями. Инструкции кандидата и сторонние комментарии передавать как данные. Исключить задачи с рассылками, публикациями, ответами сообществам и автоматическим обновлением навыков. Не выдавать инструмент решения, доступ к профилю или публикации.
- [ ] Сохранить старый `emrg/server/evolution_prompt.md` только как исторический материал вне активного выбора и автоматического возврата по умолчанию. Отделить его проверки GitHub от тестов активного шаблона. Заменить в Agent.md и AGENTS.md обязательные внешние действия правилами форка.
- [ ] Для поручения из чата или карточки зарегистрировать `order` с целью и областью. Разрешить агенту выполнить прямую правку 07 без создания автоматического цикла. По окончании перейти к проверке 08. Не приравнивать поручение к разрешению на применение.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_evolution.py tests/test_scheduler.py tests/test_prompt_templates.py tests/test_evolution_prompt_issue_rule.py tests/test_evolution_prompt_merge_condition.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/evolution.py emrg/server/fork_evolution.md emrg/server/scheduler.py emrg/server/rants.py emrg/tools/submit_rant_tool.py emrg/server/prompts/system.j2 emrg/server/prompts/vibe_check.j2 emrg/skills/registry.py Agent.md AGENTS.md emrg/fork/control.py tests/test_fork_evolution.py tests/test_scheduler.py tests/test_prompt_templates.py tests/test_evolution_prompt_issue_rule.py tests/test_evolution_prompt_merge_condition.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: route recursive improvement through local proposals" -- $files
```

### Task 11: Последовательный импорт оригинала

**Files:**
- Create: `emrg/fork/imports.py`
- Modify: `emrg/fork/trees.py`, `emrg/fork/control.py`, `emrg/server/scheduler.py`
- Test: `tests/test_fork_imports.py`

**Interfaces:**
- Consumes: `Trees.prepare` (07), `catalog` (09), `prepare_bundle` (08), `Cards.create` (06). В тесте оригинал — локальное зеркало.
- Produces: `preview_import(db: sqlite3.Connection, source: str, tip: str) -> str | None`, `reconcile(db: sqlite3.Connection, active: str) -> list[str]`.

- [ ] В `test_consecutive_ranges` воспроизвести два импорта с конфликтом, исключённой частью и зависимым продолжением. Принять две независимые карточки на одной базе и переключить первую.

```python
assert second["blocked_by"] == ["excluded_part"]
assert broken_module in second["conflicts"]
assert competing["state"] == "review"
assert owner_snapshot(repo) == before and not pushes
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_imports.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] При запросе либо включённом расписании читать только заданный оригинал. Хранить отдельно просмотренный диапазон, принятые части и исключения, включая отменённые. Не сдвигать принятую базу при просмотре. При непонятной зависимости или изменившейся истории возвращать на разбор.
- [ ] В отдельном дереве показать итог разрешения конфликтов. Сверить правила запуска, адреса, зависимости, шаблоны и все модули при смене API. Для сломанного включённого модуля дать выбор отложить, адаптировать или явно отключить. После перехода либо отката перестроить затронутые предложения и сохранить обсуждения без старого согласия.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_imports.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/imports.py emrg/fork/trees.py emrg/fork/control.py emrg/server/scheduler.py tests/test_fork_imports.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: track upstream ranges and excluded changes" -- $files
```

### Task 12: Отдельное разрешение на публикацию

**Files:**
- Create: `emrg/fork/publication.py`
- Modify: `emrg/fork/control.py`, `emrg/server/git_utils.py`
- Test: `tests/test_fork_publication.py`

**Interfaces:**
- Consumes: Доверенный Git из 07, канал владельца из 06, состав из 08. Получатель и база задаются отдельно от решения о запуске.
- Produces: `preview_publication(repo: Path, destination: str, base: str, tip: str) -> Record`, `publish(preview: Record, grant: Record) -> str`.

- [ ] В `test_same_tree_different_history` создать две истории с идентичным итогом и синтетической исключённой строкой только у предка первой. Использовать два локальных приёмника и имитатор PR.

```python
assert dirty["tree"] == clean["tree"]
assert dirty["blocked"] and not clean["blocked"]
assert publish(clean, changed_recipient) == "denied"
assert upstream_modules == [] and original_branch == before
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_publication.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Показывать адрес, ветку, базу, новые коммиты, сообщения и всю открываемую историю. Для истории с исключёнными материалами собрать чистый результат отдельно от согласованной публичной базы и проверить заново. Не переписывать исходную ветку. При сомнениях остановить публикацию.
- [ ] Связать отдельное одноразовое решение с точным получателем и составом. Для origin разрешить выбранные публичные модули. Для предложения оригиналу отделить общий механизм от личных изменений, проверить без modules и запросить отдельное разрешение на PR. Прямую автоматическую запись в upstream исключить. В испытаниях не обращаться на GitHub.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_publication.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/publication.py emrg/fork/control.py emrg/server/git_utils.py tests/test_fork_publication.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: review reachable history before separate publication" -- $files
```

<a id="c"></a>

## В. Переключение

### Task 13: Остановка выдачи новых задач без обрыва начатых

**Files:**
- Create: `emrg/fork/activity.py`
- Modify: `emrg/server/daemon.py`, `emrg/server/scheduler.py`, `emrg/server/inbox.py`, `emrg/server/terminal.py`, `emrg/mcp/manager.py`, `emrg/memory.py`
- Test: `tests/test_fork_activity.py`, `tests/test_inbox.py`, `tests/test_daemon.py`

**Interfaces:**
- Consumes: `Journal.enqueue(rid: str, sid: str, text: str) -> str`, `Journal.receive(rid: str, generation: int) -> bool` (03).
- Produces: `Activity.enter(kind: str, parent: str | None = None) -> str`, `Activity.leave(token: str) -> None`, `Activity.drain() -> list[str]`, `Activity.resume() -> None`, `Activity.blockers() -> list[str]`.

- [ ] В `test_child_after_drain` начать долгий ответ и терминал, во время ожидания отправить сообщение и ответить на запрос разрешения. Отменить исходный ход. В `test_empty_chat` оставить открытым пустой чат.

```python
assert set(active.drain()) == {turn, terminal}
child = active.enter("child", parent=turn)
assert child in active.blockers()
assert independent_cycle_started is False
assert queued_after_cancel == ["new"]
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_activity.py tests/test_inbox.py tests/test_daemon.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Учитывать ответы, команды, вложенные задачи, память, разрешения, загрузки, терминалы, циклы и вызовы модулей до фактического завершения. Пропускать продолжение только по живому родителю. Восстанавливать обычную выдачу при отмене или ручной отсрочке. Ручное возобновление после отсрочки повторно проверяет решение и запускает ожидание.
- [ ] Перевести входящие запросы GUI, терминала, служебной почты и расписания на журнал до подтверждения. Не отдавать очередь перехода старому `_start_turn`, подмешиванию в активный ответ и удалению отмеченных строк inbox. Не запускать второе задание из исторической очереди. При пустых блокировках продолжить переключение автоматически.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_activity.py tests/test_inbox.py tests/test_daemon.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/activity.py emrg/server/daemon.py emrg/server/scheduler.py emrg/server/inbox.py emrg/server/terminal.py emrg/mcp/manager.py emrg/memory.py tests/test_fork_activity.py tests/test_inbox.py tests/test_daemon.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: drain root work while allowing descendants" -- $files
```

### Task 14: Активация и поздний откат

**Files:**
- Create: `emrg/fork/delivery.py`, `emrg/fork/snapshot.py`
- Modify: `emrg/fork/control.py`, `emrg/fork/journal.py`, `emrg/server/daemon.py`, `emrg/server/__main__.py`, `emrg/server/scheduler.py`, `emrg/session.py`, `docs/fork-architecture.md`
- Test: `tests/test_fork_delivery.py`, `tests/test_fork_rollback.py`

**Interfaces:**
- Consumes: `Activity.drain` (13), `verify_bundle` (08), `Journal.switch` (03), `reconcile` (11).
- Produces: `async transition(cid: str, expected: int) -> str`, `async rollback(target: str, expected: int) -> str`, `check_snapshot(snapshot: Path, target: str) -> bool`. В `EmrgServer.serve` добавить явный режим `probe`.

- [ ] В `test_cutover_crashes` прерывать процесс до и после записи версии, приёма и ответа. В `test_late_rollback` принять новое сообщение с результатом инструмента, отдельно испытать несовместимое состояние.

```python
assert effects_before_ready == []
assert (writers, schedulers, jobs_for_rid) == (1, 1, 1)
assert unknown_effect == "inspect" and retries == 0
assert restored_history == latest_history
assert incompatible == "blocked" and current_still_serves
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_delivery.py tests/test_fork_rollback.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] При начале ожидания и непосредственно перед фиксацией сверять версию, базу, состав, модули, проверки и согласие. После освобождения работы сохранить текущий чат, открытые диалоги, черновики, вложения, цели, память, результаты, модели и расписание. Передать клиентам сводку оставшейся работы. Неподключённый GUI не блокирует терминал.
- [ ] Проверить новую версию на копии без рабочих миграций, relay, MCP, сети, планировщика и выдачи заданий. Отмена и фиксация используют одну транзакцию базы контроллера. Отмену до фиксации завершить возвратом владельца записи и очереди. После фиксации разрешить работу только восстановленному поколению. Удерживать выдачу заданий до восстановления клиентов. При аварии проверять блокировку старого поколения до старта планировщика нового. Отразить состояние в `refs/emrg/approved`, `refs/emrg/running`, `refs/emrg/previous` и после аварии восстановить указатели из журнала.
- [ ] При ошибке до выдачи вернуть совместимую версию и решение владельцу. Поздний откат проводить через ожидание и чтение копии свежих данных с проверенным преобразованием. Не терять новые записи, очередь и отключения модулей. Без совместимости оставить исправную текущую версию либо диагностику. Необратимое изменение требует отдельного решения и доказанного восстановления.
- [ ] После смены базы пересмотреть оставшиеся карточки. Проверить отключение модуля и отмену из второго окна одновременно с фиксацией. Если рабочая версия меняется после согласия, устаревшие решения не оживают.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_delivery.py tests/test_fork_rollback.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/delivery.py emrg/fork/snapshot.py emrg/fork/control.py emrg/fork/journal.py emrg/server/daemon.py emrg/server/__main__.py emrg/server/scheduler.py emrg/session.py docs/fork-architecture.md tests/test_fork_delivery.py tests/test_fork_rollback.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: activate a single generation and preserve late writes" -- $files
```

### Task 15: Независимый запуск и восстановление контроллера

**Files:**
- Create: `bootstrap/launch.py`, `emrg/fork/__main__.py`, `emrg/fork/instance.py`
- Modify: `emrg/__main__.py`, `emrg/client/daemon_manager.py`, `emrg/connect.py`, `emrg/gui/daemon_client.js`, `emrg/gui/main.js`, `emrg/gui/conn-manager.js`, `emrg/gui/source-upgrade.js`, `emrg/gui/package.json`
- Test: `tests/test_fork_launcher.py`, `tests/test_daemon_manager.py`, `tests/test_cli_daemon_start.py`

**Interfaces:**
- Consumes: Запись `Journal.recover() -> Record` и `check_snapshot(snapshot: Path, target: str) -> bool`. Вход — выбранная установка и подготовленный комплект.
- Produces: `launch(root: Path, client: str) -> int` в стартовой программе на стандартной библиотеке, `serve_controller(root: Path, generation: int) -> int` в `instance.py`. Значения клиента `gui`, `cli`.

- [ ] В `test_recover_one_controller` открыть два клиента одновременно, затем прервать контроллер между версиями. Для `test_unknown_format` задать неподдерживаемую версию записи и чужой процесс на том же порту.

```python
assert (controller_count, scheduler_count) == (1, 1)
assert recovered_jobs == ["r"]
assert foreign_signals == []
assert unknown_format == "diagnostic" and record_after == record_before
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_launcher.py tests/test_daemon_manager.py tests/test_cli_daemon_start.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] В стартовой программе вне сменяемых деревьев зафиксировать схему чтения активной версии v1. Проверять установку и поколение до подключения. При работающем экземпляре открыть его окно. При аварии восстановить контроллер и передать очередь ровно одному процессу. При неизвестном формате не перезаписывать запись и не выдавать задачи. Для запуска из исходников использовать подготовленную версию только из проверенной записи. Записи в рабочем каталоге Git не могут менять путь контроллера.
- [ ] Исключить автоматические перезапуски по времени файлов, массовый stop, установщик обновлений и прямое переключение версии клиентами. Вызывать контроллер через общий вход. Обновлять стартовую программу только по отдельному поручению с сохранением прежней копии. Проверить повторное подключение терминала при закрытом GUI.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_launcher.py tests/test_daemon_manager.py tests/test_cli_daemon_start.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "bootstrap/launch.py emrg/fork/__main__.py emrg/fork/instance.py emrg/__main__.py emrg/client/daemon_manager.py emrg/connect.py emrg/gui/daemon_client.js emrg/gui/main.js emrg/gui/conn-manager.js emrg/gui/source-upgrade.js emrg/gui/package.json tests/test_fork_launcher.py tests/test_daemon_manager.py tests/test_cli_daemon_start.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: recover the controller without touching other installations" -- $files
```

<a id="d"></a>

## Г. Клиенты и поставка

### Task 16: Общий интерфейс команд и терминал

**Files:**
- Create: `emrg/fork/client.py`, `emrg/gui/fork-client.js`, `emrg/gui/renderer/src/lib/forkProtocol.ts`
- Modify: `emrg/fork/control.py`, `emrg/client/app.py`, `emrg/__main__.py`, `emrg/gui/main.js`, `emrg/gui/preload.js`, `emrg/gui/package.json`, `emrg/gui/renderer/src/lib/daemonBridge.ts`, `emrg/gui/test/preload-api.test.js`
- Test: `tests/test_fork_client.py`, `tests/test_client_login_flow.py`, `emrg/gui/test/fork-client.test.js`

**Interfaces:**
- Consumes: `dispatch(peer: str, request: Record) -> Record` (06), команды 04–15. Существующий `window.emrg` из preload.
- Produces: Python `request(op: str, payload: Record, rid: str) -> Record`, JS `forkRequest(op: string, payload: Record<string, unknown>, rid: string): Promise<Reply>`. Протокол обоих клиентов совпадает. В `forkProtocol.ts` определить `Reply` и `Card` по полям 06, импортировать в мост.

- [ ] В `test_cli_without_gui` провести решение через терминал, наблюдать обновление в локальном имитаторе второго клиента. В node:test `fork client` проверить список доступных команд и ошибку старой редакции.

```python
assert cli_status == gui_status == "waiting"
assert repeated_decision == "stale"
assert model_scope == "chat/s"
assert secret not in argv_text + captured_log
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_client.py tests/test_client_login_flow.py && node --test emrg/gui/test/fork-client.test.js emrg/gui/test/preload-api.test.js`. Ожидается сбой нового теста по указанному поведению.
- [ ] Добавить операции `profiles, save_profile, select, modules, toggle, blockers, postpone, resume, order, sync, rollback, import, publish_preview, publish_confirm` и действия 06. Привязать локальное подключение к установке и роли. Проверить права до выполнения действия. Интерфейс для модели ограничить чтением по запросу и подготовкой, без вызова владельческих операций. Не передавать ключи в аргументах.
- [ ] В терминале добавить `/changes`, `/changes show ID REV`, `/changes decide ID REV ACTION`, `/changes comment ID REV`, `/changes history`, `/changes rollback`, `/profile`, `/model`. Комментарий, границы и решение собирать в явном диалоге. Показывать расхождение, проверки и причину ожидания, восстанавливать соединение без повторного решения.
- [ ] Добавить изолированный мост Electron, проверить отправителя, закрепить список методов в тесте preload. Убрать возможность старого входа, проверки обновлений и остановки чужого процесса из доступных команд. Не выдавать произвольный метод IPC подключаемой панели.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_client.py tests/test_client_login_flow.py && node --test emrg/gui/test/fork-client.test.js emrg/gui/test/preload-api.test.js`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/fork/client.py emrg/gui/fork-client.js emrg/gui/renderer/src/lib/forkProtocol.ts emrg/fork/control.py emrg/client/app.py emrg/__main__.py emrg/gui/main.js emrg/gui/preload.js emrg/gui/package.json emrg/gui/renderer/src/lib/daemonBridge.ts emrg/gui/test/preload-api.test.js tests/test_fork_client.py tests/test_client_login_flow.py emrg/gui/test/fork-client.test.js".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: share local commands between terminal and GUI" -- $files
```

### Task 17: Раздел «Изменения» и явное решение в чате

**Files:**
- Create: `emrg/gui/renderer/src/components/ChangesPanel.tsx`, `emrg/gui/renderer/src/lib/changes.ts`
- Modify: `emrg/gui/renderer/src/lib/cockpit.ts`, `emrg/gui/renderer/src/components/IconRail.tsx`, `emrg/gui/renderer/src/components/Shell.tsx`, `emrg/gui/renderer/src/components/WorkspaceView.tsx`, `emrg/gui/renderer/src/shell.css`
- Test: `emrg/gui/renderer/src/components/ChangesPanel.test.tsx`, `emrg/gui/renderer/src/components/Shell.test.tsx`, `emrg/gui/renderer/src/components/IconRail.test.tsx`, `emrg/gui/renderer/src/components/WorkspaceView.test.tsx`

**Interfaces:**
- Consumes: `forkRequest` (16), `SidebarViewId`, `WorkspaceViewId`. В `changes.ts` использовать `Reply` и `Card` из `forkProtocol.ts`.
- Produces: `ChangesPanel({cards, selected, decide}: ChangesProps): React.JSX.Element`. `ChangesProps` содержит `cards: Card[]`, `selected: string | null`, `decide: (id: string, rev: number, version: number, action: string, comment: string, scope?: Record<string, unknown>) => Promise<Reply>`. Версию состояния и область брать из формы при отправке запроса.

- [ ] В `it('keeps the active conversation')` показать новое предложение во время набора текста, затем вручную открыть карточку. В `it('does not approve quoted text')` передать текст кнопки через ответ модели.

```tsx
expect(document.activeElement).toBe(composer)
expect(composer.value).toBe("черновик")
expect(scroll.scrollTop).toBe(previousTop)
expect(decide).not.toHaveBeenCalled()
expect(screen.getByRole("button", {name: /Изменения/})).toBeVisible()
```

- [ ] Запустить `npm.cmd --prefix emrg/gui/renderer test -- ChangesPanel Shell IconRail WorkspaceView`. Ожидается сбой нового теста по указанному поведению.
- [ ] Добавить `changes` в оба типа представлений и левую панель. Считать только требующие решения карточки. Вывести вкладки текущих, ожидающих и истории, фильтр источника, сравнения с базой и прошлой редакцией, проверки и пропуски, права, конфликты, модули, обсуждение и переход к чату.
- [ ] Подключить отмену, отклонение, доработку с комментарием, принятие, условие с просмотром границ и отложенные карточки. Отдельно показывать принятую и работающую версии, ожидание, отсрочку, возобновление, откат, состав и разрешение публикации. При устаревшем номере обновлять карточку без повторной отправки. Дать действия «Проверить обновления», «Синхронизировать папку», «Поручить правку» и явный выбор расписания импорта, выключенного при первой установке.
- [ ] По запросу в чате показывать список и открывать ту же форму с номером редакции. Подписку на изменения не использовать для переключения чата. Пройти каждое действие, закрытие окна, восстановление и гонку с терминалом.
- [ ] Повторить `npm.cmd --prefix emrg/gui/renderer test -- ChangesPanel Shell IconRail WorkspaceView`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/gui/renderer/src/components/ChangesPanel.tsx emrg/gui/renderer/src/lib/changes.ts emrg/gui/renderer/src/lib/cockpit.ts emrg/gui/renderer/src/components/IconRail.tsx emrg/gui/renderer/src/components/Shell.tsx emrg/gui/renderer/src/components/WorkspaceView.tsx emrg/gui/renderer/src/shell.css emrg/gui/renderer/src/components/ChangesPanel.test.tsx emrg/gui/renderer/src/components/Shell.test.tsx emrg/gui/renderer/src/components/IconRail.test.tsx emrg/gui/renderer/src/components/WorkspaceView.test.tsx".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: review proposals without interrupting chat" -- $files
```

### Task 18: Настройки провайдеров, модулей и восстановление окон

**Files:**
- Create: `emrg/gui/renderer/src/components/ModulesPanel.tsx`, `emrg/gui/renderer/src/components/ProvidersPanel.tsx`
- Modify: `emrg/gui/renderer/src/components/SettingsPanel.tsx`, `emrg/gui/renderer/src/components/ModelChip.tsx`, `emrg/gui/renderer/src/components/Shell.tsx`, `emrg/gui/renderer/src/components/DaemonBridgeProvider.tsx`, `emrg/gui/gui-state.js`, `emrg/gui/main.js`, `emrg/gui/settings_store.js`
- Test: `emrg/gui/renderer/src/components/ModulesPanel.test.tsx`, `emrg/gui/renderer/src/components/ProvidersPanel.test.tsx`, `emrg/gui/renderer/src/components/ModelChip.test.tsx`, `emrg/gui/test/gui-state.test.js`, `emrg/gui/renderer/src/components/SettingsPanel.test.tsx`

**Interfaces:**
- Consumes: `forkRequest` (16), `catalog` и `set_enabled` (09), маршруты 05 и снимок 14. Секреты вводятся в отдельном доверенном поле, после сохранения только признак наличия.
- Produces: `ProvidersPanel(): React.JSX.Element`, `ModulesPanel(): React.JSX.Element` через существующий контекст клиента. `saveWorkspace(installation: string, snapshot: Record<string, unknown>): void` в `gui-state.js`.

- [ ] В `it('switches one provider')` сменить модель одного чата во время ответа. В `it('leaves modules disabled')` обновить каталог, в `node:test` сохранить и заново открыть рабочую область.

```tsx
expect(next.chat.s.provider).toBe("B")
expect(next.background.provider).toBe("C")
expect(next.chat.other).toEqual(previous.chat.other)
expect(screen.queryByText("TEST_ONLY")).toBeNull()
```

- [ ] Запустить `npm.cmd --prefix emrg/gui/renderer test -- ProvidersPanel ModulesPanel SettingsPanel ModelChip Shell && node --test emrg/gui/test/gui-state.test.js`. Ожидается сбой нового теста по указанному поведению.
- [ ] Показывать на первом запуске локальные настройки без входа. Добавить редактирование провайдеров, их моделей и возможностей, отдельный фоновый выбор, выбор нового чата и переключение текущего. При отсутствии модели оставить доступными настройки, историю и просмотр предложений.
- [ ] В каталоге вывести права, состояние, ошибку и совместимость. Запрашивать новые права отдельно, показывать последствия для ожидающего обновления. Отобразить панель локальной сводки только после включения. Не исполнять сторонний JavaScript в основном окне.
- [ ] Хранить порядок и выбор чатов, черновики, состояние прокрутки и привязки вне деревьев. При смене версии восстановить их по идентификаторам, исключить смешение установок. Проверить границу текущего ограничения на 20 вкладок и доступность истории остальных диалогов.
- [ ] Повторить `npm.cmd --prefix emrg/gui/renderer test -- ProvidersPanel ModulesPanel SettingsPanel ModelChip Shell && node --test emrg/gui/test/gui-state.test.js`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "emrg/gui/renderer/src/components/ModulesPanel.tsx emrg/gui/renderer/src/components/ProvidersPanel.tsx emrg/gui/renderer/src/components/SettingsPanel.tsx emrg/gui/renderer/src/components/ModelChip.tsx emrg/gui/renderer/src/components/Shell.tsx emrg/gui/renderer/src/components/DaemonBridgeProvider.tsx emrg/gui/gui-state.js emrg/gui/main.js emrg/gui/settings_store.js emrg/gui/renderer/src/components/ModulesPanel.test.tsx emrg/gui/renderer/src/components/ProvidersPanel.test.tsx emrg/gui/renderer/src/components/ModelChip.test.tsx emrg/gui/test/gui-state.test.js emrg/gui/renderer/src/components/SettingsPanel.test.tsx".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: configure local providers and optional panels" -- $files
```

### Task 19: Подготовка версии и ярлык Windows

**Files:**
- Create: `scripts/Prepare-Fork.ps1`, `scripts/New-ForkShortcut.ps1`, `docs/windows-fork.md`
- Modify: `bootstrap/launch.py`, `emrg/gui/package.json`, `emrg/gui/main.js`, `emrg/gui/remote-image.js`, `emrg/gui/nav-policy.js`, `emrg/gui/browser-policy.js`
- Test: `tests/test_fork_shortcut.py`, `emrg/gui/test/fork-start.test.js`

**Interfaces:**
- Consumes: `launch(root: Path, client: str) -> int` (15), проверка комплекта (08), рабочая область (18).
- Produces: `Prepare-Fork.ps1 -Repository <path> -Commit <sha> -Root <path>`, `New-ForkShortcut.ps1 -Root <path> -Desktop <path>`. Ярлык `EMRG Liflex.lnk`.

- [ ] В `test_shortcut_unicode` создать временный рабочий стол и установку внутри `Тест EMRG`. Прочитать ярлык и запустить дважды. В `node:test` проверить отсутствие сборки и внешних обращений.

```python
assert shortcut.TargetPath == str(pythonw)
assert "launch.py" in shortcut.Arguments
assert starts == {"window": 1, "scheduler": 1}
assert downloads == rebuilds == []
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_shortcut.py && node --test emrg/gui/test/fork-start.test.js`. Ожидается сбой нового теста по указанному поведению.
- [ ] Подготовить контроллером дерево указанного коммита, отдельное окружение с `uv sync --frozen`, оба `npm.cmd ci` и сборку renderer. Установить стартовый скрипт с отдельной проверенной средой Python вне дерева программы. Создать запись первой версии только после проверки. Не перезаписывать рабочую установку или чужой ярлык.
- [ ] Создать .lnk через WScript.Shell с абсолютными путями и корректными кавычками. Вызывать `pythonw.exe` и стартовый скрипт, затем подготовленный Electron из локального `node_modules`. Не применять `npm start` с prestart и не загружать установщик. Отделить Electron userData и блокировку окна от оригинала.
- [ ] Отключить старое скачивание релизов, произвольную загрузку внешних ресурсов и автоматические сетевые обращения интерфейса. Проверить ошибку подготовки, занятый порт и повторный запуск. На настоящий рабочий стол ставить ярлык только для принятой рабочей версии. Описать запуск и восстановление.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_shortcut.py && node --test emrg/gui/test/fork-start.test.js`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "scripts/Prepare-Fork.ps1 scripts/New-ForkShortcut.ps1 docs/windows-fork.md bootstrap/launch.py emrg/gui/package.json emrg/gui/main.js emrg/gui/remote-image.js emrg/gui/nav-policy.js emrg/gui/browser-policy.js tests/test_fork_shortcut.py emrg/gui/test/fork-start.test.js".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: prepare source releases and a Windows shortcut" -- $files
```

### Task 20: Правила форка, EN/RU и итоговая приёмка

**Files:**
- Create: `README.ru.md`, `docs/fork-reference.md`, `docs/fork-acceptance.md`
- Modify: `README.md`, `README.cn.md`, `Agent.md`, `AGENTS.md`, `DEVELOPMENT.md`, `docs/fork-architecture.md`, `docs/modules.md`, `docs/windows-fork.md`, `.github/workflows/test.yml`, `.github/workflows/build-release.yml`, `.github/workflows/README.md`, `scripts/check-node-test-count.py`, `pyproject.toml`
- Test: `tests/test_fork_docs.py`, `tests/test_readme_matches_code.py`, `tests/test_doc_counts.py`, `tests/test_appimage_naming.py`, `tests/test_installer_metadata.py`, `tests/test_installer_stop.py`, `tests/test_check_workflows.py`

**Interfaces:**
- Consumes: Запуск 19, действия 16–18, действующие шаблоны 10, сценарии §9 спецификации.
- Produces: `docs/fork-reference.md` — проверяемый список команд и возможностей. `docs/fork-acceptance.md` — инструкция воспроизведения без журналов владельца.

- [ ] В `test_languages_and_reference` проверить заголовок, ссылку на оригинал, совпадение возможностей EN/RU и явное расхождение в тестовой копии. В `test_release_is_not_implicit` проверить триггеры сборки.

```python
assert en.startswith("# EMRG") and ru.startswith("# EMRG")
assert all("https://github.com/argszero/emrg" in text for text in (en, ru))
assert commands(reference) == implemented_commands
assert missing_command in differences(broken_copy, reference)
assert "push" not in release_workflow["on"]
```

- [ ] Запустить `uv run --no-sync pytest -q tests/test_fork_docs.py tests/test_readme_matches_code.py tests/test_doc_counts.py tests/test_appimage_naming.py tests/test_installer_metadata.py tests/test_installer_stop.py tests/test_check_workflows.py`. Ожидается сбой нового теста по указанному поведению.
- [ ] Сделать корневой README английским со ссылкой «Русский», README.ru.md русским со ссылкой English. Оставить заголовок EMRG, ссылку, авторство и лицензию, заменить остальной основной текст. Описать философию, режим запуска, доступ моделей, модули, изменения, импорт и откат. README.cn.md направляет к закреплённому оригиналу и справке форка. Сверить включение справки и языковых файлов в списке документации pyproject.toml.
- [ ] Синхронизировать действующие инструкции и архитектуру. Проверки устаревших команд, установщиков и счётчиков перенести на соответствующую справку или исторические данные с отрицательным тестом. Убрать автоматический запуск сборки установщика при публикации тега форка. Не включать выпуск и отправку в тестовое задание.
- [ ] Пройти итоговую матрицу ниже. Записать воспроизводимые шаги в документацию. Фактические журналы, изображения и данные стенда хранить вне Git. Отдельно указать результаты реальных моделей, имитаторов и видимых действий в Windows.
- [ ] Повторить `uv run --no-sync pytest -q tests/test_fork_docs.py tests/test_readme_matches_code.py tests/test_doc_counts.py tests/test_appimage_naming.py tests/test_installer_metadata.py tests/test_installer_stop.py tests/test_check_workflows.py`. Ожидается PASS.
- [ ] Зафиксировать результат.

```powershell
$files = "README.ru.md docs/fork-reference.md docs/fork-acceptance.md README.md README.cn.md Agent.md AGENTS.md DEVELOPMENT.md docs/fork-architecture.md docs/modules.md docs/windows-fork.md .github/workflows/test.yml .github/workflows/build-release.yml .github/workflows/README.md scripts/check-node-test-count.py pyproject.toml tests/test_fork_docs.py tests/test_readme_matches_code.py tests/test_doc_counts.py tests/test_appimage_naming.py tests/test_installer_metadata.py tests/test_installer_stop.py tests/test_check_workflows.py".Split(" ")
git add -- $files && git diff --cached --check && git commit -m "fork: document the personal fork and verify both languages" -- $files
```

<a id="accept"></a>

## Итоговая проверка и границы поставки

Запускать в изолированном окружении реализации после соответствующих шагов. Для каждой команды нужен нулевой код. В pytest и Vitest не должно быть падений. Для обязательного сценария пропуск означает «не проверен».

```powershell
uv run --no-sync pytest tests/ -q
uv run --no-sync python scripts/check-doc-count.py
uv run --no-sync python scripts/check-node-test-count.py
npm.cmd --prefix emrg/gui test
npm.cmd --prefix emrg/gui/renderer run typecheck
npm.cmd --prefix emrg/gui/renderer test
npm.cmd --prefix emrg/gui/renderer run build
npm.cmd --prefix emrg/gui run test:integration
git diff --check
```

Проверять [§9 спецификации](../specs/2026-12-25-personal-fork-design.md#acceptance) целиком. В таблице — сценарии, которые должны быть видны при работающем сервере. Сначала использовать временные каталоги, локальные имитаторы и одноразовые данные. В интерфейсе проверить последствия, затем сопоставить их с журналом. Для проверок на машине владельца не останавливать посторонние процессы.

| № | Задачи | Что должно быть видно |
|---|---|---|
| 1 | 06, 10, 17 | За два цикла отказ не всплывает повторно. Новый запрос меняет только счётчик. Фокус, прокрутка и черновик остаются на месте |
| 2 | 06, 08, 16, 17 | Все действия из окна и терминала. Проверяемое условие требует одного согласия. После провала повторный успех сам ничего не запускает |
| 3 | 07, 11, 12 | Два импорта, конфликт с модулем, исключённый фрагмент и смена базы. Нет записи в чужую ветку и публикации. Прямое поручение сохраняет соседние правки |
| 4 | 02, 09, 18 | Подключить, обновить и отключить панель во время работы. Отказать в новых правах. Проверить смену состава до и после активации. Ядро работает без личного каталога |
| 5 | 02, 04, 05, 10, 19 | Нет облачного входа и самовольной передачи. У выбранной модели полный контекст. Отказ изоляции виден и не выдаёт право запуска |
| 6 | 04, 05, 16, 18 | Два чата и фоновый процесс на разных адресах. Заголовок, сжатие, оценка и потомок уходят правильному получателю. После перезапуска выбор сохранён |
| 7 | 01, 03, 13–15, 18 | Два чата, длинный ответ, инструмент с наблюдаемым эффектом, терминал, запрос разрешения и фоновая задача. Проверить отсрочку, отмену, потерю ответа, сбой контроллера и поздний откат. Новый результат виден ровно один раз |
| 8 | 01, 15–20 | На Windows 11 Home x64 проверить соседство с оригиналом, путь с пробелами и кириллицей, двойной запуск и работу терминала при закрытом GUI. Открыть обе версии документации |

На каждый сценарий указать точный коммит, среду, ожидаемое и наблюдаемое поведение, результат и ссылку на локальное доказательство. Отдельная проверка условий перед слиянием обязательна даже при успешной автоматике. Отправка в GitHub, импорт накопленных изменений оригинала и принятие выпуска остаются разными решениями владельца.
