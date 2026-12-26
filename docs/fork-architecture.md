# Local fork runtime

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

A task-local binding holds the provider, model, capabilities and HTTP client until
the turn and its reflection finish. The live terminal registry also blocks turnover.
Project tools restrict model access to the selected workspace and session attachments.
The interactive terminal runs with the owner's permissions. Background tasks use
custom local templates, read-only tools and the background model. Changes to the
fork use the review queue. Remote configuration, relay, automatic publication and
the original Git worker stay off.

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

A normal desktop turn with the default tool set exposes emrg_local to the chat model.
The desktop injects the current session, project and request. Background work, reflection
and child runs have no owner chat binding. The tool can list and read tracked source at
the active commit. For a proposal it takes exact replacements against that base and
creates a local Git candidate through the same cycle as a manual order. The selected
chat model sees requested source. No second provider receives the chat for this path.
Only the owner interface can apply changes. Desktop mutations carry a verified window
generation. A stale generation cannot authorize another switch or review action.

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
a blocked comparison containing both commit IDs. File exclusions accumulate across
revisions and disappear only when a revision explicitly includes the file again.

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

The controller keeps the due slot in upstream_watch and 3, 6, 12 or 24 hour settings
in upstream_preferences. A legacy row still means daily Git checks without AI.
The upstream_daily operation accepts enabled with hours or a separate AI toggle
for an already enabled watch. The first idle tick claims the due slot before any
network call. Only one slot runs after downtime. Git fetch pins a unique ref and
records the original tip separately from FETCH_HEAD. No system timer wakes a closed app.

Agent review requires an explicit opt-in and background selection. Clearing the
selection or switching off the timer clears the opt-in. A scheduled comparison can
wake a fresh read-only DesktopServer turn with an empty tool list. Enabling analysis
just after a scheduled check can review that result without another fetch. Manual
checks alone do not send a patch to a second provider. Use only a verified ancestor
range from the original, up to 30 subjects and 192,000 UTF-8 patch bytes, reduced for small contexts. Mark limited
coverage. Keep local hunks, comments and other sessions out of the model input.
The response is advisory plain text on the original card. Compare the card version,
decisions, watch and model binding again before recording. Never change approval,
check results or permissions from the answer. Skip completed reports. A failed
review leaves the comparison intact and may retry on a subsequent due check.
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

Stage A implements [owner intake and preservation](superpowers/specs/2026-12-26-autonomous-evolution-design.md#observation). The existing Changes dialog offers **На разбор**. It works without a model. Choose the active project's queue or the unassigned queue. Terminal commands use the same local controller, as documented in [the reference](fork-reference.md). Neither selection grants a background model. Priority is a queue flag only.

A connected chat can request **Разбери потом: проверить сохранение черновика**. Its selected provider sees that ordinary chat turn. The owner tool uses the explicit instruction line from the accepted message, never a model-supplied replacement. One accepted event and line position produce one local request ID across model changes. Only a single immediate offer in the expected format can supply a missing subject. An ambiguous explicit confirmation is parked for clarification. Embedded quotes and non-owner events do not grant the tool authority. An explicit instruction on each line creates separate numbered outcomes. Queued instructions wait for their own turn. The daemon delivers the local receipt without a second model call or a memory reflection request. The private desktop projects the original request ID on history replay for the owner's bookmark. A removed chat cannot be recreated from a note.

The installation keeps local/notes.sqlite3 and local/note-receipts.sqlite3 outside source control. The first stores project-scoped content, links and action history. The second keeps installation identity, opaque request and project bindings, integrity checks, sequence numbers and outcomes. These files are local data protected by the same OS account. They do not provide isolation against code already running with that account's privileges.

Creation commits intent, data and confirmation separately. Only confirmed matching rows are visible. Startup reconciles incomplete writes, reports confirmed losses by number in the affected project and leaves an intent without data for explicit redelivery. A conflicting repeat cannot overwrite a note. Versioned mutations use one transaction across both files in rollback journal mode. Deletion removes the note, links, history and content fingerprints and retains a tombstone against replay. Deleting a note leaves the original conversation untouched. A missing receipt file cannot reset an existing queue. Unavailable storage leaves ordinary chat usable.

Owners can append, prioritize, defer, suppress, cancel or delete through the authenticated transport. A disconnection never triggers automatic replay. Manual retries in the same client retain uncertain request IDs. After restarting a client, consult the queue before entering a new request. No historical logs are imported and no work is sent to background routes at this stage.
