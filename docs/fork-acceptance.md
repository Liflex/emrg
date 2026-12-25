# Acceptance / Приёмка

Use a fresh Windows 11 account or a private temporary directory and a temporary Desktop.
Never load a real profile into a test installation. From the repository run

```powershell
uv sync --frozen
npm.cmd --prefix emrg/gui ci
npm.cmd --prefix emrg/gui/renderer ci
npm.cmd --prefix emrg/gui/renderer run typecheck
npm.cmd --prefix emrg/gui/renderer run build
uv run --no-sync pytest -q tests -k fork --ignore=tests/fixtures
npm.cmd --prefix emrg/gui/renderer test -- ChangesPanel ProvidersPanel ModulesPanel
node --test emrg/gui/test/fork-client.test.js emrg/gui/test/fork-start.test.js
```

1. Use a disposable Git clone for source mode. Run Enable-Source.ps1 with a temporary profile and Desktop before building any renderer. Confirm the application loads without renderer/dist. Verify a new branch in the same folder after approval and rollback. For prepared mode, follow [Windows preparation](windows-fork.md) with a new root whose name contains
   spaces and Cyrillic. Pass `-Desktop $root` to the shortcut script. Launch twice.
   Confirm one original EMRG window with the navigation rail and composer. Open the queue via ⇄.
   Check the editor, file attachment, project read and terminal from the session context menu.
   During a turn request a source reload. Check the last delta, live terminal hold, restored
   tabs and another successful turn after closing the terminal.
2. Configure two models on a loopback OpenAI-compatible simulator. Leave the key blank.
   Choose a chat model and a different improvement model. Enable the version panel.
   Write a draft, close the window and reopen. Check both choices and the draft.
3. Return two distinct content chunks and a final stop. Check that the entire reply
   remains visible. Ask for a change to one sample documentation file. Return JSON
   containing a summary and complete replacement text under files. Inspect the diff.
4. Send another slow message. Accept the proposal before the reply finishes.
   Check the waiting state, both complete messages and a new generation. Roll back.
   The generation advances again and both messages remain.
5. Exercise cancellation, retry after failure, simultaneous clients and an interrupted
   upgrade separately. Inspect the current generation, pending queue and previous reference.
   A partial run never establishes full recovery. Repeat provider checks separately
   with a live account only after owner consent.

Результаты для имитатора не подтверждают работу с реальным провайдером.
Проверяйте отдельно восстановление после аварии, принятие условия, конфликт обновлений
и отсутствие внешней передачи. Не сохраняйте в Git журналы, ключи и историю чатов.

## Conversation checks

Use a synthetic tool-capable provider. Ask for a scoped delegation preference and a
source proposal in chat. Check the rule in Providers, a cross-provider call only to
an enabled recipient, and a pending diff in Changes while the working copy stays
clean. Disable the recipient and confirm a later turn cannot select it. Verify a
scheduled run receives neither the rule nor the project chat memory. Interrupt the
test bridge and verify the next call reconnects without replaying decisions. Test
a generation change with the panel closed and check that outdated writes fail.

## Review queue regressions

Run tests/test_fork_review_flow.py, tests/test_fork_imports.py and the ChangesPanel
and ModulesPanel renderer tests. In a disposable source installation draft a comment,
enable the version panel, return to the same revision and recheck without a model.
Confirm that the text survives, the diff is unchanged and no update is applied.
Accept during a synthetic stream and disable the module while waiting. The response
must finish. A fresh decision must be required before the new code can run.

## Live window rehearsal

Use an isolated source profile. Write a chat draft and a review comment, open an
unsaved file and switch to a commit with a visible CSS or TSX change. Check the
same Electron process, restored tabs, untouched files and full drafts. Change the
preload and confirm automatic relaunch. Invalid renderer code must leave the
working window intact. A provider edit must postpone the refresh until saved or reset.

## Upstream review rehearsal

Use synthetic profiles and a disposable Git clone. Check manual and opted-in
daily comparisons, unchanged tips, failed fetches, expiry after another decision,
direct imports of excluded paths and rejection of unverified core changes.
Compare the adapted Git tree with an independently merged tree. Verify the
active checkout, chats and modules stay unchanged. For editor changes check
a clean refresh, unsaved text, delayed reads and two origins with the same path.
Run the original scheduled-message tests separately from the isolated desktop tests.
