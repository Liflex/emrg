import asyncio
import builtins
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import json
import os
from types import SimpleNamespace

import pytest

import emrg.session as session_module
from emrg.fork.state import bind, open_state
from emrg.fork.turn_receipts import receipt_scope
from emrg.server import inbox
from emrg.sessions_index import sessions_index_path
from tests.test_fork_native import Sink, desktop
from tests.test_fork_turn_integrity import forbid_network, reopen


@contextmanager
def deny_file_writes(path):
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
def fail_archive_write(monkeypatch, path, *, failure):
    """Let the archive open normally and fail only when writing its marker."""
    original_open = builtins.open
    archive_path = session_module._daily_archive_io_path(path)
    writes = []

    @contextmanager
    def failed_writer(file):
        def deny_write(line):
            writes.append(line)
            if failure == "partial":
                # Persist an incomplete JSON record before reporting the failure.
                file.write(line[:len(line) // 2])
                file.flush()
            elif failure == "complete":
                file.write(line)
                file.flush()
            raise OSError("SYNTHETIC_STORAGE_DETAIL")

        with file:
            yield SimpleNamespace(write=deny_write, seek=file.seek, read=file.read)

    def open_file(file, mode="r", *args, **kwargs):
        opened = original_open(file, mode, *args, **kwargs)
        return failed_writer(opened) if file == archive_path and mode.startswith("a") else opened

    with monkeypatch.context() as scoped:
        scoped.setattr(session_module, "open", open_file, raising=False)
        yield
        assert len(writes) == 1


@pytest.mark.parametrize("failure", [
    pytest.param("lock", marks=pytest.mark.skipif(os.name != "nt", reason="Windows write sharing")),
    "write",
    "partial",
    "complete",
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
        failure_context = (deny_file_writes(archive) if failure == "lock" else
                           fail_archive_write(monkeypatch, archive, failure=failure))
        with failure_context:
            await desktop._process_message(clear, requester)
            assert requester.frames == [{
                "type": "clear_result",
                "session_id": session.session_id,
                "ok": False,
                "error": "Could not update the session archive. Try clearing again.",
            }]
            actual = session_files()
            if failure == "partial":
                key = archive.relative_to(session.dir_path)
                partial_tail = actual[key][len(before[key]):]
                assert partial_tail.startswith(b"{")
                with pytest.raises(json.JSONDecodeError):
                    json.loads(partial_tail)
                assert actual[key] == before[key] + partial_tail
                actual[key] = before[key]
            assert actual == before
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


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("locked", ["live", "meta", "queue", "checkpoint", "archive"])
def test_clear_rolls_back_windows_file_conflicts(desktop, monkeypatch, tmp_path, caplog, locked):
    class Clock(datetime):
        instant = datetime(2026, 12, 29, 4)

        @classmethod
        def now(cls):
            cls.instant += timedelta(seconds=1)
            return cls.instant

    monkeypatch.setattr(session_module, "datetime", Clock)
    session = desktop._get_or_create_session("rollback", desktop.runtime.repo)
    evidence = tmp_path.resolve()
    assert desktop.runtime.root.resolve().is_relative_to(evidence)
    assert sessions_index_path().resolve().is_relative_to(evidence)
    assert session.dir_path.resolve().is_relative_to(evidence)
    session.set_sandbox("read-only")
    session.append_message(dict(type="message", role="user", content="synthetic archived"))
    session.append_message(dict(type="message", role="user", content="synthetic live"))
    if locked == "meta":
        # A previous rewrite can already be ahead of meta.json. Restoring its
        # live bytes under a new file identity must preserve its recovered count.
        with deny_file_writes(session._meta_path):
            with pytest.raises(session_module.SessionMetadataError, match="cannot save session metadata"):
                session.compact("synthetic summary", keep_recent=1)
        assert json.loads(session._meta_path.read_bytes())["compact_count"] == 0
    else:
        session.compact("synthetic summary", keep_recent=1)
    paths = {
        "live": session._history_path,
        "meta": session._meta_path,
        "archive": session._daily_history_path(),
        "queue": inbox.inbox_path(session.dir_path),
        "checkpoint": session.dir_path / "history-checkpoint.json",
    }
    assert all(session_module._windows_path_units(path) < 260 for path in paths.values())
    old_checkpoint = paths["checkpoint"].read_bytes()
    if locked == "queue":
        with paths["archive"].open("ab") as stream:
            stream.write(b'{"synthetic":"unterminated')
    assert inbox.append_row(paths["queue"], dict(request_id="waiting", prompt="synthetic queued"))
    scope = receipt_scope(session.dir_path.resolve())
    assert desktop._turn_receipts.reserve(scope, "waiting") is None
    before = {name: path.read_bytes() for name, path in paths.items() if name != "checkpoint"}
    expected_transcript = session.read_transcript()
    assert "synthetic archived" in repr(expected_transcript)
    expected_context = session.get_messages_for_llm()
    requester, subscriber = Sink(), Sink()
    desktop._session_subscribers[session.session_id] = {subscriber: str(session.cwd)}
    clear = dict(type="clear_session", session_id=session.session_id, cwd=str(session.cwd))

    async def exercise():
        with deny_file_writes(paths[locked]):
            await desktop._process_message(clear, requester)
        expected_error = (
            "Could not update the session archive. Try clearing again." if locked == "archive"
            else "Could not finish clearing the session. Reopen the session and try again."
        )
        assert requester.frames == [{"type": "clear_result", "session_id": session.session_id,
                                     "ok": False, "error": expected_error}]
        assert subscriber.frames == []
        assert str(session.dir_path) not in caplog.text
        assert {name: paths[name].read_bytes() for name in before} == before
        if locked != "queue":
            assert paths["checkpoint"].read_bytes() == old_checkpoint
        assert desktop._turn_receipts.outcome(scope, "waiting") == "in_progress"
        assert desktop._turn_receipts.can_deliver(scope, "waiting")
        restored = session_module.Session.load(session.session_id, session.cwd)
        assert (restored.message_count, restored.compact_count, restored.sandbox) == (1, 1, "read-only")
        assert restored.read_transcript() == expected_transcript
        assert restored.get_messages_for_llm() == expected_context

        await desktop._process_message(clear, requester)
        assert requester.frames[-1] == {
            "type": "clear_result", "session_id": session.session_id, "ok": True,
        }
        assert subscriber.frames == [
            {"type": "inbox", "session_id": session.session_id, "queue": [], "dropped": 1},
        ]
        assert not paths["queue"].exists()
        assert desktop._turn_receipts.outcome(scope, "waiting") == "cancelled"
        assert paths["archive"].read_bytes().startswith(before["archive"])

        async with reopen(desktop, monkeypatch) as restarted:
            restored = restarted._get_or_create_session(session.session_id, session.cwd)
            assert (restored.message_count, restored.compact_count, restored.sandbox) == (0, 1, "read-only")
            restored.append_message(dict(type="message", role="user", content="synthetic new"))
            assert [row["content"] for row in restored.read_transcript() if row.get("role") == "user"] == [
                "synthetic new",
            ]
            assert "synthetic live" not in repr(restored.get_messages_for_llm())
            assert restarted._turn_receipts.outcome(scope, "waiting") == "cancelled"

    asyncio.run(exercise())


@pytest.mark.parametrize("published", [False, True], ids=["before-live", "after-live"])
def test_clear_interruption_can_recover_the_published_counters(desktop, monkeypatch, tmp_path, published):
    class ProcessInterrupted(BaseException):
        pass

    session = desktop._get_or_create_session("clear-interrupted", desktop.runtime.repo)
    assert session.dir_path.resolve().is_relative_to(tmp_path.resolve())
    session.set_sandbox("read-only")
    session.append_message(dict(type="message", role="user", content="synthetic first"))
    session.append_message(dict(type="message", role="user", content="synthetic second"))
    session.compact("synthetic summary", keep_recent=1)
    publish = session_module._publish_session_file

    def interrupt(staged, path, *args):
        if path != session._history_path or published:
            publish(staged, path, *args)
        if path == session._history_path:
            raise ProcessInterrupted

    with monkeypatch.context() as patch:
        patch.setattr(session_module, "_publish_session_file", interrupt)
        with pytest.raises(ProcessInterrupted):
            session.clear()
    assert json.loads(session._meta_path.read_bytes())["message_count"] == 0

    reopened = session_module.Session.load(session.session_id, session.cwd)
    expected_count = 0 if published else 1
    assert (reopened.message_count, reopened.compact_count, reopened.sandbox) == (expected_count, 1, "read-only")
    if published:
        assert [row["content"] for row in reopened.read_transcript()] == ["[Session cleared]"]
    else:
        assert "synthetic second" in repr(reopened.get_messages_for_llm())
    reopened.append_message(dict(type="message", role="user", content="synthetic after reopen"))
    assert session_module.Session.load(session.session_id, session.cwd).message_count == expected_count + 1


def test_clear_rollback_keeps_an_intervening_archive_append(desktop, monkeypatch, tmp_path, caplog):
    session = desktop._get_or_create_session("clear-new-tail", desktop.runtime.repo)
    assert session.dir_path.resolve().is_relative_to(tmp_path.resolve())
    session.append_message(dict(type="message", role="user", content="synthetic old"))
    queue = inbox.inbox_path(session.dir_path)
    assert inbox.append_row(queue, dict(request_id="waiting", prompt="synthetic queued"))
    archive = session._daily_history_path()
    old_archive = archive.read_bytes()
    old_live = session._history_path.read_bytes()
    appended = b'{"type":"fixture","content":"synthetic new tail"}\n'
    unlink = type(queue).unlink

    def deny_queue_removal(path, *args, **kwargs):
        if path == queue:
            with archive.open("ab") as stream:
                stream.write(appended)
            raise PermissionError("SYNTHETIC_STORAGE_DETAIL")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(queue), "unlink", deny_queue_removal)
        with pytest.raises(session_module.ClearHistoryError, match="Could not finish clearing"):
            session.clear()

    assert session._history_path.read_bytes() == old_live
    assert queue.exists()
    current_archive = archive.read_bytes()
    assert current_archive.startswith(old_archive)
    assert current_archive.endswith(appended)
    assert "could not remove the archive marker" in caplog.text
    assert "SYNTHETIC_STORAGE_DETAIL" not in caplog.text


@pytest.mark.parametrize("tail", [
    b"",
    b'{"timestamp":"2026-12-29T04:00:00"',
    b'{"content":"\xf0\x9f',
    b'{"timestamp":"2026-12-29T04:00:00","content":"old-unterminated"}',
    b'{"timestamp":"2026-12-29T04:00:00","content":"old-cr"}\r',
], ids=["newline", "incomplete", "invalid-utf8", "complete-no-newline", "lone-cr"])
@pytest.mark.parametrize("long", [
    False, pytest.param(True, marks=pytest.mark.skipif(os.name != "nt", reason="Win32 paths")),
], ids=["ordinary", "long-unicode"])
def test_clear_cutoff_survives_torn_archive_rewind_and_recompact(tmp_path, monkeypatch, tail, long):
    class Clock(datetime):
        instant = datetime(2026, 12, 29, 4)

        @classmethod
        def now(cls):
            return cls.instant

    monkeypatch.setattr(session_module, "datetime", Clock)
    root = tmp_path / "install"
    runtime = root / "local"
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("EMRG_FORK_HOME", str(runtime))
    assert runtime.resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    with closing(open_state(root, "local")) as db:
        bind(db, "fixture", project)

    sid = "clear"
    if long:
        path = runtime / "projects/fixture/.emrg/sessions" / "clear\U0001f331" / "history/history_261229.jsonl"
        used = len(str(path).encode("utf-16-le")) // 2
        assert used < 268, "use a short pytest --basetemp"
        sid += "\U0001f331" + "x" * (268 - used)
    session = session_module.Session.create_with_id(sid, project)
    assert session.dir_path.is_relative_to(runtime)
    archive = session_module._daily_archive_io_path(session._daily_history_path())
    if long:
        assert str(archive).startswith("\\\\?\\")

    def say(content):
        Clock.instant += timedelta(seconds=1)
        session.append_message(dict(type="message", role="user", content=content))

    say("old-visible")
    say("old-live")
    session.compact("old-summary", keep_recent=1)
    assert "old-visible" in repr(session.read_transcript())
    old_turns = [line for line in archive.read_bytes().splitlines(keepends=True)
                 if b'"type": "message"' in line]
    assert len(old_turns) == 2
    with archive.open("ab") as stream:
        stream.write(tail)
    old_bytes = archive.read_bytes()

    Clock.instant += timedelta(seconds=1)
    session.clear()
    assert archive.read_bytes().startswith(old_bytes)

    session = session_module.Session.load(sid, project)
    say("новая реплика 🌱")
    # Keep both a legacy lone-CR row and a complete row without its terminator.
    # The next normal append must keep both visible, and rewinding must keep their bytes.
    archived_rows = []
    for content, ending in (("архивная реплика 🌱", b"\r"), ("запись без перевода строки", b"")):
        Clock.instant += timedelta(seconds=1)
        row = dict(type="message", role="user", content=content, timestamp=Clock.instant.isoformat())
        archived_rows.append(json.dumps(row, ensure_ascii=False).encode("utf-8") + ending)
    with archive.open("ab") as stream:
        stream.writelines(archived_rows)
    say("rewind-here")
    say("rewind-later")
    session.compact("new-summary", keep_recent=1)

    def check_history():
        transcript = session.read_transcript()
        assert "old-" not in repr(transcript)
        assert "old-" not in repr(session.get_messages_for_llm())
        assert [row["content"] for row in transcript if row.get("role") == "user"][:3] == [
            "новая реплика 🌱", "архивная реплика 🌱", "запись без перевода строки",
        ]
        return transcript

    transcript = check_history()
    cut = next(i for i, row in enumerate(transcript) if row.get("content") == "rewind-here")
    session.rewind_to(cut)
    session = session_module.Session.load(sid, project)
    for history in (check_history(), session.get_messages_for_llm()):
        assert "rewind-" not in repr(history)
    rewound_bytes = archive.read_bytes()
    assert archived_rows[0] in rewound_bytes.splitlines(keepends=True)
    assert archived_rows[1] in rewound_bytes.splitlines()
    assert all(line in rewound_bytes.splitlines(keepends=True) for line in old_turns)
    if tail:
        assert tail in rewound_bytes

    say("after-rewind")
    session.compact("later-summary", keep_recent=1)
    session = session_module.Session.load(sid, project)
    assert "rewind-" not in repr(check_history())
