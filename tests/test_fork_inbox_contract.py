import asyncio
from contextlib import contextmanager, nullcontext
import ctypes
import errno
import json
import re
import sys

import pytest

from emrg import session as session_module, sessions_index
from emrg.fork.turn_receipts import receipt_scope
from emrg.server import inbox
from tests.test_fork_native import desktop
from tests.test_fork_persona_context import event
from tests.test_fork_team_review import completed, stand, submit
from tests.test_fork_turn_integrity import connection, forbid_network, receipt, reopen


@contextmanager
def deny_windows_replace(path):
    if sys.platform != "win32":
        pytest.skip("Windows file sharing semantics")
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    extended = "\\\\?\\" + str(path.resolve())
    with open(extended, "ab"):
        pass
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = create(extended, 0x80000000, 1, None, 3, 128, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        assert close(handle)


async def ping(ui):
    ui.incoming.put_nowait({"type": "ping"})
    await ui.wait_frame(lambda frame: "uptime_seconds" in frame)


async def watch(ui, session):
    ui.incoming.put_nowait(dict(type="resume_session", session_id=session.session_id,
                                 cwd=str(session.cwd)))
    assert not (await ui.wait_frame(type="resume_result")).get("error")


def saves_no_space(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "synthetic failure", "synthetic/private/path")


def last_prompt(request):
    body = json.loads(request.content)
    return re.findall(r"\bINBOX_[A-Z]+\b", json.dumps(body["messages"]))[-1]


@pytest.mark.parametrize("same_chat, fault", [
    (False, "lock"), (True, "lock"), (False, "disk-full"),
])
def test_recall_write_failure_does_not_interrupt_admitted_tasks(
        desktop, monkeypatch, tmp_path, caplog, same_chat, fault):
    assert desktop.runtime.root.resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index.sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def respond(request):
        calls.append(last_prompt(request))
        if calls[-1] == "INBOX_ACTIVE":
            entered.set()
            await release.wait()
        return event("synthetic answer")

    active, _ = stand(desktop, monkeypatch, respond)
    target = active if same_chat else desktop._get_or_create_session("recall-target", active.cwd)
    target.append_input_history("INBOX_PREVIOUS")
    scope = receipt_scope(target.dir_path.resolve())

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as observer:
            try:
                submit(ui, active, "active", "INBOX_ACTIVE", tools=[])
                await asyncio.wait_for(entered.wait(), 2)
                if not same_chat:
                    await watch(observer, active)
                before = target.read_input_history()
                with monkeypatch.context() as patch:
                    if fault == "disk-full":
                        patch.setattr(session_module, "_replace_input_history", saves_no_space)
                    hold = (deny_windows_replace(target._input_history_path()) if fault == "lock"
                            else nullcontext())
                    with hold:
                        submit(ui, target, "affected", "INBOX_AFFECTED", tools=[])
                        await ping(ui)
                        assert not any(f.get("error") for f in ui.frames)
                        assert desktop._session_busy.get(active.session_id)
                        if same_chat:
                            assert desktop._turn_receipts.outcome(scope, "affected") == "in_progress"
                            assert any(row["request_id"] == "affected"
                                       for row in desktop._inbox_queue(target))
                        else:
                            assert await completed(ui, target, "affected") == "synthetic answer"
                assert target.read_input_history() == before
                release.set()
                await completed(ui if same_chat else observer, active, "active")
                assert desktop._turn_receipts.outcome(scope, "affected") == "completed"
                submit(ui, target, "affected", "INBOX_RETRY", tools=[])
                await receipt(ui, "affected", "completed")
                submit(ui, target, "healthy", "INBOX_HEALTHY", tools=[])
                assert await completed(ui, target, "healthy") == "synthetic answer"
                assert [row["text"] for row in target.read_input_history()] == [
                    *[row["text"] for row in before], "INBOX_HEALTHY",
                ]
                assert not desktop._turn_receipts.live
            finally:
                release.set()

    asyncio.run(exercise())
    assert calls == ["INBOX_ACTIVE", "INBOX_AFFECTED", "INBOX_HEALTHY"]
    assert "input recall" in caplog.text
    assert "INBOX_AFFECTED" not in caplog.text
    assert "synthetic/private/path" not in caplog.text
    assert str(target.dir_path) not in caplog.text


@pytest.mark.parametrize("same_chat, fault", [
    (False, "lock"), (True, "lock"), (True, "disk-full"), (True, "after-append"),
])
def test_inbox_write_failure_has_one_scoped_terminal_and_keeps_other_work(
        desktop, monkeypatch, tmp_path, caplog, same_chat, fault):
    assert desktop.runtime.root.resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index.sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def respond(request):
        calls.append(last_prompt(request))
        if calls[-1] == "INBOX_ACTIVE":
            entered.set()
            await release.wait()
        return event("synthetic answer")

    active, _ = stand(desktop, monkeypatch, respond)
    target = active if same_chat else desktop._get_or_create_session("inbox-target", active.cwd)
    target.append_message(dict(type="message", role="user", content="earlier synthetic conversation"))
    target.append_input_history("INBOX_PREVIOUS")
    path = inbox.inbox_path(target.dir_path)
    scope = receipt_scope(target.dir_path.resolve())

    def rejected_frames(ui):
        return [f for f in ui.frames if f.get("request_id") == "rejected"
                and (f.get("done") or f.get("error"))]

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as observer:
            try:
                submit(ui, active, "active", "INBOX_ACTIVE", tools=[])
                await asyncio.wait_for(entered.wait(), 2)
                submit(ui, active, "queued", "INBOX_QUEUED", tools=["read"])
                await ui.wait_frame(lambda f: any(row["request_id"] == "queued"
                                                  for row in f.get("queue", [])), type="inbox")
                await watch(observer, target)
                before = target.read_input_history()
                with monkeypatch.context() as patch:
                    if fault == "disk-full":
                        patch.setattr(inbox, "atomic_write_bytes", saves_no_space)
                    if fault == "after-append":
                        patch.setattr(inbox, "mark_all_touched", saves_no_space)
                    hold = (deny_windows_replace(path) if fault == "lock"
                            else nullcontext())
                    with hold:
                        submit(ui, target, "rejected", "INBOX_REJECTED", tools=[])
                        await ping(ui)
                frame, = rejected_frames(ui)
                assert frame["type"] == "task_rejected" and frame["done"] is True
                assert frame["session_id"] == target.session_id
                assert frame["request_outcome"] == "interrupted"
                assert "Не удалось сохранить запрос в очереди" in frame["error"]
                assert "synthetic/private/path" not in frame["error"] and str(path) not in frame["error"]
                assert desktop._turn_receipts.outcome(scope, "rejected") == "interrupted"
                assert (scope, "rejected") not in desktop._turn_receipts.live
                assert desktop._session_busy.get(active.session_id)
                assert target.read_input_history() == before
                assert not any(row["request_id"] == "rejected" for row in desktop._inbox_queue(target))
                assert any(row["request_id"] == "rejected" for row in inbox.read_rows(path)) == (
                    fault == "after-append"
                )
                submit(ui, target, "rejected", "INBOX_RETRY", tools=[])
                await receipt(ui, "rejected", "interrupted")
                await ping(observer)
                assert len(rejected_frames(ui)) == 2 and not rejected_frames(observer)
                assert not any(f.get("type") == "turn_end" for f in ui.frames)
                if not same_chat:
                    await watch(observer, active)
                release.set()
                await completed(ui if same_chat else observer, active, "queued")
                submit(ui, target, "healthy", "INBOX_HEALTHY", tools=[])
                assert await completed(ui, target, "healthy") == "synthetic answer"
                assert target.read_input_history()[-1]["text"] == "INBOX_HEALTHY"
                assert not desktop._turn_receipts.live
                assert len(rejected_frames(ui)) == 2 and not rejected_frames(observer)
            finally:
                release.set()

        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, target, "rejected", "INBOX_RETRY", tools=[])
            await receipt(ui, "rejected", "interrupted")
            submit(ui, target, "restart", "INBOX_RESTART", tools=[])
            assert await completed(ui, target, "restart") == "synthetic answer"

    asyncio.run(exercise())
    assert calls == ["INBOX_ACTIVE", "INBOX_QUEUED", "INBOX_HEALTHY", "INBOX_RESTART"]
    assert "INBOX_REJECTED" not in caplog.text
    assert "synthetic/private/path" not in caplog.text
    assert str(path) not in caplog.text
