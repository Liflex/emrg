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
def deny_windows_replace(path, *, share=1):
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
    # GENERIC_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = create(extended, 0x80000000, share, None, 3, 128, None)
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


def test_host_wake_uses_one_inbox_write(desktop, monkeypatch):
    session = desktop._get_or_create_session("atomic-wake", desktop.runtime.repo)
    path = inbox.inbox_path(session.dir_path)
    inbox.append_row(path, dict(request_id="earlier", prompt="synthetic", touched=False))
    commits = []
    write = inbox.atomic_write_bytes

    def observe(data, target, **kwargs):
        if target == path:
            commits.append(data)
        return write(data, target, **kwargs)

    monkeypatch.setattr(inbox, "atomic_write_bytes", observe)
    offer = desktop._inbox_offer(session, request_id="later", prompt="synthetic",
                                 **desktop._inbox_row_addresses(session), host_input=True, wake=True)
    assert offer["row"]["request_id"] == "earlier"
    assert len(commits) == 1
    assert [(row["request_id"], row["touched"]) for row in inbox.read_rows(path)] == [
        ("earlier", True), ("later", True),
    ]


def test_inbox_view_hides_rows_after_delivery_even_when_removal_failed(desktop):
    session = desktop._get_or_create_session("already-delivered", desktop.runtime.repo)
    scope = receipt_scope(session.dir_path.resolve())
    path = inbox.inbox_path(session.dir_path)
    assert desktop._turn_receipts.reserve(scope, "delivered") is None
    assert inbox.append_row(path, dict(request_id="delivered", prompt="synthetic", touched=True))
    assert [row["request_id"] for row in desktop._inbox_queue(session)] == ["delivered"]
    assert desktop._turn_receipts.claim_delivery(scope, "delivered")
    assert desktop._inbox_queue(session) == []
    desktop._turn_receipts.finish(scope, ("delivered",), "completed")
    assert desktop._inbox_queue(session) == []
    assert [row["request_id"] for row in inbox.read_rows(path)] == ["delivered"]


@pytest.mark.parametrize("same_chat, fault", [
    (False, "lock"), (True, "lock"), (False, "disk-full"),
    (False, "torn-utf8"), (True, "torn-utf8"),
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
                await watch(observer, active if same_chat else target)
                before = target.read_input_history()
                recall_path = target._input_history_path()
                valid_recall = recall_path.read_bytes()
                broken_recall = valid_recall + b"\xe2\x82"
                if fault == "torn-utf8":
                    recall_path.write_bytes(broken_recall)
                with monkeypatch.context() as patch:
                    if fault == "disk-full":
                        patch.setattr(session_module, "_replace_input_history", saves_no_space)
                    hold = (deny_windows_replace(recall_path, share=0) if fault == "lock"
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
                        if fault in ("torn-utf8", "lock"):
                            ui.incoming.put_nowait(dict(type="list_input_history", session_id=target.session_id,
                                                        cwd=str(target.cwd)))
                            assert await ui.wait_frame(type="input_history") == {
                                "type": "input_history", "session_id": target.session_id,
                                "error": "Could not read input recall",
                            }
                            await ping(ui)
                            await ping(observer)
                            assert not any(f.get("type") == "input_history" for f in observer.frames)
                if fault == "torn-utf8":
                    assert recall_path.read_bytes() == broken_recall
                    recall_path.write_bytes(valid_recall)
                else:
                    assert recall_path.read_bytes() == valid_recall
                assert target.read_input_history() == before
                if not same_chat:
                    await watch(observer, active)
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
                ui.incoming.put_nowait(dict(type="list_input_history", session_id=target.session_id,
                                            cwd=str(target.cwd)))
                listed = await ui.wait_frame(type="input_history")
                assert listed["entries"][-1]["text"] == "INBOX_HEALTHY"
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
    (False, "lock"), (True, "lock"), (True, "disk-full"),
    (False, "after-append"), (True, "after-append"),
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
                        append = inbox.append_row

                        def legacy_write(target, row, **_kwargs):
                            append(target, row)
                            saves_no_space()

                        patch.setattr(inbox, "append_row", legacy_write)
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
                await ping(ui)
                await ping(observer)
                assert not any(f.get("dropped") for f in ui.frames + observer.frames)
                assert not any(row["request_id"] == "rejected" for row in inbox.read_rows(path))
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
            await ping(ui)
            assert not any(f.get("dropped") for f in ui.frames)

    asyncio.run(exercise())
    assert calls == ["INBOX_ACTIVE", "INBOX_QUEUED", "INBOX_HEALTHY", "INBOX_RESTART"]
    assert "INBOX_REJECTED" not in caplog.text
    assert "synthetic/private/path" not in caplog.text
    assert str(path) not in caplog.text


@pytest.mark.parametrize("cancel", [False, True])
def test_reopened_inbox_discards_legacy_rejection_without_counting_it(
        desktop, monkeypatch, cancel):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        calls.append(last_prompt(request))
        if calls[-1] == "INBOX_ACTIVE":
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)
    path = inbox.inbox_path(session.dir_path)
    scope = receipt_scope(session.dir_path.resolve())
    assert desktop._turn_receipts.reserve(scope, "legacy-rejected") is None
    assert inbox.append_row(path, dict(request_id="legacy-rejected", prompt="INBOX_REJECTED",
                                      touched=False))
    desktop._turn_receipts.finish(scope, ("legacy-rejected",), "interrupted")

    async def exercise():
        async with reopen(desktop, monkeypatch) as server:
            async with connection(server) as ui, connection(server) as observer:
                try:
                    await watch(observer, session)
                    submit(ui, session, "active", "INBOX_ACTIVE", tools=[])
                    await asyncio.wait_for(entered.wait(), 2)
                    if cancel:
                        submit(ui, session, "waiting", "INBOX_WAITING", tools=["read"])
                        await observer.wait_frame(lambda f: bool(f.get("queue")), type="inbox")
                        ui.incoming.put_nowait(dict(type="cancel", session_id=session.session_id))
                        await ui.wait_frame(type="turn_end", session_id=session.session_id)
                        for socket in (ui, observer):
                            dropped = await socket.wait_frame(lambda f: "dropped" in f, type="inbox")
                            assert dropped["dropped"] == 1 and dropped["queue"] == []
                    else:
                        release.set()
                        assert await completed(ui, session, "active") == "synthetic answer"
                        await ping(ui)
                        await ping(observer)
                        assert not any(f.get("dropped") for f in ui.frames + observer.frames)
                    assert inbox.read_rows(path) == []
                    submit(ui, session, "legacy-rejected", "INBOX_RETRY", tools=[])
                    await receipt(ui, "legacy-rejected", "interrupted")
                    submit(ui, session, "healthy", "INBOX_HEALTHY", tools=[])
                    assert await completed(ui, session, "healthy") == "synthetic answer"
                finally:
                    release.set()

    asyncio.run(exercise())
    assert calls == ["INBOX_ACTIVE", "INBOX_HEALTHY"]
