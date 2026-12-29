# Local fork runtime

[Инициативы и доставка](#initiative-runtime) · [Личность и знания](#persona-architecture) · [Матрица приёмки](fork-acceptance.md#initiative-acceptance)

The launcher selects one installation under LocalAppData. Its control database, profiles and projects live outside source trees. The controller alone changes bindings, decisions and active generation. Clients reference installation, project and session IDs. Worktree paths are replaceable bindings. A missing tree does not delete history or authorize another working folder.

The upstream layout is retained for compatibility tests. Fork processes explicitly select EMRG_FORK_HOME before importing the application. No migration from another installation is permitted.
Windows 11 Home x64: the native probe ran in a disposable AppContainer with an empty capability set. It could write its disposable copy, could not read four sibling test files and neither its process nor its child connected to the loopback observer. These checks cover only their tested resources. The default fork registry stays closed. Only DesktopServer opts into scoped project tools. Isolated commands never fall back to the host shell. No workspace containing Git metadata is a job export.
Journal.receive atomically records acceptance and a unique job. Unknown outcomes become inspect. A new generation starts in restoring, with dispatch disabled.

## Runtime

Both Windows launch modes use Shell.Application to save Unicode paths. The installer
checks the target, working directory and arguments before moving the temporary link
into place. An existing desktop shortcut is never overwritten.

The default shortcut uses the live source checkout. A separate prepared mode uses a pinned detached tree. The bootstrap launches one
controller under a Windows file lock. The Electron fork entry and CLI use authenticated
local named pipes. SQLite owns profiles, choices, cards, decisions and generations.
Each installation updates one fork and can open multiple project directories. The model receives chat context or
the requested file list. Its only proposal output is JSON. The host checks paths and
builds a separate commit. Executable imports are tested in a disposable AppContainer.

A waiting decision closes admission to new roots. Desktop turns use the native session inbox. The separate CLI uses the controller journal. During handover a new desktop send may need to be retried. When work ends the controller verifies the bundle, commits the next
generation and exits. The supervisor starts it. Readiness follows the private WebSocket listener and control pipe.
Rollback changes the code pointer and retains current data. Unknown schema versions
are rejected. See [current limits](fork-reference.md) before trusting a revision.

The owner can opt into a daily repeat for one feedback scope. Its deadline and file
selection survive restart. The controller advances the deadline before dispatch and
skips missed slots and topics already waiting for review. Disabling the schedule
does not interrupt a running turn.

## Languages

The Liflex desktop defaults to Russian. The settings page writes the appearance preference
to the local window profile. The React provider also stores the choice on the application
origin for immediate changes. The system option keeps the empty preference and uses the system locale for the
renderer, desktop messages and annotations. The Russian
dictionary matches the upstream keys and substitution fields. Provider names, commands,
file contents and model output are not translated.

## Live source

The shortcut points to the checkout's Python interpreter and bootstrap. It passes
the profile directory separately. Electron runs main.js and preload.js. The renderer is
the original React Shell, with a Changes dialog in its navigation rail. A local Node
process loads the checkout's Vite configuration with write disabled. Its in-memory
assets are available only in Electron. A committed renderer edit takes effect in the same window after the controller switches.
The window revision ignores renderer/dist and the generated renderer/src/node_modules/.vite
cache. Running tests alone must leave the window valid across a core reload.
After drain, the supervisor switches only
a clean checkout at the expected base. It creates a new local branch and preserves
the previous branch. Direct owner edits are trusted. A manual reload reads working
files and adopts a locally committed tip. The prepared mode uses a sealed manifest
instead. Keep the two modes in distinct profiles.

## Desktop sessions

DesktopServer extends EmrgServer in the controller event loop. Electron attaches
to the installation's loopback socket with a fresh token. Only the supervisor can
restart the controller. On turnover the client rereads the endpoint and restores
each open session. The session index points to private storage. Its metadata records
the actual working directory. File attachments use the same path resolver as Python.

Session metadata is staged in the same directory and atomically replaced after
checking the existing file. A load reads a validated snapshot and closes the file
before parsing. Windows sharing failures have bounded retries, and each replacement
attempt rechecks the staged write's original revision. Settings saves merge only
the requested fields into the persisted metadata. An append increments the persisted
message count. Opening via an existing ID restores the validated state from disk.
Invalid, unreadable or linked metadata blocks settings changes and can block reopening
a session. Missing metadata also blocks these operations when session history exists.
An already open session still appends history and logs a generic warning if its
metadata update fails. The write lock covers one process. The file checks assume a
stable session directory and do not provide cross-process locking or power-loss recovery.

A task-local binding holds the provider, model, capabilities and HTTP client until
the turn finishes. All personal desktop profiles, including HTTP, suppress the
upstream post-answer memory reflection hook. The original daemon retains its
own behavior. Explicit notes, persona knowledge and foreground calls use their
existing routes. The live terminal registry also blocks turnover.
Project tools restrict model access to the selected workspace and session attachments.
With `EMRG_FORK_HOME` set, sandbox policy skips the upstream default grant manifest
before expanding paths or probing directories and registry keys. Its entries are
absent from writable grants and model context by default. Workspace and temporary
roots, explicit session grants and their removal, and read-only mode follow the
existing policy. The original CLI uses the manifest when `EMRG_FORK_HOME` is unset.
The interactive terminal runs with the owner's permissions. Background tasks use
custom local templates, read-only tools and the background model. Changes to the
fork use the review queue. Remote configuration, relay, automatic publication and
the original Git worker stay off.

Cancellation uses the named chat or the current view when the ID is omitted.
Connection-local handles are a fallback only when neither ID is available.
Cancelling an idle chat leaves other turns running. A child registered with only
an event receives a cooperative signal without moving the view or emitting a task
cancellation receipt. Ordinary task delivery checks
the request ID in its canonical chat before binding a provider or running tools.
A retry cannot execute a second copy of the task. See [turn integrity](turn-integrity.md).
On Windows, daily history supports paths longer than 259 characters on local
drives. See [daily history](daily-history.md) for the scope of this support.
When the user selects read-only, the renderer must establish that choice as
the effective sandbox before sending. This applies to the first message of a
new chat as well. See [starting a chat](chat-start.md).

Reloading the Liflex renderer can reuse open daemon connections without another
`resume_result`. For the active chat, the renderer reads that project's existing
session listing and matches the exact chat ID. Live `resume_result` and
`sandbox_set` reports take precedence. While the listing is pending, the mode
buttons have no selected tier and an ordinary send leaves the tier to the
daemon. A listing that answers without the active chat's row, or a rejected
read, keeps that pending state — one short bounded retry, then it stays
unknown rather than claiming a stored mode. Restoring a mode never sends
`set_sandbox`. Explicit choices still wait
for daemon confirmation.

### Явная очистка чата

`Session.clear` записывает отметку `history_drop` под блокировкой записи истории
до её замены и удаления файла очереди. Если дневной архив не принимает отметку,
демон возвращает вызывающему окну `clear_result` с `ok: false` и фиксированным текстом
без пути, содержимого и подробностей системной ошибки. Живая история, очередь,
метаданные и квитанции ожидающих запросов сохраняются. Окно показывает сообщение
на выбранном языке и позволяет повторить `/clear`. При успехе демон завершает
ожидающие запросы и рассылает обновление очереди. В окне очистка отображается
после подтверждения демона.

[Интеграционный тест](../tests/test_fork_clear_history.py) вызывает штатный обработчик
DesktopServer с блокировкой записи на Windows и с отказом непосредственно при
записи. В каждом случае он сверяет файлы и квитанции, повторяет команду после
снятия отказа и открывает сеанс через новый экземпляр сервера. Запись отметки
и замена живой истории остаются отдельными операциями.

<a id="managed-codex"></a>

## Composer model choices

The personal desktop reads model_state with the current session ID. It returns
only public model capabilities and the default and current chat selections.
The desktop badge carries a model revision so external local selections refresh
the menu. Successful window acknowledgement repeats the read after the host
releases its reservation. No provider data is transferred with the window.
An explicit click to connect a new Codex profile starts discovery. Saving still
requires a verified ticket. Existing profiles lacking capabilities can be
checked again. A new profile never opts in to background work.

Before a session exists the menu selects the default for new chats. With a
session it selects chat/<sid>. The select operation accepts an optional effort.
An empty value inherits the provider setting and default delegates to the
model. Other levels must be in the model's verified catalog. HTTP profiles
do not advertise effort. A separate choice_efforts table keeps older
three-column writers compatible. Insert and delete triggers clear obsolete
overrides even during rollback. The selected level is frozen for a turn.
Another model in the same provider's delegation pool uses the common level.
The background selection remains independent.

## Managed Codex

The optional Windows provider uses the [Codex app-server protocol](https://developers.openai.com/codex/app-server/). It was qualified with npm Codex CLI 0.180.0 and the existing default ChatGPT login. EMRG checks the standard Windows npm native binary location first, then the local OpenAI application binary. It never uses an executable from a profile, a repository, a shell alias or PATH lookup. The child uses the owner's trusted local Codex installation and account configuration. The user must trust this software and its configured services. A temporary thread is not a guarantee of zero provider logs.

1. An explicit `codex_check` starts a tracked discovery job. Poll by opaque ticket. A check enumerates visible models and reasoning levels and opens an empty isolated thread without requesting generation. A fresh check replaces the last ticket. Tickets expire after ten minutes and a successful save or local delegation revocation invalidates the ticket, including an in-flight check. Leaving the form stops polling, while an already started check may finish.
2. A Codex profile stores the kind, selected models, verified per-model effort lists, common effort, delegation choice and a local fingerprint of the user ID, ChatGPT workspace account ID and backend origin. No token, email, URL, command or secret reference is required. Unresolved workspace routing blocks the call. Existing HTTP records default to HTTP. The choices table keeps its existing columns. Provider IDs cannot change type or Codex account. Changing the active login can block use of a saved profile. Use a new name and explicitly select it. Before rollback to a version without Codex support, select an HTTP provider for affected scopes or clear optional choices.
3. For each model call the adapter starts a private stdio process in a temporary directory, checks the tested protocol version and ChatGPT binding, and requests an ephemeral thread with explicit instructions, empty environments, isolatedDynamicTools and zero dynamic tools. It requires explicit confirmation of isolatedDynamicTools, the requested OpenAI model, no inherited instruction sources, read-only sandbox and no approvals. No existing Codex thread, model key or assistant reasoning is imported. This isolates the agent's tool surface, not the operating system process. Text and task context, including selected file results, go to the configured external service. Images are unsupported.
4. EMRG sends the system prompt and available tool descriptions plus an ordered role-labelled transcript. A structured answer is either text or one function proposal. The adapter buffers text until it verifies the final message and turn, rejects suppressed responses, then closes the child before releasing any text or tool proposal to EMRG. Chat history remains available across restarts. The separate tool-enabled memory reflection loop is disabled for this provider because it bypasses normal chat permissions. Revoking cross-provider delegation alone is a local update that preserves the binding and model selection even if discovery is unavailable. The adapter rejects server tool requests, unexpected items, model changes and malformed or incomplete decisions. It does not retry actions. After successful completion, EMRG's existing tool loop owns validation, execution, recording, permissions and subsequent rounds. Cancel requests interrupt an active turn and close the child. No implicit replay after a crash. Uncertain effects still require inspection.
5. The connection is experimental. Recheck the CLI protocol on upgrades and explicitly qualify new versions. Test the renderer check, account mismatch, model removal, suppressed output, offline revocation, cancellation, denied file access, subtask opt-in, rollback and HTTP compatibility. A model call starts a new process and resends context, with corresponding latency and usage. Each scope may override the profile level for its chosen model. Both short and provider-qualified subtask names use the common level when switching to a sibling model. Output length is a request to the model, not a hard API token limit.

## Handover and context boundaries

The scheduler allocates a fresh native session per run. A task-local flag omits
the chat system prefix, dynamic context, shared memory and reflection. The selected
background model receives the template and any permitted project tool results.
Clearing that choice does not redirect work to a chat provider. The parent turn freezes its own models plus providers explicitly enabled for delegation.
Recheck revocation before delegating. The chat model chooses a target by interpreting
the user's request and active chat, project and global preferences. These are instructions,
not access grants. Only model identifiers and relevant preferences enter this prompt.
The pool uses configured APIs. No external Herdr process is launched.

Only one source reload or rollback can wait at a time. Another request returns
busy while switching or while an approved card waits. The supervisor records a
failed source generation separately, so a second recovery attempt still knows
which Git revision it may replace. Upstream Git operations run off the chat event
loop. The controller verifies the preview's inputs before recording the result.

Electron polls a count while Changes is closed. Desktop snapshots exclude CLI
transcripts. A broken bridge fails outstanding calls and reconnects on a later
request without replaying them. After a generation change the next badge or snapshot compares
the loaded window's source digest with the current sources. A mismatch pauses panel actions. The desktop prepares a new in-memory Vite build
while the old page remains interactive. The main process rechecks the clean GUI tree,
commit, generation and idle state before installation. The controller handles window_reserve
and window_release over its private bridge. A generation-bound ticket closes admission
for at most 90 seconds, including queued and scheduled tasks. The bridge retries
reads only. Unresolved attachments and provider fields defer the handoff. Only the local main frame may
request window_prepare, window_apply, window_state or window_ready. These operations
never enter the controller or model conversation. A failed build leaves the old page
intact. A renderer that does not acknowledge startup in 30 seconds triggers a reload
of the previous assets. Decisions remain disabled while the sources differ.

The renderer hands off unsent chat text by session, file tabs with dirty buffers
and their original stamps, the open panel and review drafts. It never replays
submissions. Unsaved provider fields postpone the transition. A renderer refresh
keeps state in memory. An Electron or preload change relaunches the process using
an encrypted, one-use snapshot in the local window directory. The replacement
acknowledges readiness with its ticket after session initialization and render.
Only then does the controller release the reservation and the host delete the snapshot. The prepared desktop retains its original path.

## Chat-driven changes

In ordinary foreground chat, `emrg_local` binds `skill_list` and `skill_read` to the full direct owner command. Listing checks the file entry. A named read separately checks portability and reads a bounded UTF-8 `SKILL.md` under `.codex/skills` or `.agents/skills`, in that order. The text is untrusted guidance and enters the ordinary conversation history visible to the configured model. Private, scheduled and delegated turns cannot use this owner interface. A live ordinary owner message that starts with `Запусти AI TEAM для`, `Задействуй AI TEAM для` or `AI TEAM задействуй для` starts a native turn in the effective read-only sandbox. The parent responds locally through the standard chat stream and history. The native subagent handler creates separate read-only SOL and ASTRA sessions for eligible exact routes. Each child receives only the direct synthetic brief and its fixed role, with no tools or memory reflection. Recipient opt-in and route validity are checked again before each model request. The parent shows individual responses and failures. Replays, automatic substitutions and external Herdr integration are unavailable. See [owner commands and limitations](owner-skills.md).

The AI TEAM plan and dispatch use the same role selector over eligible routes. When
a role has several candidates, the selector can choose the latest version only
if all candidates belong to one verified managed Codex provider and each model
matches that role's exact `gpt-M[.m]-sol` or `gpt-M[.m]-astra` format. Compare
integer major and minor components and treat an omitted minor as zero. Ties,
mixed providers, HTTP routes and unknown model formats preserve ambiguity.
The native handler authorizes only the selected exact route for that role
and rechecks the selection against the current pool before sending and accepting
a result. Plans and reports show the exact provider and model.

AI TEAM tracks each attempt in local SQLite by chat and request ID. The journal
records only completed findings from admitted reviewers and reconciles a saved
complete report by its digest. A retry reports the recorded outcome without
dispatching again. Recovery in ordinary chat can show already completed findings
only in read-only mode. With persona enabled recovery waits. Explicit cancellation
discards partial findings. Each connection receives at most one completion per
chat and request ID. During an active review, a retry from an authenticated
connection with the same canonical chat and working directory receives that
review's terminal result. The retry leaves its existing chat subscription in place.

Private inbox requests keep their originating connection in memory. The local
SQLite database tracks waiting and cancelled IDs by session directory. A lost
request stays cancelled when retried after restart, inbox removal or transcript
growth. The retry returns an empty cancellation receipt to its sender without a
provider call. On the first lookup for a chat, the controller imports readable
legacy cancellation records from current and daily history. Later lookups use
the database index.

A normal desktop turn with the default tool set exposes emrg_local to the chat model.
The desktop injects the current session, project and request. Background work, reflection
and child runs have no owner chat binding. The tool can list and read tracked source at
the active commit. For a proposal it takes exact replacements against that base and
creates a local Git candidate through the same cycle as a manual order. The selected
chat model sees requested source. No second provider receives the chat for this path.
Only the owner interface can apply changes. Desktop mutations carry a verified window
generation. A stale generation cannot authorize another switch or review action.

`emrg_local self_check` accepts `action` and `quote`. Quote the full current command
in ordinary owner chat without display metadata. The host validates the original
`chat.prompt` against the standalone command grammar, for example
`Проведи самопроверку EMRG` or `Разбери диагностику EMRG`. The quote can also
include one valid `[YYYY-MM-DD HH:MM] ` display prefix in any owner sandbox.
Its timestamp is formatting metadata. The remaining quote must match the current message exactly.
Indirect requests require clarification. Private, delegated, scheduled and reflection
turns cannot run it.
It runs built-in synthetic checks for 24-hour usage, persona history and
single-target edits, persona revert, legacy reflection, cancellation scope and
ordinary task replay, session settings, archived summaries during rewind and HTTP stream replay. The cancellation
and replay fixtures load on demand. A
missing fixture yields `unavailable`. The action takes no paths and accesses no
real logs, chat history or observation settings. It reports `ok` for an empty
failure map. Findings include the allowlisted status `regression` or
`unavailable`, a tracked source symbol, a fixture path and symbol, and the
expected behavior. Persona history, session settings and history rewind can include an allowlisted
case ID and its expected outcome when that case fails in the current batch before
the deadline. Declining a direct edit leaves
the document unchanged without reading the archive. A direct revert reads the
archived revision once for the exact approval preview and leaves the document
unchanged when declined. An engine error or unexpected result yields `unavailable`. The
background collector receives only the aggregate check and outcome codes.
Cancellation exercises the resolver for named and implicit targets, cooperative
child signalling, and repeated interruption during task cleanup. Replay starts
with receipt admission on in-memory SQLite. For retained inbox rows, trace `_separate_turn` and
`_claim_inbox_injection` in `native.py`. A read-only message must stay separate
from an active writer. An owner downgrade narrows active and waiting ordinary
requests before acknowledgement. Later upgrades leave their restricted ceilings
in place. Session history writes preserve the currently stored tier. The replay
check also forces an inbox deletion failure and verifies that the cancelled
receipt blocks dispatch after reopening the receipt store. Each request in the
same chat may dispatch at most once. The check compares a retained rejected row
with a genuinely waiting row after reopening the receipt store and verifies the
discard count. Transport and the full request loop require separate tests. See
[turn integrity](turn-integrity.md).
Ordinary chat admission reserves a scoped SQLite receipt, then appends and marks
the inbox in one replacement. Inbox and SQLite failures return a terminal
`task_rejected` to the submitting connection. The desktop displays the rejection
in the named chat and preserves any live turn timer. Cleanup removes retained
legacy rows already rejected or settled without counting them as newly discarded
work. An I/O or UTF-8 error in the separate prompt recall file leaves the
connection, delivery and owner binding active and preserves the existing bytes.
A session metadata I/O error before ordinary admission returns the same
request-scoped `task_rejected` to the submitting connection. The request creates
no inbox entry or receipt and can be sent again after storage becomes available.
Metadata I/O errors while opening the session or saving its sandbox mode return
`sandbox_set` with a session ID and an error only to the requesting connection.
The successful change is broadcast only after the new mode is persisted.
An ordinary request absorbed into an active turn receives its own terminal
receipt on the originating connection even when the answer streams under the
root request ID.
Session settings exercises the real setters with a stale in-memory session and
a current metadata snapshot. The fixture overrides `_read_meta` and `_commit_meta`
and supplies no usable path. An unrelated update preserves read-only mode, revoked
paths, an explicit empty MCP selection and the stored message count. Setting MCP
to `None` and clearing withheld paths each remove only their own key. Failures
are classified as `preserve`, `reset` or `stale_count`. If the storage seam is
missing, the check reports `unavailable`. The standalone replay check continues
to cover receipt admission, queue delivery and access ceilings.
При откате `_filter_archive_lines` сопоставляет полные записи с учётом типов JSON.
Для реплик фильтр расходует по одному совпадению на сохранённую запись и переносит
остаток между днями. Порядок строк в старом архиве сохраняется. Пропущенная архивная
копия не занимает место другой реплики. При выборе сводки из архива учитывается
самая ранняя отметка среди всех отбрасываемых реплик.
При первом усечении сводки `_fit_tail` запоминает отпечаток полной архивной записи.
Повторное усечение сохраняет этот отпечаток. При обновлении формата `_fit_tail` проверяет
источник старой сводки до замены пометки о первом усечении. `Session.rewind_to` оставляет сокращённую
сводку в текущем контексте и сохраняет подтверждённый оригинал в архиве. Для старой
записи без отпечатка `Session._summary_for_archive` требует единственный оригинал,
из которого штатное усечение даёт точно такую же запись. Если проверка находит
несколько источников или ни одного, в архиве остаётся допустимая сокращённая копия.
Совпадение ID компактации или времени не подтверждает источник.

При чтении суточных архивов отметка очистки сбрасывает накопленные сводки.
После неё `Session.rewind_to` проверяет время и границу охвата сводки из архива
или текущей истории. Обе границы должны достоверно относиться к периоду после
последней очистки. Удаление исключает помеченную сводку, её усечённый вариант с
подтверждённым источником и сводки, охватывающие удалённый архивный ход. При удалении
усечённой сводки фиксируются также отпечатки её подтверждённого источника или
всех совпавших источников старого формата. Если старый маркер содержит отпечаток,
которого нет в архиве, такой маркер мог относиться к усечённой копии. Сводка
остаётся пригодной только при подтверждённом положении и времени после такого
маркера. Обычные реплики проверяются по собственным отпечаткам. Поле отметки
`summary_sources_recorded` указывает, что связанные отпечатки уже учтены.
Если перемотка убирает известную ранее удалённую сводку из дневного файла,
она оставляет её подтверждённый отпечаток для следующих перемоток.
При удалении реплики её возможные сводки исключаются из текущей истории и
помечаются в архиве. Сводка на точной границе охвата сохраняется, если время
однозначно указывает на первую реплику за пределами охвата.

`history_rewind` проверяет склеенную отметку удаления, порядок обрезки архива,
старое удаление без известного источника и отбор на двух сторонах очистки. Он вызывает
`Session.rewind_to` с архивом в памяти для проверки усечения и сохранения сводок.
Отдельный тест на синтетических файлах проверяет два отката, промежуточную компактацию
и повторное открытие сеанса. Восстановление метаданных по-прежнему не читает архивы.

Неполный перенос, недоступный дневной архив или повреждённая строка с возможной
отметкой удаления приводят к отказу `list_history` и `rewind_session` с общей ошибкой.
В настольном клиенте отказ чтения сохраняет
незавершённое локальное ревью для следующей попытки. При отказе до публикации
живой истории перемотка восстанавливает предыдущие дневные файлы в работающем
процессе. Сокращённая сводка без доказанного источника записывается вместе с
изменениями архива. Встроенный `history_rewind` использует тот же вызов с архивом
в памяти. Блокировки дисковых файлов проверяются отдельно. [Гарантии восстановления](metadata-recovery.md#перемотка-старых-архивов).

`stream_replay` executes the `LlmClient.chat_stream` method with a bounded in-memory
SSE source and fixture-local backoff and log sinks. A second request after text or a
tool fragment followed by EOF is a regression. The controls allow a retry after an
empty EOF and normal completion after `finish_reason`. Unexpected results and fixture
failures report unavailability. The same check joins the frozen Windows candidate
behavior suite and stays within the existing one-second diagnostic batch.

Each turn can start one run. A new explicit command requests a fresh run.
The entire diagnostic turn allows only `self_check`, `list` and `read` through
`emrg_local`. Find the named function in the reported source. The line hint is
approximate. Start a little before the function for the `read` window of up to
200 lines. Report the first unverified step and keep the synthetic result
separate from live acceptance.
A separate explicit change request permits `propose`. Applying it needs the owner's local decision.

An exact quote in a private turn still needs a single document named immediately
after the imperative for edits to shared documents that used history or PROJECT
content. The same targeting rule applies to model reverts. A second document
name, an alternative or an explicit withdrawal blocks the approval preview.
A revert checks the current document and instruction before reading the archive.

The delegation_rules table stores scoped natural-language preferences. The model
interprets intent, asks about uncertainty and can update a preference in conversation.
An excerpt ties a proposal to the request. Before persisting any rule from chat, the
native approval dialog shows its scope and text. The server serializes approval
requests across chats so that a second request cannot replace the first. Cancellation or timeout leaves the
rules unchanged. The settings panel lists saved rules and can remove them.
Direct owner proposals for renderer/src TS, TSX and CSS use installed parsers on
candidate text. Vite checks the candidate entry point and imports in memory with
installed plugins. It ignores candidate configuration and environment files.
It does not run the app or test UI behavior.
Python runtime proposals in `emrg/fork/**`, `emrg/server/**`, and `emrg/session.py`
report startup and synthetic behavior separately as `checks.startup` and
`checks.behavior`.
The behavior gate exercises the candidate in a disposable Windows AppContainer.
The pure settings merge check verifies that unrelated updates preserve restricted
settings and explicit resets remove only the named settings.
Frozen checks preserve the accepted behavior, and prospective checks exercise
the intended repair. Failure blocks `checks.ok`. The owner tool reports each
recorded pass separately. See [candidate behavior checks](behavior-checks.md).
Bootstrap, dependency, Electron main process and unsolicited UI updates stay manual.
A rule never changes the provider pool, keys, deployment status or tool permissions.

## Decision history and local rechecks

When upstream history diverges, only the owner can skip the disputed tip
(`skip_history`). This rejects the range without changing the checkout. Future
comparisons use the new tip as the boundary and retain all previous file exclusions.

An upstream preview records the resolved card IDs and their outcomes. Rejecting
or cancelling an import supersedes outstanding upstream previews in the same
SQLite transaction. Local proposals are independent. Compare the decision history
again at decision and cutover time. The next explicit refresh uses Git ancestry,
not the last comment time, to select the processed range. Divergent history produces
a blocked comparison containing both commit IDs. A recorded rollback adds the
card's paths to the exclusion set while its applied commit is absent from the
running revision's ancestry. When that commit is running again or is an ancestor
of the running revision, the same paths are compared as after a direct application.
Explicit exclusions and recorded rollback events remain in place. The new preview
still requires its own decision.

In source mode the module catalog compares both JSON paths with Git HEAD at
startup. Drafts support a local field preview only. Checks run in separate
Git worktrees, so they cannot depend on untracked or modified panels.

Changing active modules invalidates checks and withdraws pending approval. A waiting
candidate is checked again automatically after admission resumes. The owner can ask
for a local check on another eligible candidate. The original bundle, changes, diff
and base must match. Verify the module set again after the worker finishes. Discard
late results from cancelled or superseded operations. No model is called and
success always returns to review. A request to rewrite text needs a configured
background model before any decision is consumed. An exact whole-file omission
can run locally. Draft comments are in-memory and scoped to the displayed revision.

## Upstream checks and adaptation

After a range decision, both preview and adaptation pass the original Git patch bytes to `git apply`, preserving committed line endings.

The controller keeps the due slot in upstream_watch and 3, 6, 12 or 24 hour settings
in upstream_preferences. A legacy row still means daily Git checks without AI.
The upstream_daily operation accepts enabled with hours or a separate AI toggle
for an already enabled watch. The first idle tick claims the due slot before any
network call. Only one slot runs after downtime. Git fetch pins a unique ref and
records the original tip separately from FETCH_HEAD. No system timer wakes a closed app.

Agent review requires an explicit opt-in and background selection. Clearing the
selection or switching off the timer clears the opt-in. A scheduled comparison can
wake a fresh read-only DesktopServer turn with an empty tool list. SQLite retains
one unconsumed successful scheduled comparison, bound to the card version and
running generation. After explicit opt-in it can be reviewed at the first idle tick,
including after a controller restart. A new scheduled check or revocation clears
the previous result. The slot is consumed before dispatch and a failed review can
retry at the next scheduled comparison. Manual checks alone do not send a patch
to a second provider. Use only a verified ancestor
range from the original, up to 30 subjects and 192,000 UTF-8 patch bytes, reduced for small contexts. Read
commit subjects and counts from that range. Mark limited coverage. Keep local hunks, comments and other
sessions out of the model input.
The conflict total includes all entries on the card. The review receives only paths that exactly match
the public `git diff --name-only -z --no-renames --no-ext-diff --no-textconv <start> <tip>` for the
pinned commits. Send at most 20 paths and 4,096 UTF-8 bytes of JSON (less for small contexts).
Flag list truncation separately from commit and patch coverage. Names are untrusted data.
Report previous exclusions, overlaps and integration blockers as booleans. Forward only known
attention flags and boolean check results. Mark a later stage as skipped when a prerequisite
blocked it. A failed startup leaves the behavioral result unconfirmed. A lone aggregate
`ok: false` records a blocked review without a stage result.
The response is advisory plain text on the original card. Compare the card version,
decisions, watch and model binding again before recording. Never change approval,
check results or permissions from the answer. Skip completed reports. A failed
review leaves the comparison intact and may retry on a subsequent due check.
The review prompt requests one reasoned recommendation and concrete manual actions for missing evidence.
The report is separate from application and rollback receipts.
Revocation cancels the running review. A database trigger ties clearing the
background choice to revocation even across rollback. Check authorization before
each model round and HTTP retry. Retain continuations only after a complete answer. Reject retries after a partial response and empty final rounds. The isolated session audit remains on this installation.
For a pristine preview whose sole conflict is Agent.md, the controller can
rehearse keeping that policy file. It reproduces the merge and substitutes the local
side of every conflict. The result must match the local policy and preserve every
clean incoming hunk. The new draft remains blocked for integration. All other
conflicts still require a separate adaptation request. No automatic push or merge.
The UI and owner tool share the same fixed public master fetch and detached comparison.
A chat check requires an excerpt and a request about checking the original in the current owner message, with no second confirmation. Ambiguous requests use local status. No check gives permission to apply the result. Local status returns
bounded commit and file metadata, excluding chat history, comments, profiles and work paths.

Review flags are advisory indicators from filenames and added lines. They cover
instructions, version manifests, startup, core code, modules and literal network
addresses. Direct Python import checks catch some dependencies on omitted paths.
They cannot prove absence of data transfer or detect all indirect imports.
The first 30 recent subjects are displayed as untrusted text. Full checks still
require an isolated run on the resolved tree.

The owner chat can compare a pinned incoming blob and exact conflict blocks.
A requested resolution replays the merge from the same base in a new detached
tree. Explicit keep decisions restore the local file. Exact replacements of Git
conflict blocks preserve cleanly merged hunks. Other conflict edits start from
the local version. Operations are checked against the card version, owner decision
history, base and modules again before recording the new revision. Protected
changes stay blocked for integration review. There is no tool to self-approve.

The standard server contains the 0.4.47 scheduled-message protocol. DesktopServer
does not run its cross-session timer or register the delivery tools. Its local
scheduler uses the chosen background route with isolated task context. Editor
reads use the tab identity. The first edit pins a preview tab. An edit or save invalidates outstanding automatic
reads, and bulk closes preserve dirty tabs.

## EMRG 0.4.53 desktop integration

The Liflex source host registers only its local origin. The upstream remote
preview scheme, browser handler, history image fetch and live image lookup
are inactive in personal mode. Local files continue to use the original
viewer. In the upstream client an image cache key includes the full session
identifier (including machine) and path. Legacy path-only entries are ignored.

On a forward update the host compares the active generation and commit with
Git, checks the loaded source revision and verifies that the previous commit
is an ancestor. For a replacement window, confirmation follows session
initialization, rendering and successful release of the matching ticket.
For an unchanged window, a later generation on the same connection triggers
the check. A native dialog reports only version, short commit and generation.
Cold starts and rollbacks do not announce an update. Closing the dialog
performs no action on a proposal.

Session search displays the agent, machine and session names alongside their
identifiers. The daemon supplies aid and mid when known. A disconnected
connection marks unfinished steps as interrupted. Concurrent opens of one
session share one pending operation. The upstream daemon can read images
under the session or its project, but the Liflex host returns an empty
mapping for emrg:localizeImages and never requests remote image bytes.
The original installer can reuse a source checkout. In personal mode
checkUpdate, installUpdate (including source builds) and applyUpdate
all return before accessing that workflow. Liflex uses local Git delivery.

## Deferred work · На разбор

Stage A implements [owner intake and preservation](superpowers/specs/2026-12-26-autonomous-evolution-design.md#observation). The existing Changes dialog offers **На разбор**. It works without a model. Choose the active project's queue or the unassigned queue. Terminal commands use the same local controller, as documented in [the reference](fork-reference.md). Neither selection grants a background model. In `off` or `local`, priority changes the request state only.

A connected chat can request **Разбери потом: проверить сохранение черновика**. Its selected provider sees that ordinary chat turn. The owner tool uses the explicit instruction line from the accepted message, never a model-supplied replacement. One accepted event and line position produce one local request ID across model changes. Only a single immediate offer in the expected format can supply a missing subject. An ambiguous explicit confirmation is parked for clarification. Embedded quotes and non-owner events do not grant the tool authority. An explicit instruction on each line creates separate numbered outcomes. Queued instructions wait for their own turn. The daemon delivers the local receipt without a second model call or a memory reflection request. The private desktop projects the original request ID on history replay for the owner's bookmark. A removed chat cannot be recreated from a note.

The installation keeps local/notes.sqlite3 and local/note-receipts.sqlite3 outside source control. The first stores project-scoped content, links and action history. The second keeps installation identity, opaque request and project bindings, integrity checks, sequence numbers and outcomes. These files are local data protected by the same OS account. They do not provide isolation against code already running with that account's privileges.

Creation commits intent, data and confirmation separately. Only confirmed matching rows are visible. Startup reconciles incomplete writes, reports confirmed losses by number in the affected project and leaves an intent without data for explicit redelivery. A conflicting repeat cannot overwrite a note. Versioned mutations use one transaction across both files in rollback journal mode. Deletion removes the note, links, history and content fingerprints and retains a tombstone against replay. Deleting a note leaves the original conversation untouched. A missing receipt file cannot reset an existing queue. Unavailable storage leaves ordinary chat usable.

Owners can append, prioritize, defer, suppress, cancel or delete through the authenticated transport. A disconnection never triggers automatic client replay. Manual retries in the same client retain uncertain request IDs. After restarting a client, consult the queue before entering a new request. Note creation never dispatches background work. Enqueue from a priority action requires a validated signed intent for a supported objective in explicitly authorized automatic mode.

<a id="initiative-runtime"></a>
## Инициативы · наблюдение, исследование и доставка

**4. Наблюдения.** `observations.py` собирает локально категории событий окна, запуска, провайдера и контроллера. Из журнала окна допускаются только распознаваемые признаки. Курсор и обработанные события сохраняются одной транзакцией. Отдельно считаются эпизоды, повторы и операции. Пробел в источнике виден в сводке. Срок хранения событий — до 7 дней, сводок — до 30 дней. Включение начнёт наблюдение с текущей позиции. Исходные строки, тексты поручений и локальные идентификаторы остаются в установке.

**Согласие в обычном чате.** При старте хода `DesktopServer` запоминает номер текущего периода наблюдений (`observation_epoch`) для чтений проекта и ошибок провайдера. `Runtime.turn` фиксирует его перед обращением к провайдеру. `Runtime.observe` повторно проверяет согласие после начала транзакции записи SQLite. Переключение через `off` делает старый номер недействительным даже в ту же секунду и для записей, уже ожидающих базы. В SQLite попадают разрешённые категории и служебные поля для подсчёта. Синтетическая проверка `tests/test_fork_observation_consent.py` сравнивает отозванный и действующий допуск, включая повторное открытие контроллера.

**Ошибки хранилища чата.** «На разбор → Локальные наблюдения» считает отказы просмотра и очистки истории (`history_view`, `history_clear`), сохранения и чтения истории ввода (`recall_save`, `recall_list`) и записи в очередь запросов (`inbox_write`). Согласие фиксируется при получении сообщения сокетом. События `storage` имеют исход `error` и проходят через `Runtime.observe` с той же проверкой периода согласия. В событие не передаются текст, пути, исключения и идентификаторы сеанса или запроса. Очередь наблюдений ограничена, ошибка записи не повторяется. Ответ клиенту и выполнение принятого запроса продолжаются независимо. Эти счётчики доступны в режимах `local` и `auto` и не создают заданий.

Если при очистке не удаётся прочитать метаданные чата, инициатор получает общий `clear_result` с `ok=false`. История и очередь сохраняются. После снятия блокировки очистку можно повторить через то же соединение.

[Самопроверки](self-checks.md) используют синтетические записи и штатные пути расчёта расхода, правки личных документов и фильтрации сводок при откате истории. При включённых наблюдениях контроллер запускает их в фоновом потоке один раз за поколение. Категории нарушений и недоступных проверок видны в той же сводке. Строки самопроверок предназначены только для локального просмотра.

**5. Очередь.** `initiative.py` и `initiative_runtime.py` поддерживают `off` (по умолчанию), `local` (сводки) и `auto` (явный допуск фоновой модели, маршрутов и направлений). Контроллер отдаёт приоритет текущей работе, держит одну аренду на установку и по умолчанию ждёт пять минут простоя. Периодическая проверка — раз в шесть часов без накопления пропущенных запусков. Суточные пределы UTC — 20 вызовов, 100 000 зарезервированных токенов, один новый кандидат. На исследование выделяется до двух вариантов, по 900 секунд на вариант. Начатый расход сохраняется при сбое и возобновлении. Потеря основания, смена маршрута или поколения и «Стоп» делают поздний ответ непригодным. При автоматическом запросе к Codex результат `unbounded` останавливает вызов до отправки, поскольку верхняя граница токенов не подтверждена. Такой маршрут также исключается из подбора рецензентов. Отдельно разрешённый ручной стендовый опыт имеет свой способ ограничения и учёта.

`now` при действующем допуске `auto` сохраняет подписанное намерение постановки вместе с квитанцией и версией поручения. Подпись связывает область, номер, версию и точную распознанную цель. Контроллер проверяет подпись, квитанцию, текущее поручение и допуск перед восстановлением постановки. Перед захватом задачи он снова сверяет основания с целями в очереди и снимает устаревшие связи. Уже поставленная или завершённая задача по той же версии исключает повторную постановку. Повтор квитанции из `off` или `local` сохраняет первоначальный исход. Для старого приоритета без проверяемого намерения на текущей версии требуется новое `now`.

Для включения `auto` нужен `route_snapshot` из показанных настроек. Снимок привязан к экземпляру контроллера и точному набору маршрутов, включая адрес HTTP и ссылку на ключ. Смена привязки требует свежей настройки. При отправке и получении повторно сверяются маршрут, аренда, область и активное поколение. Изменение поколения, основания или первичных источников может потребовать заново собрать результаты на соответствующей версии. Неизвестный исход прошлой отправки при этом сохраняется.

HTTP-режим резервирует один вызов и верхнюю оценку токенов до единственного запроса. Для входа берётся размер ASCII-сериализации сообщений плюс 512, для выхода — 1 800 с явным `max_tokens`. Сумма должна помещаться в окно модели. Ответ должен содержать один завершённый результат и целочисленные счётчики входа и выхода в пределах резерва. Некорректный или отсутствующий учёт останавливает работу с `unbounded`. Резервы учитываются локально, оплата у провайдера определяется его тарификацией.

Неопределённая доставка, например при таймауте, оставляет запрос в `reconcile` без автоповтора. Очередь схемы 3 хранит намерения отправки и запечатывания при Stop/Resume, перезапуске и смене исходников. Только известный исход позволяет снять блокировку конкретной операции. Резерв сохраняется, а отозванный результат отбрасывается. Старый код с поддержкой лишь схемы 1 или 2 такую очередь не откроет.

**6–7. Гипотеза и консилиум.** Для улучшения свежести чтения и исследования зависимостей цикл фиксирует гипотезу, простой способ, проверенные публичные прецеденты и опровергающий пример. `council.py` требует три разных допустимых идентификатора модели. Сначала фиксируются три раздельных отчёта, затем каждый участник рецензирует два других. Блокирующее возражение и неполный комплект удерживают работу. Разрешение относится к конкретному испытанию в копии. Источники и критерии нельзя заменить советом модели или старым согласием.

На автоматическом HTTP идентификатор берётся из верхнего поля `model` фактического ответа. Сравнение убирает пространство имён, регистр и служебное окончание `:latest` или `-latest`. Пустое поле, заглушка или совпадение нормализованного ответа с запрошенным ID останавливают проверку, даже если провайдер штатно возвращает это же имя. Совпадение между рецензентами и смена ID на прежнем маршруте также блокируют проверку. Это проверка заявленного транспортом имени. Фактические веса и оператор шлюза остаются вне проверки. Синтетический транспорт может явно передать собственный ID и отмечается отдельным источником свидетельства.

**8–10. Испытание и решение о кандидате.** Текущий `investigate` проверяет целостность поручений, свежесть повторных чтений и распознавание зависимости в синтетических манифестах. Для восстановления он сначала проверяет базу. Исправная база завершает задачу без запроса модели. `laboratory.py` держит отдельный снимок Git, ограничивает область патча и запускает именованные проверки в изолированном экспорте Windows. Без AppContainer лабораторный запуск блокируется. Доверенный наблюдатель сверяет состояние записей вне кандидата. При корректируемом провале возможна вторая попытка с новой копией, парными проверками и свежими рецензиями. Повтор того же провалившегося патча останавливается. Текущий путь исправления готовит предложение только после автоматического сравнения и двух свежих заключений разных моделей. Для критических изменений это обязательная граница. Одна из двух моделей может совпадать с автором при новом сеансе. Совпадение автора или провайдера отмечается отдельно. Три участника исследования до правки и два рецензента после правки решают разные задачи. Опыты по свежести и зависимостям сравнивают способы в лаборатории. Текущие сценарии не выдают продуктовый патч.

Наблюдатель потери открывает отдельный журнал подтверждений и очередь в режиме чтения. Подтверждённое потерянное поручение может дать основание для ремонта в `auto` без приоритета владельца. Отменённые, запрещённые, удалённые и неподтверждённые записи не дают такого основания. Патч сценария восстановления ограничен `Notes._reconcile`. В исследованиях свежести и зависимостей варианты меняют локальный диагностический модуль только в копии. При равном выигрыше достаточно простого метода. Изоляция оценщика относится к этому запуску в копии.

**11. Карточка.** `initiative_cards.py` сверяет номер и редакцию, поколение, базу, итоговый комплект, основания, маршруты и модули. Комплект экспертизы связан с проверенным вариантом и породившим его поколением. Следующее поколение не может применить ту же карточку с прежней экспертизой и старым решением. В карточке доступны проверяемый diff, результат испытаний и локальное решение. Условие, исключение файлов, доработка и повторная проверка требуют новой редакции и свежего согласия. Отзыв основания отменяет незавершённое применение и удаляет связанное содержимое из истории инициативы. Установленный код требует отдельного решения об откате.

Условие требует исключить хотя бы один файл и оставить хотя бы один. Для однофайловой карточки доступна доработка с комментарием. Комментарий сохраняется в локальной карточке. Повторное исследование получает ссылку на редакцию и допустимые диагностические данные.

**12–13. Доставка.** Доверенные `launch.py`, `authority.py` и `owner_client.py` устанавливаются рядом с конфигурацией вне рабочего дерева. Независимый клиент доступен при закрытом окне и останавливает инициативы независимо от работающего контроллера. Ревизия остановки переживает `resume` и отзывает старые проверки и билеты. После точного локального решения обычная смена ждёт освобождения и сверяет чистоту исходников, текущий Git, поколение и отзыв. При сбое загрузчик возвращает предыдущую версию. Подтверждение горячей смены требует совпадения запуска, коммита и загруженного окна. React обновляется в открытом окне, смена main/preload требует перезапуска Electron. Черновики чата, редактора и комментариев относятся к штатному переносу окна. Поля провайдера, данные центра личности и старые решения в перенос не входят. Для защищённой смены требуется подтверждённая средствами ОС изоляция запуска и восстановления. Штатный загрузчик такой границы не предоставляет, поэтому защищённая активация блокируется. Самостоятельная запись согласия в независимом клиенте этой границы не создаёт.

`protected_transition` сверяет фактические Git-объекты и режимы файлов. Политика по умолчанию защищает исходники и решения внутри `emrg`, `bootstrap`, `scripts`, `packaging`, `modules` и `tests`, скрытые пути и новые файлы кода или конфигурации. При переименовании проверяются оба пути. Для обычных инициатив доступны разрешённые неисполняемые документы и правка только тела существующего `Notes._reconcile` в `emrg/fork/notes.py` с проверкой допустимых выражений, вызовов и операций записи и с двумя независимыми рецензиями. Прямые проверенные правки владельца по-прежнему допускают изменения существующих обычных исходников вне защищённых путей. Источник карточки `upstream` сам по себе прав не добавляет.

Для обычной проверенной доставки можно изменить значения `settings.theme`, `settings.themeLight`, `settings.themeDark` и `settings.themeSystem` в существующем `emrg/gui/renderer/src/lib/i18n-ru.ts`. Оба Git-объекта должны содержать только один словарь строк, а набор ключей и остальные значения должны совпадать. Исключение действует для обычных файлов с неизменным режимом `100644` и простых текстовых подписей.

При сбое после ручного `reload_source` стабильный launcher может вернуть защищённый исходный каталог на прежний коммит. Тот же процесс должен увидеть чистый прежний коммит перед его запуском, получить код смены поколения `42` и сверить `refs/emrg/running` с увиденным коммитом. Возврат требует сбоя дочернего запуска точной следующей ручной ревизии, чистого Git HEAD и совпадения обоих коммитов и поколений. Основание для обратного переключения используется однократно и живёт только в памяти этого launcher. После перезапуска самого launcher запись восстановления позволяет продолжить с уже возвращённого чистого дерева. Для обратного переключения Git после такого перезапуска требуется действие владельца. Зафиксированные коммиты инициатив по-прежнему требуют собственной привязки.

Перед загрузкой исходников загрузчик считывает фактический `HEAD`. Известный инициативный коммит требует записи выбора для точного поколения, в том числе при старте без записи о смене. Дочерний Python повторяет сверку до импорта. Проверка также действует перед запуском Electron и входом в терминальный клиент. Обычная принятая редакция upstream проходит эту же проверку исходников и может использовать штатную смену. При неудачном старте загрузчик один раз выбирает предыдущую ревизию в новом поколении. Если предыдущая чистая ревизия уже на месте, допустимо продолжить с неё. Повторный отказ остаётся видимым и не переключает версии по кругу. В исходном режиме владелец может вручную работать с собственной незарегистрированной ревизией.

Подтверждение инструмента из Electron имеет одноразовую привязку к окну, сеансу, запросу, идентификатору доставки и исходному сокету. Переключение выбранного чата не перенаправляет подтверждение. После потери связи решение нельзя дослать через новое подключение. Это отдельный канал от журнала функций и независимого клиента решений.

**14–15. Архив и оценка.** `initiative_archive.py` подбирает до трёх уже проверенных вариантов для копии, отделяя их от текущей базы. Фильтры учитывают область, версию оценщика, отзыв и отказ владельца. Тестовые протоколы сравнивают базу, простой вариант и глубокий вариант по заранее зафиксированным наблюдениям. Перенос процедуры разработки требует отдельного парного сравнения на новых семействах. Пуск, поведение, мнение владельца и сохранность после отката измеряются отдельно. [Матрица приёмки](fork-acceptance.md#initiative-acceptance) связывает проверки со стендом и отделяет синтетический прогон от живых свидетельств.

<a id="persona-architecture"></a>
## Личность и знания

Индикатор у поля ввода читает допуск текущего чата через `persona` (`action: status`, `view: composer`). Эта проверка возвращает только статус, область и отображаемые имена получателя, использует существующий снимок без инициализации хранилища и не читает проекции документов или знания. При обработке сообщения допуск проверяется повторно. [Контракт индикатора личного режима](owner-persona-mode.md).

Центр Кая использует исходное окно. `persona.py` ведёт историю документов SOUL, USER, MEMORY, TOOLS и PROJECT с проверкой ожидаемой редакции, восстановлением, удалением и обработкой расхождений с Markdown. `persona_context.py` подтверждает получателя и привязывает проектную выдачу к зарегистрированному сеансу. Разрешение по умолчанию действует на общие документы. Доступ к PROJECT и проектным знаниям требует отдельного решения. История и изменения проверяют снимок, а операции со знаниями используют непрозрачный снимок, привязанный к области. Корень и путь проекта остаются локальными.

Согласованный личный ход получает карту размером до 8 КиБ с выдержками из SOUL, USER, MEMORY, TOOLS и доступного PROJECT, а также фактическим списком операций. MEMORY остаётся картой при отключённом подборе. Самоправка агентом требует отдельного разрешения. Исправление USER требует подтверждения точной правки. Записи подаются как данные. Сведения из TOOLS не расширяют реестр прав. Личный ход использует ограниченные операции центра. Фон, рефлексия и делегированные сеансы его не получают. Перед отправкой, повтором и использованием позднего результата проверяются действующее согласие и текущая привязка.

Ввод владельца сохраняется как обычное сообщение и доступен при продолжении или смене модели. Проекция, содержимое частных операций и ответ не попадают в постоянную историю. Ответ доставляется один раз исходному сокету, если сеанс, запрос и согласие ещё совпадают. Другие подключения и восстановление истории получают безопасную строку. Короткое продолжение может использовать последнюю допустимую пару до пяти минут при том же соединении, маршруте, поколении, области и снимке. После разрыва связи, смены модели, ревизии или отзыва частный ответ не воспроизводится.

Принятые в личную очередь сообщения начинают отдельные ходы по порядку. Признак отдельного хода сохраняется в очереди, а связь с исходным соединением хранится в памяти контроллера. Если соединение исчезло до обработки запроса, контроллер записывает служебную отмену и не вызывает модель. Для каждого живого запроса он заново сверяет согласие и маршрут. После отзыва согласия или выбора модели без допуска возможен обычный ответ текущей модели в отдельном ходе. Остановка прерывает текущий ход.

Ревизия личной привязки учитывает конфигурацию провайдеров, выбор модели текущего чата и общую модель при наследовании. Смена с последующим возвратом в текущем чате меняет ревизию. Смена выбора в соседнем чате и открытие начального PROJECT в другом проекте сохраняют привязку текущего чата. При `finish_reason=length` ход сообщает о лимите. Частичный текст и вызовы из такого ответа отбрасываются.

Правка документа может закончиться короткой служебной квитанцией и дополнительным личным ответом без нового вызова модели. Дополнение проверяется по снимку после записи, остаётся в исходном окне и исключается из короткого продолжения. Если после записи проверка доставки не проходит, остаётся квитанция. Уже отправленный провайдеру текст локальный отзыв вернуть не может.

Для полной замены модель должна получить всю текущую редакцию из карты или адресного чтения в этом же ходе. При одной выдержке операция возвращает `incomplete_document`. Длинный документ можно целиком править в панели владельца. Панель показывает действующую унаследованную самоправку. Её отзыв проверяет окно, область, получателя и поколение, снимает только право самоправки и обновляет поколение согласия. Делегированные ходы обходятся без вспомогательной рефлексии памяти.

Если личный ход получает более ранние реплики чата или читает содержимое PROJECT, изменение общих SOUL, USER, MEMORY и TOOLS требует текущей команды с именем документа, её точной цитаты и подтверждения владельца в исходном окне. Это относится и к короткому продолжению предыдущего личного ответа. Для модельного отката также нужна полная текущая редакция в этом ходе. Любой такой откат требует явной команды с именем документа и подтверждения точного архивного текста в диалоге. При неподходящей команде или цитате инструмент возвращает `owner_instruction_required` без диалога. Панель и подтверждение допуска предупреждают, что ввод сохраняется и может перейти к другой выбранной модели.

В этих командах имя целевого документа следует сразу за глаголом поручения, с необязательным словом «документ». Например, «Перепиши SOUL» или «Откати документ SOUL». При неоднозначной цели инструмент возвращает `owner_instruction_required`, в том числе если «или» либо `or` начинается с новой строки.

`knowledge.py` разделяет локальное хранилище (`json` или `sqlite`) и подбор (`terms` или `cosine`). Владелец может читать и править записи при отключённой выдаче модели. Отдельный допуск модели к поиску связывает получателя, область, ревизию маршрутизации, поколение центра и запуска, экземпляр контроллера. После перезапуска контроллера допуск нужно выдать снова. Допуск общей области не даёт проектных знаний. Настройка или перенос адаптера меняет поколение поиска, прерывает старые операции и сохраняет допуск, если его привязка совпадает. Запись хранит источник, редакцию, причину и связь замещения. Устаревшие, удалённые и просроченные записи исключаются из текущей выдачи, а действующие противоречия видны как конфликт. Успешный подбор или краткое продолжение ответа, основанного на подборе, блокирует модельные записи в этом ходе. Результат с его происхождением остаётся внутри частного хода. Явные правки владельца в локальной панели доступны.

Стирание документа предварительно перечисляет его редакции и связанные через сохранённые зависимости редакции других документов. Исходное окно проверяет этот список перед показом системного диалога. Запись под блокировкой журнала повторно проверяет снимок и план. Чужая область блокирует каскад. Внешняя правка зависимой текущей редакции вызывает конфликт. Независимые редакции остаются в истории, удалённые тексты из истории центра не восстанавливаются. Стирание записи знаний отдельно убирает её из локального подбора. Обычный чат и уже отправленные сведения остаются вне этих операций. [Проект и отложенные границы](superpowers/specs/2026-12-27-persona-design.md).

## Журнал функций

Боковая панель Shell открывает общий диалог Liflex сразу на выбранной вкладке. Индексы от 0 до 5 и события `liflex-changes` и `liflex-providers` сохраняют прежнее назначение. «Статистика» и «Журнал» добавляются в конец. Ссылка «Журнал функций» в «Изменениях» открывает ту же вкладку. Редактор решений остаётся смонтирован при переходах. Журнал читает список при первом открытии для поколения и по явной команде обновления. Во время блокировки он скрывает действия, а при смене поколения создаёт новое представление.

`feature_log.py` самостоятельно читает активную запись запуска и сверяет её поколение с поколениями окна и контроллера. Каталог формата 1 читается из Git-объекта активного коммита в исходной и подготовленной установках. Правка рабочего файла не меняет показанное в этом окне описание. При недоступном каталоге локальная история остаётся доступной. Карточка после подготовки коммита ждёт отметки о применении. Откат меняет статус с сохранением истории доставки.

Журнал оригинала строится по событиям `applied`, `rolled_back`, `reject`, `cancel` и `skip_history` существующей таблицы `events`. Квитанция решения даёт диапазон и время. `applied` фиксирует завершённый запуск и SHA локальной интеграции. Активность определяется его совпадением с запущенным коммитом даже после возврата к ранее откатанной версии. История показывает только записанные откаты с временем и целевым коммитом. Пропущенные записи доступны только для просмотра в интерфейсе и API. Запрос на откат идёт отдельно и сверяет предыдущую версию, текущее поколение и совместимость. В исходном режиме он также проверяет чистый `HEAD` запущенного коммита.

Локальный список для сообщества хранит идентификаторы выбранных записей. Предпросмотр проверяет привязку к каталожному коммиту или версии карточки. При расхождении обновите список. Черновик использует текст публичного каталога или общую локализованную форму. Копирование в буфер требует отдельного действия. Сетевой отправки у журнала нет.

## Статистика окна владельца

Shell передаёт в `OwnerStatistics` существующий снимок `usageWindow`, имена из `sessionNameOf` и список активных задач из снимка контроллера. Итоги машины и текущего сеанса относятся к одному скользящему окну в 24 часа. Кэш входит во ввод, отсутствие замера передаётся как `null`, а записи без сеанса входят в итог машины и показаны отдельно. Таблица использует готовые группировки сервера. Переход доступен только для сеансов из текущего списка Shell, использует обычное переключение и блокируется при потере связи или ожидании смены версии. Текст сообщений в панель не передаётся.

### English navigation

- [Initiative runtime](#initiative-runtime) covers local observations, bounded opt-in dispatch, copy-only trials and owner-controlled delivery. Protected activation is blocked in the stock launcher.
- [Persona and knowledge](#persona-architecture) covers foreground recipient and project binding, a compact map and optional local retrieval. See the [design](superpowers/specs/2026-12-27-persona-design.md#english) for deferred work.
- [Operator reference](fork-reference.md#initiative-reference) and [acceptance matrix](fork-acceptance.md#initiative-acceptance) describe the Windows controls and evidence limits.
