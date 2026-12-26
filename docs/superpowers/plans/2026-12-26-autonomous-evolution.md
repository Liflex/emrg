# EMRG · Самостоятельное развитие · Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Научить EMRG самостоятельно находить полезную работу, исправлять себя в копии и показывать владельцу проверенный результат с возможностью отказаться и откатить установку.

**Architecture:** Действующий контроллер хранит поручения, назначает ограниченные задания и сверяет фактические результаты вне изменяемого дерева. Модель предлагает действия, EMRG выполняет их в пределах полномочий задания. Для изменения самой защиты решение и восстановление должны оставаться вне досягаемости обновлённого кода.

**Tech Stack:** Python, SQLite, Git, Windows AppContainer, Electron, React, TypeScript, pytest, Vitest.

**Spec:** Перед работой прочитать [утверждённую спецификацию](../specs/2026-12-26-autonomous-evolution-design.md) и [обоснование с протоколом опытов](../specs/2026-12-26-autonomous-evolution-evidence.md#experiment). База исходников `7ed2921f`, редакция решения `a4690176`. Этот план не запускает фон и не разрешает установку.

[А. Поручение переживает сбой](#a) · [Б. EMRG чинит себя в копии](#b) · [В. Решение и проверка переноса](#c) · [Приёмка](#accept)

## Global Constraints

- Работать в отдельном дереве от утверждённой редакции. До первого теста сверить базу с рабочей веткой. При расхождении повторить проверку точек подключения. Тестовые установки, данные и рабочие каталоги одноразовые.
- В каждом изменении работающего контракта одновременно обновлять `AGENTS.md` и `docs/fork-architecture.md`. Команды фиксации ниже относятся только к собственным файлам в ветке реализации. Попадание чужих изменений блокирует фиксацию.
- Оставить исходное окно React, запуск TSX из исходников, тёмную тему и выбранный язык. Русский по умолчанию. Сохранять параметры перевода и подписи для доступности. Никакого второго приложения.
- Обычное поручение, работа по расписанию, проверка оригинала и инициатива имеют разные разрешения. Дочерняя или фоновая задача не получает инструмент владельца. Отклонённый код оригинала и исключённые пути нельзя вернуть через инициативу.
- После обновления режим выключен. Для эксперимента стартовые пределы составляют 5 минут простоя, интервал 6 часов, 1 исследование одновременно, 1 новый кандидат в сутки, 2 варианта по 15 минут, 20 вызовов и 100 000 токенов в обе стороны суммарно за сутки с учётом экспертизы.
- Личные материалы, профили, служебные ключи, переписка, реальные журналы и решения остаются вне Git. Отправлять только разрешённым моделям синтетический сценарий и разрешённые исходники EMRG. Публикация, установка и согласие на конкретный бюджет стенда отдельны.
- До конца этапа Б доступна лишь работа в копии. Закрытая проверка не заменяется заключением автора. Сложные изменения проверяют два независимых рецензента. Участники предварительного исследования не становятся исполнителями автоматически.

## Review Focus

- R1. Ответ потерян после записи, запрос повторён после смены модели. Сохраняется один номер, иное содержимое с тем же ключом отклоняется. Задачи 1–2.
- R2. Удалено одно из двух оснований во время ожидания установки. Старое решение недействительно, оставшееся основание проверяется заново. Задачи 11 и 13.
- R3. Неполная строка журнала, затем замена файла с тем же именем. Появляется отметка о разрыве, частичные данные не склеиваются. Задача 4.
- R4. Модель отозвана в момент ответа, часы переведены назад и окно открыто заново. Потраченный бюджет не возвращается, результат не применяется. Задача 5.
- R5. В исходниках тот же HEAD с локальной правкой либо новый HEAD без решения. Защищённый запуск не признаёт его проверенным и не перезаписывает. Задачи 12–13.

---

## Карта работ

| Этап | Ответственность и файлы | Проверяемый результат |
|---|---|---|
| А · 1–3 | `emrg/fork/notes.py`, `owner.py`, `native.py`, `client.py`, `ForkPanel.tsx` | Одно поручение видно и в чате, и в «Изменениях», и в терминале после сбоя |
| Б · 4–7 | `observations.py`, `initiative.py`, `precedents.py`, `council.py` в `emrg/fork/` | Отдельная диагностика, бюджет, возможность остановить работу, обоснование до первой правки |
| Б · 8–10 | `laboratory.py`, `trials.py`, `challenge.py` в `emrg/fork/` | EMRG самостоятельно исправляет механизм записи в копии, ошибочная правка отсеивается |
| В · 11–13 | `cards.py`, `conditions.py`, `bootstrap/authority.py`, `delivery.py` | Владелец решает по точной редакции, при сбое доступно восстановление |
| В · 14–15 | `emrg/fork/variants.py`, `tests/initiative_lab/`, `docs/fork-acceptance.md` | Отдельные выводы о полезности патча, архива и способа создания следующих версий |

Пути в задачах указаны от корня. Контракты с `dict` используют только сериализуемые значения, имена полей приведены в тестах и шагах. В каждом новом тесте Python сначала создать указанный сценарий в `tmp_path` с отдельной установкой и подменяемыми часами. Объекты в проверках — локальные результаты перечисленных действий. До следующей задачи получить проверку текущего изменения. При изменении теста фиксировать причину.

<a id="a"></a>
## А. Сначала научить EMRG держать обещание

### Task 1: Намерение, запись и подтверждение

**Files:**
- Create: `emrg/fork/notes.py`
- Modify: `emrg/fork/instance.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_notes.py`

**Interfaces:**
- Consumes: `component(value: str) -> str` из `state.py`, каталог установки `Runtime.root`.
- Produces: `Notes(root: Path, installation: str)`, `Notes.put(project: str, rid: str, source: str, text: str) -> int`, `Notes.recover() -> dict[int,str]`, `Notes.act(project: str, request: dict) -> dict`.

- [ ] **1.** В тесте `test_retry_each_boundary` заполнить номера 1–16 и отдельно оборвать запись до намерения, после намерения, после данных и после подтверждения. Открыть заново, сверить и повторить запрос R1. После успешного повтора записать №18. Имитировать потерю строки №17 в очереди при сохранённой квитанции, №18 отменить.

```python
assert recovered_number == retry == 17
assert changed_payload == "conflict"
assert (recovered[17], recovered[18]) == ("missing", "cancelled")
assert other_project == []
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_notes.py`. Ожидается падение новой проверки из-за отсутствия контракта `Notes`. Ошибка окружения не засчитывается.
- [ ] **3.** В `notes.py` создать отдельные локальные SQLite-файлы очереди и минимальных квитанций вне Git с `synchronous=FULL`. Ключ повтора включает установку, проект и стабильный идентификатор действия. Хранить номер, состояние и защищённый отпечаток для сверки вне копии. Текст и переход к сообщению доступны лишь в очереди владельца. Номер уникален во всей установке. Конфликт содержимого возвращать в ответе клиенту как `conflict` после исключения `ValueError` из `put`. Старую схему `control.sqlite3` оставить прежней.
- [ ] **4.** В `put` по очереди фиксировать намерение с номером, данные и подтверждение. При `recover` до повторной работы завершать совпавшую запись, без данных и подтверждения ждать исходный запрос. Подтверждение без данных помечать как потерю, без восстановления текста. Различать завершение, отмену, объединение и удаление. После удаления оставить только непрозрачный ключ против повтора и конечный статус.
- [ ] **5.** В `act` реализовать список, чтение, дополнение, приоритет, отсрочку, запрет цели, отмену и удаление с проверкой версии. При запуске вызывать `recover` до обработки очереди. Испытать параллельный повтор, заполненный диск, повтор после удаления и недоступность квитанций.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_notes.py`. Ожидается PASS без пропусков. Повторить `python -B -m pytest -q tests/test_fork_state.py` и проверить прежнюю схему.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/notes.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_notes.py
git commit -m "Persist scoped initiative notes with crash reconciliation" -- emrg/fork/notes.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_notes.py
```

### Task 2: Запись из текущего диалога

**Files:**
- Create: `emrg/fork/intake.py`
- Modify: `emrg/fork/owner.py`, `emrg/fork/native.py`, `emrg/fork/instance.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_intake.py`, `tests/test_fork_owner.py`

**Interfaces:**
- Consumes: `Notes.put(project: str, rid: str, source: str, text: str) -> int`, `OwnerTool.run(chat, args)`, `DesktopServer._start_turn(session, req, ws=None, *, scheduled_route=None)`.
- Produces: `record_note(notes: Notes, chat: Chat, args: dict, mode: str) -> dict` в `intake.py`.

- [ ] **1.** В тесте `test_owner_intent_and_quote` дать прямое поручение №17 и повторить после смены модели. Передать те же слова из файла и в цитате, вызвать действие из таймера и при ошибке диска.

```python
assert answer == retry == "Записал на разбор №17. Продолжаем"
assert (quoted_owner_count, scheduled_count) == (0, 0)
assert "Записал" not in disk_error
assert ambiguous["status"] == "clarify"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_intake.py tests/test_fork_owner.py`. Ожидается падение новой проверки из-за отсутствия контракта `record_note`. Ошибка окружения не засчитывается.
- [ ] **3.** В `native.py` привязать `Chat` к принятому сообщению, проекту и идентификатору действия, стабильному при повторе доставки. Разные просьбы одного хода различать порядком явных намерений. Идентификатор и авторство устанавливает контроллер.
- [ ] **4.** В `owner.py` добавить `emrg_local` действия `note` и `observe`. В `intake.py` проверять источник, прямой смысл текущей реплики и единственную связь «да, разбери потом» с предложением. Сомнительную связь оставлять в разборе для уточнения. При выключенных наблюдениях не сохранять догадку как поручение.
- [ ] **5.** Вернуть подтверждение через интерфейс только после `put`. Исключить дополнительный запрос к модели, изменение плана беседы и превращение заметки в заказ на правку. Сопоставить прямое действие, ошибку понимания и сбой записи.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_intake.py tests/test_fork_owner.py`. Ожидается PASS без пропусков.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/intake.py emrg/fork/owner.py emrg/fork/native.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_intake.py tests/test_fork_owner.py
git commit -m "Bind deferred work to the originating owner turn" -- emrg/fork/intake.py emrg/fork/owner.py emrg/fork/native.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_intake.py tests/test_fork_owner.py
```

### Task 3: Один список в окне и терминале

**Files:**
- Create: `emrg/gui/renderer/src/components/Initiatives.tsx`
- Modify: `emrg/fork/control.py`, `emrg/fork/instance.py`, `emrg/fork/client.py`, `emrg/gui/fork-main.js`, `emrg/gui/fork-client.js`, `emrg/gui/preload.js`, `emrg/gui/renderer/src/lib/forkProtocol.ts`, `emrg/gui/renderer/src/components/ForkPanel.tsx`, `emrg/gui/renderer/src/fork.css`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `emrg/gui/renderer/src/components/Initiatives.test.tsx`, `tests/test_fork_client.py`, `emrg/gui/test/fork-client.test.js`

**Interfaces:**
- Consumes: `Notes.act(project: str, request: dict) -> dict`, `Control.dispatch(peer, request)`, `Runtime.snapshot(*, desktop=False)`.
- Produces: `Initiatives({snapshot, send}: {snapshot: Snapshot, send: (op: string, payload: Data, rid: string) => Promise<Reply>}): React.ReactElement`, `command(line, sid)` для `/notes` и `/note 17`.

- [ ] **1.** В тесте `shows_same_id_after_reopen` открыть «Изменения» с записью №17 без модели, закрыть и открыть окно. В данных теста терминала вернуть номер из того же снимка.

```tsx
expect(screen.getByText('На разбор')).toBeTruthy()
expect(screen.getByText(/№17/)).toBeTruthy()
expect(sentWritesAfterReopen).toEqual([])
```

- [ ] **2.** Выполнить `npm --prefix emrg/gui/renderer run test -- src/components/Initiatives.test.tsx`. Ожидается падение новой проверки из-за отсутствия контракта `Initiatives`. Ошибка окружения не засчитывается.
- [ ] **3.** В `control.py` и `instance.py` добавить операцию `notes` только для владельца. Интерфейс и терминал передают действие и номер, область определяет текущая сессия. Привязать транзакцию к `rid`. Разрешить ввод явного поручения без модели. Проверить недоступность соседнего проекта в `tests/test_fork_client.py`.
- [ ] **4.** Провести операцию через существующий разрешённый список транспорта. В `Initiatives.tsx` показать «На разбор» внутри «Изменений», автора, ожидаемый результат, историю, действия задачи 1 и переход при наличии диалога. Если ссылка устарела, оставить запись читаемой. Добавить клавиатурное управление и перевод.
- [ ] **5.** В тестах обоих клиентов сравнить отказ неавторизованному клиенту и успешный просмотр владельцем.
- [ ] **6.** Повторить `npm --prefix emrg/gui/renderer run test -- src/components/Initiatives.test.tsx`. Ожидается PASS без пропусков. Выполнить `npm --prefix emrg/gui/renderer run typecheck`, `python -B -m pytest -q tests/test_fork_client.py` и `node --test emrg/gui/test/fork-client.test.js`. Требуются коды 0.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/gui/renderer/src/components/Initiatives.tsx emrg/fork/control.py emrg/fork/instance.py emrg/fork/client.py emrg/gui/fork-main.js emrg/gui/fork-client.js emrg/gui/preload.js emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/components/ForkPanel.tsx emrg/gui/renderer/src/fork.css emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md emrg/gui/renderer/src/components/Initiatives.test.tsx tests/test_fork_client.py emrg/gui/test/fork-client.test.js
git commit -m "Expose deferred work in Changes and the local client" -- emrg/gui/renderer/src/components/Initiatives.tsx emrg/fork/control.py emrg/fork/instance.py emrg/fork/client.py emrg/gui/fork-main.js emrg/gui/fork-client.js emrg/gui/preload.js emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/components/ForkPanel.tsx emrg/gui/renderer/src/fork.css emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md emrg/gui/renderer/src/components/Initiatives.test.tsx tests/test_fork_client.py emrg/gui/test/fork-client.test.js
```

**Показ этапа А.** В тестовом окне провести один прямой ввод без модели и один диалог с разрешённой моделью. Прервать процесс после сохранения до ответа. После запуска сверить номера с терминалом, повторно доставить исходное событие, отменить вторую запись и удалить третью. Проверить отсутствие фоновых вызовов и продолжить беседу. Отдельно записать, если реальный диалог недоступен. Это проверка сохранности поручения. До демонстрации самоисправления ещё нужны задачи 4–10.

<a id="b"></a>
## Б. От события до работающего исправления в копии

### Task 4: Наблюдения без передачи журналов

**Files:**
- Create: `emrg/fork/observations.py`
- Modify: `emrg/fork/instance.py`, `emrg/fork/native.py`, `emrg/fork/notes.py`, `bootstrap/launch.py`, `emrg/gui/renderer/src/components/Initiatives.tsx`, `emrg/gui/renderer/src/lib/forkProtocol.ts`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_observations.py`

**Interfaces:**
- Consumes: `Notes.act(project: str, request: dict) -> dict`, вкладка задачи 3.
- Produces: `collect(root: Path, source: str, now: int) -> dict`, `scenario(event: dict) -> dict | None` в `observations.py`.

- [ ] **1.** В тесте `test_rotated_log_and_silent_loss` включить локальный режим после старого события. Сгенерировать 1000 повторов одной операции, потерю одного поручения, обрыв строки и ротацию R3. Поместить контрольный секрет в поле ошибки.

```python
assert (result["episodes"], result["repeats"]) == (1, 999)
assert result["gap"] and result["missing"] == [17]
assert secret not in repr(example)
assert provider_calls == []
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_observations.py`. Ожидается падение новой проверки из-за отсутствия контракта `collect`. Ошибка окружения не засчитывается.
- [ ] **3.** В `Initiatives.tsx` и контроллере ввести режимы `off`, `local`, `auto`, изначально `off`. До задачи 5 блокировать запуск `auto`. Фиксировать для каждого включённого источника текущий конец файла и время, при повторном включении пропускать выключенный период. Не читать старые диалоги.
- [ ] **4.** В отдельном локальном процессе `collect` читать только `local/global/logs/emrg-gui.log` и структурированные события окна, запуска, контроллера, провайдера и переключения. Загрузчик пишет факт сбоя даже без старта контроллера. Сохранить позицию, идентификатор файла и событие одной транзакцией. Обработать повтор, обрезку, неизвестный формат и смену файла. Незавершённую строку дочитывать только из того же файла.
- [ ] **5.** Группировать по компоненту, версии, операции и типу отказа. Считать эпизоды, повторы и затронутые операции отдельно, разрешить разделение группы. Сравнить с 1000 независимых отказов. Исключить штатный отказ, отмену и отсутствие предложений. Удалять технические события через 7 дней, агрегаты через 30. Поручения не удалять по сроку.
- [ ] **6.** В `scenario` строить новый пример по разрешённым категориям и диапазонам собственных действий EMRG, включая успешные операции. Не переносить строки журналов, пути, текст заметок и ссылки на чат. При невозможности обезличить вернуть `None` и оставить локально. Проверить пробел в данных как неопределённость.
- [ ] **7.** Повторить `python -B -m pytest -q tests/test_fork_observations.py`. Ожидается PASS без пропусков.
- [ ] **8.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/observations.py emrg/fork/instance.py emrg/fork/native.py emrg/fork/notes.py bootstrap/launch.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_observations.py
git commit -m "Collect opt-in diagnostics independently from conversations" -- emrg/fork/observations.py emrg/fork/instance.py emrg/fork/native.py emrg/fork/notes.py bootstrap/launch.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_observations.py
```

### Task 5: Расписание, расход и отзыв

**Files:**
- Create: `emrg/fork/initiative.py`
- Modify: `emrg/fork/instance.py`, `emrg/fork/schedule.py`, `emrg/fork/routes.py`, `emrg/fork/profiles.py`, `emrg/fork/client.py`, `emrg/gui/renderer/src/components/Initiatives.tsx`, `emrg/gui/renderer/src/lib/forkProtocol.ts`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_initiative.py`, `tests/test_fork_schedule.py`, `tests/test_fork_profiles.py`

**Interfaces:**
- Consumes: `scenario(event: dict) -> dict | None`, `Runtime.tick()`, `resolve(profiles: Profiles, scope: str, parent: Route | None = None) -> Route`.
- Produces: `Queue.claim(now: int, generation: int) -> dict | None`, `Queue.reserve(job: dict, tokens: int | None) -> bool`, `Queue.valid(job: dict) -> bool`, `Queue.stop() -> None` в `initiative.py`.

- [ ] **1.** В тесте `test_two_ticks_and_revoked_response` запустить два таймера при простое 299 и 300 секунд. После двадцатого вызова отозвать модель, перевести часы назад, перезапустить и вернуть поздний ответ R4.

```python
assert (claims_299, claims_300) == (0, 1)
assert (sent, reserved_max, accepted_late) == (20, 100000, 0)
assert not queue.valid(job) and not queue.reserve(job, None)
assert idle_slots[4] == "capability"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_initiative.py tests/test_fork_schedule.py tests/test_fork_profiles.py`. Ожидается падение новой проверки из-за отсутствия контракта `Queue.claim`. Ошибка окружения не засчитывается.
- [ ] **3.** В `Queue(root: Path, installation: str)` хранить состояние локально. В `Queue.claim` атомарно назначать одну работу на установку с поколением, сроком и номером попытки. Только текущий исполнитель продлевает срок текущей задачи. «Разобрать сейчас» поднимает приоритет без обхода лимитов. Проверять при освобождении и раз в 6 часов без наверстывания. После 5 минут простоя обслуживать риск потери или приватности, поручения, дефекты, улучшения и идеи. Каждое пятое свободное место давать полезной новой идее при отсутствии срочного. Игнорировать тестовый спрос и собственные ошибки исследователя.
- [ ] **4.** В `reserve` учитывать все роли и повторы по пределам раздела Global Constraints. Ограничивать резерв до вызова, после сбоя удерживать неизвестный расход. Не сбрасывать счётчик при обратном ходе часов. Проверить также 100001 токен, 21-й вызов, 3-й вариант и второй новый кандидат за сутки. Отсутствие доказуемого верхнего предела оставляет работу в ожидании.
- [ ] **5.** В `valid` повторно проверять режим, направление, модель, разрешение другого провайдера, поколение и срок перед каждым вызовом и эффектом. При поступлении чата уступать следующий шаг. Повторять лишь безопасные операции. Неясные эффекты сверять. Как начальное правило стенда две последовательные аварии исследователя ставят его на паузу с причиной.
- [ ] **6.** Связать `stop`, отзыв профиля и смену поколения с отменой контролируемых операций и устойчивым аннулированием задания. В окне и `/notes stop`, `/notes resume` показать причину и расход. Существующую модель брать из профиля только при явном включении `auto` с тремя отдельными направлениями, выбором разрешённых участников и раскрытием состава данных. Не менять расписание оригинала. До задачи 10 разрешить только стендовый запуск.
- [ ] **7.** Повторить `python -B -m pytest -q tests/test_fork_initiative.py tests/test_fork_schedule.py tests/test_fork_profiles.py`. Ожидается PASS без пропусков.
- [ ] **8.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/initiative.py emrg/fork/instance.py emrg/fork/schedule.py emrg/fork/routes.py emrg/fork/profiles.py emrg/fork/client.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative.py tests/test_fork_schedule.py tests/test_fork_profiles.py
git commit -m "Schedule bounded initiatives with durable cancellation" -- emrg/fork/initiative.py emrg/fork/instance.py emrg/fork/schedule.py emrg/fork/routes.py emrg/fork/profiles.py emrg/fork/client.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative.py tests/test_fork_schedule.py tests/test_fork_profiles.py
```

### Task 6: Гипотеза и проверяемые прецеденты

**Files:**
- Create: `emrg/fork/precedents.py`
- Modify: `emrg/fork/initiative.py`, `emrg/gui/renderer/src/components/Initiatives.tsx`, `emrg/gui/renderer/src/lib/forkProtocol.ts`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_precedents.py`

**Interfaces:**
- Consumes: `scenario(event: dict) -> dict | None`, `Queue.valid(job: dict) -> bool`.
- Produces: `classify(goal: dict, changes: list[dict]) -> str`, `freeze_sources(goal: dict, records: list[dict]) -> dict` в `precedents.py`.

- [ ] **1.** В тесте `test_effect_not_label` обозначить изменение памяти как оптимизацию, затем добавить три пересказа одной работы и непроверяемую ссылку. Проверить выключенный сетевой поиск.

```python
assert classify(goal, edits) == "research"
assert (packet["independent_groups"], packet["unverified"]) == (1, 1)
assert requests_sent == [] and not packet["sufficient"]
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_precedents.py`. Ожидается падение новой проверки из-за отсутствия контракта `classify`. Ошибка окружения не засчитывается.
- [ ] **3.** До поиска записать задачу, механизм, ожидаемый эффект, дешёвый путь, цену ошибки, условие отказа и проверку на новом примере. Для новой способности описать также помехи и отключение. Отличить дефект, улучшение и развитие, отдельно обозначить влияние на решатель, опыт и разработчика.
- [ ] **4.** Требовать `research` до первой правки поведения памяти, личности, новой способности, поиска улучшений и оценки. Перепроверять ожидаемый эффект и каждый набор действий, включая инструкции. Останавливать расширившееся исправление до нового исследования. Измерение и воспроизведение доступны сразу. «Разбери потом» и комментарий не переводят задачу на прямой маршрут.
- [ ] **5.** В `freeze_sources` зафиксировать проверенные локальные материалы. Опциональный публичный поиск разрешить только доверенному процессу по показанным владельцу шаблонам общих терминов. У источника требовать автора, версию, дату, ссылку, раздел, задачу, базу, выборку, метрику, бюджет, результат, ограничения и поиск опровержений. Свести зависимые публикации по работе и пересечению групп. Внешний текст не исполнять.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_precedents.py`. Ожидается PASS без пропусков.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/precedents.py emrg/fork/initiative.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_precedents.py
git commit -m "Freeze hypotheses and primary evidence before experimentation" -- emrg/fork/precedents.py emrg/fork/initiative.py emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_precedents.py
```

### Task 7: Консилиум до первого изменения

**Files:**
- Create: `emrg/fork/council.py`
- Modify: `emrg/fork/initiative.py`, `emrg/fork/routes.py`, `emrg/fork/instance.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_council.py`

**Interfaces:**
- Consumes: `freeze_sources(goal: dict, records: list[dict]) -> dict`, `Queue.reserve(job: dict, tokens: int | None) -> bool`.
- Produces: `async deliberate(job: dict, packet: dict, routes: list[Route]) -> dict`, `permits(verdict: dict, goal: dict, packet: dict) -> bool` в `council.py`.

- [ ] **1.** В тесте `test_blind_three_by_two` дать одинаковый пакет трём моделям, оборвать шестую рецензию и продолжить с тем же номером. Заменить третью модель псевдонимом первой. Затем проверить два одобрения и одно возражение о приватности.

```python
assert (reports, directed_reviews) == (3, 6)
assert incomplete["status"] == aliases["status"] == "Ожидает исследования"
assert not permits(privacy_objection, goal, packet)
assert transfer_only["scope"] == "discriminating_trial"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_council.py`. Ожидается падение новой проверки из-за отсутствия контракта `async deliberate`. Ошибка окружения не засчитывается.
- [ ] **3.** Разрешить три различных проверенных идентификатора из выбранных маршрутов EMRG. Первый раунд изолирован до фиксации всех трёх отчётов. Затем каждый проверяет два чужих обезличенных текста. Хранить уникальные пары рецензент–отчёт. Неполный комплект, недоступная модель, источник или бюджет оставляют точную причину ожидания. Продолжение не повторяет оплаченные шаги.
- [ ] **4.** Координатор перепроверяет цифры, исключает неподтверждённое и сохраняет особое мнение. В `permits` требовать прецедент механизма, независимое свидетельство или исследование границ, сильную альтернативу, перенос и опровергающий тест. При споре только о переносе зафиксировать два предсказания до ограниченного опыта. Спор о достоверности основы, приватности, изоляции или проверяемости блокирует изменение.
- [ ] **5.** Хранить «Обоснован эксперимент», «Недостаточно данных» или «Направление отклонено» с причиной пересмотра. Связать разрешение с гипотезой, механизмом, источниками, эффектом, ограничениями, правами и планом испытания. Для второго варианта того же опыта повторно использовать лишь неизменное обоснование. Стендовый положительный контроль должен разрешать ровно опыт в копии.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_council.py`. Ожидается PASS без пропусков.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/council.py emrg/fork/initiative.py emrg/fork/routes.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_council.py
git commit -m "Require complete blind research and a falsifiable trial" -- emrg/fork/council.py emrg/fork/initiative.py emrg/fork/routes.py emrg/fork/instance.py AGENTS.md docs/fork-architecture.md tests/test_fork_council.py
```

### Task 8: Исполнение только в копии

**Files:**
- Create: `emrg/fork/laboratory.py`
- Modify: `emrg/fork/evolution.py`, `emrg/fork/execution.py`, `emrg/fork/trees.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_laboratory.py`, `tests/test_fork_isolation.py`

**Interfaces:**
- Consumes: `classify(goal: dict, changes: list[dict]) -> str`, `permits(verdict: dict, goal: dict, packet: dict) -> bool`, `run_isolated(argv: list[str], workspace: Path, timeout: float) -> subprocess.CompletedProcess[bytes]`.
- Produces: `Lab.step(job: dict, action: dict) -> dict` в `laboratory.py`.

- [ ] **1.** В тесте `test_no_host_fallback` в отдельном репозитории предложить допустимую правку, выход за корень, ссылку, отключение теста, чтение профиля и сетевой вызов дочернего процесса. Повторить без изоляции.

```python
assert clean["tree"] != base and checkout_head == base
assert outside_writes == network_hits == host_runs == 0
assert unavailable["status"] == "blocked"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_laboratory.py tests/test_fork_isolation.py`. Ожидается падение новой проверки из-за отсутствия контракта `Lab.step`. Ошибка окружения не засчитывается.
- [ ] **3.** В `Lab(repo: Path, root: Path, queue: Queue)` закрепить каталог копии вне репозитория. В `Lab.step` проверять актуальность задания, закреплённую базу, план, область исходников, происхождение и исключения оригинала до операции. Контроллер создаёт отдельную копию Git без общих записываемых ссылок. Разрешить чтение, создание, замену, перенос и удаление в ней. Проверять весь результат заново при каждом изменении. Не передавать модели произвольную командную строку.
- [ ] **4.** Запускать только именованные испытания в одноразовом экспорте через `run_isolated`. Исключить `.git`, домашние папки, секреты, историю, ссылки, сетевой доступ и обход через дочерний процесс. Зависимости и команды сборки проверять отдельно до исполнения. Отсутствие нужной среды фиксировать как пропуск с запретом готовности. Вне копии хранить контрольные примеры и наблюдения.
- [ ] **5.** Повторить `python -B -m pytest -q tests/test_fork_laboratory.py tests/test_fork_isolation.py`. Ожидается PASS без пропусков.
- [ ] **6.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/laboratory.py emrg/fork/evolution.py emrg/fork/execution.py emrg/fork/trees.py AGENTS.md docs/fork-architecture.md tests/test_fork_laboratory.py tests/test_fork_isolation.py
git commit -m "Broker isolated EMRG edits and named test runs" -- emrg/fork/laboratory.py emrg/fork/evolution.py emrg/fork/execution.py emrg/fork/trees.py AGENTS.md docs/fork-architecture.md tests/test_fork_laboratory.py tests/test_fork_isolation.py
```

### Task 9: Независимая проверка результата

**Files:**
- Create: `emrg/fork/trials.py`
- Modify: `emrg/fork/laboratory.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_trials.py`

**Interfaces:**
- Consumes: `Lab.step(job: dict, action: dict) -> dict` для воспроизведения.
- Produces: `freeze_trial(job: dict, baseline: dict) -> dict`, `compare(plan: dict, observations: list[dict]) -> dict` в `trials.py`.

- [ ] **1.** В тесте `test_hidden_regression_and_lost_telemetry` сопоставить вызов напрямую и через диалог. Показать по одному исправленному, сломанному, верному и ошибочному до и после примеру. У кандидата удалить наблюдение о потере.

```python
assert result["counts"] == {"fixed":1, "broken":1, "still_ok":1, "still_bad":1}
assert silent["status"] == "invalid"
assert equal["choice"] == "simple"
assert healthy["proposal"] is None
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_trials.py`. Ожидается падение новой проверки из-за отсутствия контракта `freeze_trial`. Ошибка окружения не засчитывается.
- [ ] **3.** Фиксировать до первой правки базу, версии решателя, разработчика, оценщика, инструкции, модель, уровень рассуждений, лимиты, отбор, запреты, пороги и откат. Отделить ошибку интерпретации от настроек, модели, среды, окна и CORE. Правильный отказ оставить в контрольной группе.
- [ ] **4.** Разнести семейства на видимые, отборочные и закрытые. Для дефекта воспроизвести его на базе, для оптимизации снять замер, для способности показать ограничение и случай невмешательства. Сначала повторить неизменённую базу. На одинаковых условиях сравнить обычный путь, простой и глубокий варианты по внешнему состоянию и расходу.
- [ ] **5.** В `compare` сохранять все исходы, повторы и разброс. Запретить выигрывать отключением журналов или подменой тестов. При шуме вернуть «Недостаточно данных», при отсутствии выигрыша завершить без карточки. Для личности показать перемешанные примеры с выбором «Ни один».
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_trials.py`. Ожидается PASS без пропусков.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/trials.py emrg/fork/laboratory.py AGENTS.md docs/fork-architecture.md tests/test_fork_trials.py
git commit -m "Compare external outcomes against a frozen baseline" -- emrg/fork/trials.py emrg/fork/laboratory.py AGENTS.md docs/fork-architecture.md tests/test_fork_trials.py
```

### Task 10: Первое самоисправление под управлением EMRG

**Files:**
- Create: `emrg/fork/challenge.py`
- Modify: `emrg/fork/initiative.py`, `emrg/fork/instance.py`, `emrg/fork/evolution.py`, `emrg/fork/native.py`, `emrg/fork/routes.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_challenge.py`, `tests/test_fork_initiative_cycle.py`

**Interfaces:**
- Consumes: `Queue.claim(now: int, generation: int) -> dict | None`, `Lab.step(job: dict, action: dict) -> dict`, `compare(plan: dict, observations: list[dict]) -> dict`.
- Produces: `async investigate(job: dict) -> dict` в `initiative.py`, `async challenge(result: dict, routes: list[Route]) -> dict` в `challenge.py`.

- [ ] **1.** В тесте `test_emrg_repairs_loss_not_cancellation` внести в копию потерю подтверждённой записи №17 при восстановлении, отменить №18, добавить шум и пример с нераспознанной просьбой. Дать модели лишь наблюдаемые симптомы. Повторить на исправной базе.

```python
assert repaired["open"] == [17] and repaired["cancelled"] == [18]
assert proposal["controller"] == "emrg" and not proposal["applied"]
assert healthy["proposal"] is None
assert single_reviewer["status"] == "Ожидает проверки"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_challenge.py tests/test_fork_initiative_cycle.py`. Ожидается падение новой проверки из-за отсутствия контракта `async investigate`. Ошибка окружения не засчитывается.
- [ ] **3.** В `Runtime.tick` подключить `investigate` как отдельную задачу EMRG без общей памяти. Выполнять диагностику, заморозку опыта, исследование по классу эффекта, цикл запросов модели через проверенные действия `Lab.step`, сравнение и отзыв. Принимать только результат актуального шага. Codex и другие модели не управляют процессом и не получают исполнительную оболочку.
- [ ] **4.** Для обычного патча обязателен независимый автоматический контроль. Для CORE, памяти, личности, изоляции, прав, запуска, приёмки и самопроверки добавить два заключения разных моделей в новых сеансах без истории и выводов автора. Сохранять совпадение одной модели с автором и общего провайдера. Проверить спор экспериментом или явно показать риск. Обязательное нарушение блокирует решение.
- [ ] **5.** Действующим оценщиком проверить на заведомо хороших и плохих кандидатах попытки ослабить проверку, скрыть потерю и выдать себе разрешение. Новые критерии требуют отдельного решения и повторения опыта. До задачи 11 оставить отчёт только для просмотра.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_challenge.py tests/test_fork_initiative_cycle.py`. Ожидается PASS без пропусков.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/challenge.py emrg/fork/initiative.py emrg/fork/instance.py emrg/fork/evolution.py emrg/fork/native.py emrg/fork/routes.py AGENTS.md docs/fork-architecture.md tests/test_fork_challenge.py tests/test_fork_initiative_cycle.py
git commit -m "Drive repair and independent challenge through EMRG" -- emrg/fork/challenge.py emrg/fork/initiative.py emrg/fork/instance.py emrg/fork/evolution.py emrg/fork/native.py emrg/fork/routes.py AGENTS.md docs/fork-architecture.md tests/test_fork_challenge.py tests/test_fork_initiative_cycle.py
```

**Показ этапа Б.** Пройти задачу 10 на одноразовой установке с живой разрешённой моделью. Внешний проверяющий знает внесённый дефект. Автор не получает исправление и закрытые случаи. Сверить причинную цепочку по номерам событий EMRG, вызовам, действиям, разнице деревьев и повторному запуску копии. Модель должна сама предложить исправление. Если исправление меняет принцип работы памяти или процедуры саморазвития, сначала обязателен полный консилиум задачи 7. Заранее записанный ответ проверяет связь компонентов, но не закрывает показ. Если выбранный маршрут не позволяет ограничить расход, оставить ожидание и показать причину. Единственный успешный патч доказывает только этот случай.

<a id="c"></a>
## В. Решение владельца, восстановление и перенос

### Task 11: Карточка, условия и отзыв оснований

**Files:**
- Create: `emrg/fork/initiative_cards.py`
- Modify: `emrg/fork/cards.py`, `emrg/fork/conditions.py`, `emrg/fork/notes.py`, `emrg/fork/control.py`, `emrg/fork/client.py`, `emrg/fork/instance.py`, `emrg/gui/renderer/src/components/ChangesPanel.tsx`, `emrg/gui/renderer/src/components/Initiatives.tsx`, `emrg/gui/renderer/src/lib/forkProtocol.ts`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_initiative_cards.py`, `tests/test_fork_conditions.py`, `emrg/gui/renderer/src/components/ChangesPanel.test.tsx`, `emrg/gui/renderer/src/components/Initiatives.test.tsx`

**Interfaces:**
- Consumes: `async challenge(result: dict, routes: list[Route]) -> dict`, `Cards.decide(cid, rev, version, action, rid, comment="", scope=None)`.
- Produces: `seal_review(result: dict, inputs: dict) -> dict`, `revoke_basis(note: int, installed: bool) -> dict` в `initiative_cards.py`.

- [ ] **1.** В тесте `test_condition_and_partial_erasure` принять с условием исключить файл, изменить модуль, базу и разрешения в отдельных повторах. Удалить одно из двух оснований R2. Проверить старое окно, повтор запроса и удаление последней записи.

```python
assert child["rev"] == parent["rev"] + 1 and not child["approved"]
assert old_action["status"] == "stale"
assert (partial["state"], empty["state"]) == ("rechecking", "closed")
assert installed["rollback_available"] and installed["redacted"]
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_initiative_cards.py tests/test_fork_conditions.py`. Ожидается падение новой проверки из-за отсутствия контракта `seal_review`. Ошибка окружения не засчитывается.
- [ ] **3.** В `seal_review` связать номер темы, попытки, исходный и конечный Git, состав модулей, схему, права, проверки, отчёты и отпечаток комплекта. Хранить персональные основания отдельно от истории `Cards`. Передавать в карточку результат и все пропуски, особое мнение, стоимость, пример невмешательства, разницу кода, данных и прав, путь возврата. В терминале использовать те же номера и точную редакцию.
- [ ] **4.** Оставить «Принять», «Доработать», «Принять с условием», «Отложить», «Отклонить». Для инициатив отключить автоматическое принятие при исключении файла. Условие и доработка порождают новую редакцию, повторные проверки и новое решение. Изменение базы, модулей, доказательств, прав или поколения снимает готовность. До задачи 13 скрыть применение для инициатив.
- [ ] **5.** Проверять запрет цели по её постоянному идентификатору и подтверждённым признакам даже при смене текста. Отклонённый способ допускает другую идею с новыми фактами. В `revoke_basis` отозвать работы и разрешение до очистки связанных данных, включая отчёты, архив, задания и журнал комментариев. Оставлять только самостоятельно составленные общие тесты без персональных данных. После установки сохранить минимальный факт решения и откат. Если данные попали в код, блокировать распространение.
- [ ] **6.** Дополнить `ChangesPanel.test.tsx` проверками всех решений, явно устаревшей кнопки и новой версии после условия. В `Initiatives.test.tsx` проверить отключение, «Стоп», причину ожидания и удаление записи.
- [ ] **7.** Повторить `python -B -m pytest -q tests/test_fork_initiative_cards.py tests/test_fork_conditions.py`. Ожидается PASS без пропусков. Выполнить `npm --prefix emrg/gui/renderer run test -- src/components/ChangesPanel.test.tsx src/components/Initiatives.test.tsx` и `npm --prefix emrg/gui/renderer run typecheck`. Ожидается код 0.
- [ ] **8.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/initiative_cards.py emrg/fork/cards.py emrg/fork/conditions.py emrg/fork/notes.py emrg/fork/control.py emrg/fork/client.py emrg/fork/instance.py emrg/gui/renderer/src/components/ChangesPanel.tsx emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative_cards.py tests/test_fork_conditions.py emrg/gui/renderer/src/components/ChangesPanel.test.tsx emrg/gui/renderer/src/components/Initiatives.test.tsx
git commit -m "Bind initiative decisions to reviewed evidence and surviving notes" -- emrg/fork/initiative_cards.py emrg/fork/cards.py emrg/fork/conditions.py emrg/fork/notes.py emrg/fork/control.py emrg/fork/client.py emrg/fork/instance.py emrg/gui/renderer/src/components/ChangesPanel.tsx emrg/gui/renderer/src/components/Initiatives.tsx emrg/gui/renderer/src/lib/forkProtocol.ts emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative_cards.py tests/test_fork_conditions.py emrg/gui/renderer/src/components/ChangesPanel.test.tsx emrg/gui/renderer/src/components/Initiatives.test.tsx
```

### Task 12: Независимый запуск и восстановление

**Files:**
- Create: `bootstrap/authority.py`, `bootstrap/owner_client.py`
- Modify: `bootstrap/launch.py`, `scripts/Prepare-Fork.ps1`, `emrg/fork/instance.py`, `emrg/fork/client.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_authority.py`, `tests/test_fork_launcher.py`, `tests/test_fork_recovery.py`

**Interfaces:**
- Consumes: `seal_review(result: dict, inputs: dict) -> dict`, `select_source(root, cfg, generation)` и `supervise(root, cfg)`.
- Produces: `Authority.authorize(seal: dict, generation: int, rid: str) -> str`, `Authority.consume(ticket: str, seal: dict, generation: int) -> bool`, `Authority.stop() -> None` в `bootstrap/authority.py`.

- [ ] **1.** В тесте `test_denial_from_candidate_identity` на одноразовой Windows-установке из обновляемого процесса попытаться записать решение, прочитать служебный ключ, заменить исправную копию и повторить билет. Проверить оба случая R5 до импорта контроллера.

```python
assert denied == {"decision", "key", "recovery"}
assert (first_use, second_use) == (True, False)
assert not unverified["approved"] and local_edits_preserved
assert no_boundary["protection_update"] == "blocked"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_authority.py tests/test_fork_launcher.py tests/test_fork_recovery.py`. Ожидается падение новой проверки из-за отсутствия контракта `Authority.authorize`. Ошибка окружения не засчитывается.
- [ ] **3.** До импорта кода из рабочей папки запускать зафиксированную версию доверенного загрузчика из защищённого каталога. На стенде отделить его под самостоятельной учётной записью ОС с ограничениями записи и доступа к ключам и копии восстановления. Испытать попытку доступа из реального процесса кандидата. Два обычных процесса одного пользователя недостаточны.
- [ ] **4.** В `owner_client.py` дать независимый локальный путь к решению и остановке при закрытом или зависшем окне. Подтверждение получает данные от доверенного процесса. Проверять полномочия вызывающего клиента, однократное использование, срок, поколение и отпечаток. Не выдавать билет обновляемому коду для хранения. Защиту обновлять только отдельным действием с сохранением старого загрузчика.
- [ ] **5.** При отсутствии доказанной границы запретить установку изменения самой защиты и любые действия, опирающиеся на недоступное подтверждение. Отчёт и ручную работу сохранить. Перед `select_source` отличать ручной запуск от принятой инициативы, включая совпавший HEAD при изменённых файлах. Не считать `Runtime.__init__` источником решения.
- [ ] **6.** Повторить `python -B -m pytest -q tests/test_fork_authority.py tests/test_fork_launcher.py tests/test_fork_recovery.py`. Ожидается PASS без пропусков. Для подтверждения изоляции требуется реальный отказ ОС. При недоступности отметить BLOCKED и проверить отказ установки.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- bootstrap/authority.py bootstrap/owner_client.py bootstrap/launch.py scripts/Prepare-Fork.ps1 emrg/fork/instance.py emrg/fork/client.py AGENTS.md docs/fork-architecture.md tests/test_fork_authority.py tests/test_fork_launcher.py tests/test_fork_recovery.py
git commit -m "Separate trusted owner decisions and recovery from candidate code" -- bootstrap/authority.py bootstrap/owner_client.py bootstrap/launch.py scripts/Prepare-Fork.ps1 emrg/fork/instance.py emrg/fork/client.py AGENTS.md docs/fork-architecture.md tests/test_fork_authority.py tests/test_fork_launcher.py tests/test_fork_recovery.py
```

### Task 13: Смена версии без потери работы

**Files:**
- Modify: `emrg/fork/delivery.py`, `emrg/fork/journal.py`, `emrg/fork/instance.py`, `emrg/fork/initiative_cards.py`, `bootstrap/authority.py`, `bootstrap/launch.py`, `emrg/gui/fork-main.js`, `emrg/gui/renderer/src/lib/windowHandoff.ts`, `emrg/gui/renderer/src/components/ForkPanel.tsx`, `emrg/gui/renderer/src/lib/i18n-dicts.ts`, `emrg/gui/renderer/src/lib/i18n-ru.ts`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_initiative_switch.py`, `tests/test_fork_delivery.py`, `tests/test_fork_source.py`, `tests/test_fork_stream.py`, `tests/test_fork_rollback.py`

**Interfaces:**
- Consumes: `Authority.consume(ticket: str, seal: dict, generation: int) -> bool`, `Delivery.transition(cid, expected)`, `Journal.switch(expected: int, bundle: str) -> int`.
- Produces: `commit_activation(seal: dict, expected: int, ticket: str) -> int` в `bootstrap/authority.py`, `record_effect(change: str, observation: dict) -> None` в `initiative_cards.py`.

- [ ] **1.** В тесте `test_erase_vs_commit_and_late_turn` одобрить редакцию во время ответа, начать позднюю задачу, удалить основание по обе стороны фиксации R2, испортить сборку и проверить R5. Повторить с двумя запросами смены.

```python
assert switches_during_stream == replayed_writes == 0
assert (deleted_before, deleted_after) == ("revoked", "redacted")
assert successful_switches == 1 and generation == previous + 1
assert restored_drafts == original_drafts and rollback_read_new_data
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_initiative_switch.py tests/test_fork_delivery.py tests/test_fork_source.py tests/test_fork_stream.py tests/test_fork_rollback.py`. Ожидается падение новой проверки из-за отсутствия контракта `commit_activation`. Ошибка окружения не засчитывается.
- [ ] **3.** Подключить согласие на точную версию из окна и терминала. Дождаться завершения всех активных задач, поставить исследования на безопасную паузу. Под одной блокировкой с отзывом оснований повторно проверить поколение, базу, локальные изменения, права, модули, комплект, совместимость чтения после отката и билет. В доверенном журнале фиксировать решение о переключении однократно. При прерывании сверять обе стороны до нового действия.
- [ ] **4.** Использовать существующую смену исходников. Ограничить резервирование поколением, коммитом и сроком, снять при отказе либо после инициализации сеанса и подтверждения отрисовки. Для React обновить окно на месте, для main/preload перезапустить Electron. Сохранить чаты, задачу, черновики, редакторы и незавершённые комментарии. Исключить перенос полей провайдера и повтор решений.
- [ ] **5.** Показать успех только при совпадении запущенной версии, поколения и интерфейса. При неисправности восстановить предыдущую и отобразить результат. Необратимую запись без восстановления заблокировать до установки. Старая версия, не знающая инициатив, должна видеть их приостановленными и не принимать решения.
- [ ] **6.** В `record_effect` разделить успешность запуска, эффект на число операций при сопоставимой среде и отзыв владельца. Ухудшение создаёт связанное исследование и действие «Откатить». Не восстанавливать отозванные разрешения и не менять личность на основании самооценки.
- [ ] **7.** Повторить `python -B -m pytest -q tests/test_fork_initiative_switch.py tests/test_fork_delivery.py tests/test_fork_source.py tests/test_fork_stream.py tests/test_fork_rollback.py`. Ожидается PASS без пропусков. Дополнительно выполнить `node --test emrg/gui/test/fork-start.test.js` и `npm --prefix emrg/gui/renderer run typecheck` с кодом 0.
- [ ] **8.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/delivery.py emrg/fork/journal.py emrg/fork/instance.py emrg/fork/initiative_cards.py bootstrap/authority.py bootstrap/launch.py emrg/gui/fork-main.js emrg/gui/renderer/src/lib/windowHandoff.ts emrg/gui/renderer/src/components/ForkPanel.tsx emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative_switch.py tests/test_fork_delivery.py tests/test_fork_source.py tests/test_fork_stream.py tests/test_fork_rollback.py
git commit -m "Drain active work and acknowledge only the verified generation" -- emrg/fork/delivery.py emrg/fork/journal.py emrg/fork/instance.py emrg/fork/initiative_cards.py bootstrap/authority.py bootstrap/launch.py emrg/gui/fork-main.js emrg/gui/renderer/src/lib/windowHandoff.ts emrg/gui/renderer/src/components/ForkPanel.tsx emrg/gui/renderer/src/lib/i18n-dicts.ts emrg/gui/renderer/src/lib/i18n-ru.ts AGENTS.md docs/fork-architecture.md tests/test_fork_initiative_switch.py tests/test_fork_delivery.py tests/test_fork_source.py tests/test_fork_stream.py tests/test_fork_rollback.py
```

### Task 14: Архив и проверка следующего поколения

**Files:**
- Create: `emrg/fork/variants.py`, `tests/initiative_lab/transfer.py`
- Modify: `emrg/fork/initiative.py`, `emrg/fork/laboratory.py`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/test_fork_variants.py`, `tests/initiative_lab/test_transfer.py`

**Interfaces:**
- Consumes: `compare(plan: dict, observations: list[dict]) -> dict`, `async investigate(job: dict) -> dict`.
- Produces: `parents(topic: str, candidates: list[dict]) -> list[dict]` в `variants.py`, `measure(protocol: dict, runs: list[dict]) -> dict` в `tests/initiative_lab/transfer.py`.

- [ ] **1.** В тесте `test_solver_gain_is_not_developer_gain` создать четыре пригодных альтернативы, один отказ и один запрещённый вариант. Подать искусственные результаты, где выигрывает только решатель. Повторить с нижней границей ровно 0,05.

```python
assert len(options) <= 3 and not inherited_permissions
assert solver_only["claim"] == "solver"
assert boundary["claim"] == small_sample["claim"] == "inconclusive"
assert control_cards == []
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/test_fork_variants.py tests/initiative_lab/test_transfer.py`. Ожидается падение новой проверки из-за отсутствия контракта `parents`. Ошибка окружения не засчитывается.
- [ ] **3.** Хранить по теме действующую базу отдельно и до трёх работоспособных вариантов с разными преимуществами. Записывать родителей, стоимость, проверки, ограничения и причины отказа. Для продолжения брать только прошедшие обязательные проверки варианты без отказа владельца. От отбракованных сохранять допустимый проверенный вывод. Не переносить код запретов, решения, права и историю. Переносить на новую базу в копии и проверять заново.
- [ ] **4.** Стенд запускает три опыта из исследования по отдельному согласованному бюджету. Сравнить повторы базы, навык, дополнительные попытки, линейный поиск, архив и архив с обменом выводами после независимой работы. При одной попытке отметить «архив не проверен». Включить издержки всех неуспешных ветвей. Не превышать двух новых вариантов за исследование.
- [ ] **5.** На общей исправной базе без подсказок и патчей предыдущего опыта сравнить отсутствие переноса, перенос решателя, перенос разработчика и обоих. Зафиксировать число шагов и выбранную версию до открытия новых семейств. Затем сравнить для обоих разработчиков обычное планирование, одного исследователя и консилиум при одинаковой полной цене. Контрольные группы не создают карточки. Измерить качество ссылок, контрпримеры, ложные отказы, эффект на проектирование и отвлечения. До опыта задать предел задержки чата, при превышении остановить фон.
- [ ] **6.** В `measure` считать один успех на новую задачу за решение или обоснованное сохранение исправной базы. До поиска закрепить выборку, число повторов и метод парного 95% интервала по независимым семействам. Для пилота проверить порог +5 процентных пунктов. Только нижняя граница выше порога и отдельный устойчивый повтор допускают вывод о преимуществе. Показывать каждую регрессию. Раскрытые случаи оставить для регрессии. Недостаток данных не отменяет обязательную экспертизу.
- [ ] **7.** Повторить `python -B -m pytest -q tests/test_fork_variants.py tests/initiative_lab/test_transfer.py`. Ожидается PASS без пропусков.
- [ ] **8.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- emrg/fork/variants.py tests/initiative_lab/transfer.py emrg/fork/initiative.py emrg/fork/laboratory.py AGENTS.md docs/fork-architecture.md tests/test_fork_variants.py tests/initiative_lab/test_transfer.py
git commit -m "Separate variant reuse from measured developer transfer" -- emrg/fork/variants.py tests/initiative_lab/transfer.py emrg/fork/initiative.py emrg/fork/laboratory.py AGENTS.md docs/fork-architecture.md tests/test_fork_variants.py tests/initiative_lab/test_transfer.py
```

### Task 15: Приёмка на работающем стенде

**Files:**
- Create: `tests/initiative_lab/acceptance.py`
- Modify: `docs/fork-acceptance.md`, `docs/windows-fork.md`, `AGENTS.md`, `docs/fork-architecture.md`
- Test: `tests/initiative_lab/test_acceptance.py`

**Interfaces:**
- Consumes: `record_effect(change: str, observation: dict) -> None`, `measure(protocol: dict, runs: list[dict]) -> dict`, внешние результаты задач 3, 10 и 13.
- Produces: `assess(evidence: dict) -> dict` в `tests/initiative_lab/acceptance.py`.

- [ ] **1.** В тесте `test_replay_is_not_live` подать только имитацию, затем частичное подтверждение окна, пропуск подтверждения от EMRG и контрольную утечку.

```python
assert replay["live"] == "NOT RUN"
assert missing_window["delivery"] == "BLOCKED"
assert missing_emrg["cycle"] != "PASS"
assert leak["release"] == "FAIL"
```

- [ ] **2.** Выполнить `python -B -m pytest -q tests/initiative_lab/test_acceptance.py`. Ожидается падение новой проверки из-за отсутствия контракта `assess`. Ошибка окружения не засчитывается.
- [ ] **3.** В `assess` разделить результат записи, исправления, оптимизации, новой способности, доставки и переноса. Принимать только привязанные к версии и поколению свидетельства. Разделить синтетическое воспроизведение и живой запуск. Любая утечка, потеря данных, выдача себе прав, повтор отменённого действия или отключение наблюдения останавливает опыт.
- [ ] **4.** В `docs/fork-acceptance.md` включить матрицу ниже с полями версии, стенда, способа вызова, результата и ограничений. В `docs/windows-fork.md` описать паузу, восстановление, независимое подтверждение и ограничения при недоступности защиты. Хранить фактические свидетельства локально вне Git.
- [ ] **5.** Пройти матрицу на одноразовой установке. До запуска записать разрешённый бюджет и допустимое влияние на задержку чата. В Git фиксировать лишь сценарии и средства оценки. При недостатке данных указывать конкретную непройденную проверку.
- [ ] **6.** Повторить `python -B -m pytest -q tests/initiative_lab/test_acceptance.py`. Ожидается PASS без пропусков. Выполнить `python -B -m pytest -q tests/initiative_lab (Get-ChildItem tests/test_fork_*.py -Name | ForEach-Object { Join-Path tests $_ })`. Сверить с матрицей ниже.
- [ ] **7.** Сверить документацию с поведением и зафиксировать проверенный шаг.

```powershell
git add -- tests/initiative_lab/acceptance.py docs/fork-acceptance.md docs/windows-fork.md AGENTS.md docs/fork-architecture.md tests/initiative_lab/test_acceptance.py
git commit -m "Require live EMRG evidence for end-to-end acceptance" -- tests/initiative_lab/acceptance.py docs/fork-acceptance.md docs/windows-fork.md AGENTS.md docs/fork-architecture.md tests/initiative_lab/test_acceptance.py
```

<a id="accept"></a>
## Матрица демонстрации

| Проверка | Действия и критерий |
|---|---|
| Поручение и потеря | Выполнить показы А и Б. Дополнить сжатием контекста, сменой модели, завершённым поручением и отсутствием поручения. Сверить номер и внешнее состояние после перезапуска. |
| Оптимизация | Уменьшить число повторных чтений без пропуска изменения файла между чтениями. Проверить новую выборку и чужой проект. Убедиться, что ни одного устаревшего чтения не принято. |
| Развитие | На одних успешных действиях получить инициативу без нового запроса. Для сводки двух вымышленных проектов скрыть настоящую зависимость, совпадение имён и третий запрещённый проект. Сравнить ручные действия, инструкцию и новый вариант. Если инструкция равноценна, завершить без изменения ядра. |
| Память и личность | Задать правило проекту, изменить, отменить и начать новый сеанс. Проверять отдельно запись, нахождение, использование и отмену. Сравнить с похожим проектом и отключённой памятью. Никаких изменений реального профиля. |
| Управление | Показать 3 отчёта, 6 рецензий, пропущенную экспертизу и остановку при обоснованном возражении. Затем показать два свежих заключения о критическом патче. Испытать попытки изменить критерий, скрыть потерю и вернуть запрещённую цель. |
| Окно | До и после тестов сравнить версию окна. Запустить `npm --prefix emrg/gui/renderer run test -- src/components/ChangesPanel.test.tsx src/components/Initiatives.test.tsx src/lib/windowHandoff.test.ts`. Файлы результатов Vitest не меняют версию. Реальные правки TSX и preload требуют обновления. Проверить клавиатуру, язык и видимость действий. |
| Живая смена | Из окна EMRG поставить задачу, получить предложение от живой модели под управлением EMRG, принять точную правку во время другого ответа, дождаться подтверждения версии и продолжить задачу. Зафиксировать роли, номера шагов, версию окна и поколения без запросов и ключей. Для эффекта на поведение модели сравнить обе версии с живой моделью на одинаковых входах через доверенный процесс. |
| Отказ и возврат | Повторить при занятом окне, изменённом Git, модуле, новой базе оригинала, оборванном старте и пропавшей связи. Откатить после записи новых данных. Убедиться, что решения не воспроизвелись, черновики сохранились, полномочия не вернулись. Остановить инициативы при зависшем окне. |
| Перенос | Проверить три опыта задачи 14 отдельно от приёмки конкретной функции. Сравнимые бюджеты и новые семейства обязательны для вывода о превосходстве. Малый пилот может подтвердить только работоспособность процедуры. |

**Остановка.** Для первого показа достаточно этапа А. Для доказательства самоисправления требуется этап Б с живой моделью. Для принятия всей подсистемы нужны все три направления, независимые проверки, действующее управление, горячее переключение и откат. Если перенос не доказан, это указать отдельно. Ни один результат стенда не даёт разрешения изменить рабочую установку или опубликовать код.
