import asyncio
import builtins
from contextlib import contextmanager
from datetime import datetime
import os
from types import SimpleNamespace

import pytest

import emrg.session as session_module
from emrg.fork.turn_receipts import receipt_scope
from emrg.server import inbox
from tests.test_fork_native import Sink, desktop
from tests.test_fork_turn_integrity import forbid_network, reopen


@contextmanager
def deny_archive_writes(path):
    """Keep the Windows file readable while denying write and delete sharing."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    open_file.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = open_file(str(path), 0x80000000, 1, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        assert path.read_bytes()
        with pytest.raises(PermissionError):
            with path.open("ab"):
                pass
        yield
    finally:
        assert kernel.CloseHandle(handle)


@contextmanager
def fail_archive_write(monkeypatch, path):
    """Let the archive open normally and fail only when writing its marker."""
    original_open = builtins.open
    archive_path = session_module._daily_archive_io_path(path)
    writes = []

    def deny_write(line):
        writes.append(line)
        raise OSError("SYNTHETIC_STORAGE_DETAIL")

    @contextmanager
    def failed_writer(file):
        with file:
            yield SimpleNamespace(write=deny_write)

    def open_file(file, mode="r", *args, **kwargs):
        opened = original_open(file, mode, *args, **kwargs)
        return failed_writer(opened) if file == archive_path and mode == "a" else opened

    with monkeypatch.context() as scoped:
        scoped.setattr(builtins, "open", open_file)
        yield
        assert len(writes) == 1


@pytest.mark.parametrize("failure", [
    pytest.param("lock", marks=pytest.mark.skipif(os.name != "nt", reason="Windows write sharing")),
    "write",
])
def test_clear_reports_archive_failure_preserves_state_and_can_retry(
    desktop, monkeypatch, tmp_path, caplog, failure,
):
    class FixedClock(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 12, 29, 4)

    monkeypatch.setattr(session_module, "datetime", FixedClock)
    session = desktop._get_or_create_session("clear-chat", desktop.runtime.repo)
    assert session.dir_path.resolve().is_relative_to(tmp_path.resolve())
    old_message = "Синтетическое старое сообщение"
    session.append_message(dict(type="message", role="user", content=old_message,
                                timestamp="2026-12-29T03:59:00"))
    archive = session._daily_history_path()
    inbox_file = inbox.inbox_path(session.dir_path)
    assert inbox.append_row(inbox_file, dict(request_id="waiting", prompt="synthetic waiting"))
    scope = receipt_scope(session.dir_path.resolve())
    assert desktop._turn_receipts.reserve(scope, "waiting") is None

    def session_files():
        return {path.relative_to(session.dir_path): path.read_bytes()
                for path in session.dir_path.rglob("*") if path.is_file()}

    before = session_files()
    requester, subscriber = Sink(), Sink()
    desktop._session_subscribers[session.session_id] = {subscriber: str(session.cwd)}
    clear = dict(type="clear_session", session_id=session.session_id, cwd=str(session.cwd))

    async def exercise():
        failure_context = (deny_archive_writes(archive) if failure == "lock"
                           else fail_archive_write(monkeypatch, archive))
        with failure_context:
            await desktop._process_message(clear, requester)
            assert requester.frames == [{
                "type": "clear_result",
                "session_id": session.session_id,
                "ok": False,
                "error": "Could not update the session archive. Try clearing again.",
            }]
            assert session_files() == before
            assert subscriber.frames == []
            assert "SYNTHETIC_STORAGE_DETAIL" not in caplog.text
            assert desktop._turn_receipts.outcome(scope, "waiting") == "in_progress"
            assert desktop._turn_receipts.can_deliver(scope, "waiting")
            current = session_module.Session.load(session.session_id, session.cwd)
            assert old_message in repr(current.read_transcript())
            assert old_message in repr(current.get_messages_for_llm())

        await desktop._process_message(clear, requester)
        assert requester.frames[-1] == {
            "type": "clear_result", "session_id": session.session_id, "ok": True,
        }
        assert subscriber.frames == [{
            "type": "inbox", "session_id": session.session_id, "queue": [], "dropped": 1,
        }]
        assert not inbox_file.exists()
        assert desktop._turn_receipts.outcome(scope, "waiting") == "cancelled"

        async with reopen(desktop, monkeypatch) as restarted:
            reopened = restarted._get_or_create_session(session.session_id, session.cwd)
            reopened.append_message(dict(type="message", role="user", content="synthetic new",
                                         timestamp="2026-12-29T04:01:00"))
            for history in (reopened.read_transcript(), reopened.get_messages_for_llm()):
                assert "synthetic new" in repr(history)
                assert old_message not in repr(history)
            assert restarted._turn_receipts.outcome(scope, "waiting") == "cancelled"

    asyncio.run(exercise())
