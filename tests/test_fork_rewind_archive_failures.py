"""Exercise rewind failures through the daemon on disposable session files."""

import asyncio
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from emrg import session as history
from emrg.fork.state import bind, open_state
from emrg.server.daemon import EmrgServer
from emrg.sessions_index import sessions_index_path
from tests.test_fork_team_review import connect, desktop


@pytest.fixture
def chat(tmp_path, monkeypatch):
    class Clock(datetime):
        value = datetime(2026, 12, 27, 9)

        @classmethod
        def now(cls, tz=None):
            cls.value += timedelta(seconds=1)
            return cls.value

    root = tmp_path / "install"
    runtime = root / "local"
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("EMRG_FORK_HOME", str(runtime))
    monkeypatch.setattr(history, "datetime", Clock)
    assert runtime.resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    with closing(open_state(root, "local")) as db:
        bind(db, "synthetic", project)

    def create(length=None):
        sid = "rewind"
        if length:
            archive = history.session_dir(project, sid) / "history" / "history_261227.jsonl"
            pad = length - history._windows_path_units(archive)
            assert pad > 0
            sid += "x" * pad
        session = history.Session.create_with_id(sid, project)
        assert session.dir_path.is_relative_to(runtime)
        if length:
            assert history._windows_path_units(session._daily_history_path()) == length
        return session

    def next_day():
        Clock.value += timedelta(days=1)

    return SimpleNamespace(create=create, next_day=next_day)


@contextmanager
def windows_lock(path, *, allow_read):
    from ctypes import WinDLL, WinError, get_last_error
    from ctypes import wintypes

    kernel = WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ, optional FILE_SHARE_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = kernel.CreateFileW(str(path), 0x80000000, int(allow_read), None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise WinError(get_last_error())
    try:
        yield
    finally:
        assert kernel.CloseHandle(handle)


windows = pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
archive_lengths = [None, pytest.param(269, marks=windows)]


def archive_io(path):
    return Path("\\\\?\\" + str(path)) if os.name == "nt" else path


def say(session, *messages):
    for content in messages:
        session.append_message(dict(type="message", role="user", content=content))


def reopen(session):
    return history.Session.load(session.session_id, session.cwd)


def contents(session):
    return [row["content"] for row in session.read_transcript()]


def request(session, operation, **fields):
    class Client:
        def __init__(self):
            self.frames = []

        async def send(self, raw):
            self.frames.append(json.loads(raw))

    daemon = EmrgServer.__new__(EmrgServer)
    daemon._register_agent = lambda cwd: None
    caller, watcher = Client(), Client()
    daemon._session_subscribers = {session.session_id: {caller: str(session.cwd), watcher: str(session.cwd)}}
    daemon._session_task_cwds = {}
    asyncio.run(daemon._process_message(dict(
        type=operation, session_id=session.session_id, cwd=str(session.cwd), **fields,
    ), caller))
    frame, = caller.frames
    assert watcher.frames == ([frame] if frame.get("ok") else [])
    return frame


def refusal(frame, kind, session):
    assert set(frame) == {"type", "session_id", "error"}
    assert frame["type"] == kind and frame["session_id"] == session.session_id
    assert "try" in frame["error"].lower()
    assert "/" not in frame["error"] and "\\" not in frame["error"]


@windows
@pytest.mark.parametrize("length", archive_lengths)
def test_locked_legacy_source_blocks_both_protocols_until_migration(chat, length):
    session = chat.create(length)
    say(session, "older", "old tail")
    session.compact("old summary", keep_recent=1)
    session.clear()
    daily = session._daily_history_path()
    legacy = archive_io(daily.parent.parent / daily.name)
    archive_io(daily).replace(legacy)
    say(session, "keep", "remove")
    live = session._history_path.read_bytes()
    metadata = session._meta_path.read_bytes()

    with windows_lock(legacy, allow_read=True):
        assert legacy.is_file()
        for include_records in (False, True):
            refusal(request(session, "list_history", include_records=include_records), "history_list", session)
        refusal(request(session, "rewind_session", record_index=2), "rewind_result", session)
        assert session._history_path.read_bytes() == live
        assert session._meta_path.read_bytes() == metadata
        assert "older" not in repr(session.get_messages_for_llm())

    session = reopen(session)
    assert not legacy.exists()
    assert contents(session) == ["[Session cleared]", "keep", "remove"]
    assert request(session, "rewind_session", record_index=2)["ok"]
    session = reopen(session)
    say(session, "fresh")
    session.compact("fresh summary", keep_recent=1)
    assert contents(reopen(session)) == ["keep", "fresh summary", "fresh"]


@windows
def test_unreadable_clear_day_does_not_expose_partial_transcript(chat):
    session = chat.create()
    say(session, "before clear", "previous tail")
    session.compact("previous summary", keep_recent=1)
    chat.next_day()
    session.clear()
    marker = session._daily_history_path()
    chat.next_day()
    say(session, "keep", "remove")
    session.compact("post-clear summary", keep_recent=2)
    shown = contents(session)
    live = session._history_path.read_bytes()

    with windows_lock(marker, allow_read=False):
        with pytest.raises(PermissionError):
            marker.read_bytes()
        with pytest.raises(OSError):
            session.read_transcript()
        refusal(request(session, "list_history", include_records=True), "history_list", session)
        refusal(request(session, "rewind_session", record_index=1), "rewind_result", session)
        assert session._history_path.read_bytes() == live
        assert "before clear" not in repr(session.get_messages_for_llm())

    assert contents(reopen(session)) == shown
    assert request(session, "rewind_session", record_index=shown.index("remove"))["ok"]
    restored = reopen(session)
    assert "before clear" not in repr(restored.get_messages_for_llm())
    assert contents(restored) == shown[:shown.index("remove")]


@windows
@pytest.mark.parametrize("length", archive_lengths)
@pytest.mark.parametrize("denied", ["later-archive", "checkpoint", "live"])
def test_failed_rewind_restores_earlier_archive_then_retries(chat, length, denied):
    session = chat.create(length)
    session.set_sandbox("read-only")
    say(session, "keep", "removed first day")
    first = archive_io(session._daily_history_path())
    chat.next_day()
    say(session, "removed second day", "tail")
    second = archive_io(session._daily_history_path())
    session.compact("summary to remove", keep_recent=1)
    displayed = contents(session)
    files = (first, second, session._history_path, session._meta_path)
    before = [path.read_bytes() for path in files]
    checkpoint = archive_io(session.dir_path / "history-checkpoint.json")
    target = {"later-archive": second, "live": session._history_path, "checkpoint": checkpoint}[denied]
    target_before = target.read_bytes()

    with windows_lock(target, allow_read=True):
        with pytest.raises(PermissionError):
            target.open("ab").close()
        refusal(request(session, "rewind_session", record_index=1), "rewind_result", session)
        assert [path.read_bytes() for path in files] == before
        assert target.read_bytes() == target_before
        assert contents(reopen(session)) == displayed

    assert request(session, "rewind_session", record_index=1)["ok"]
    session = reopen(session)
    assert contents(session) == ["keep"]
    assert session.sandbox == "read-only"
    assert session.compact_count == 1
    say(session, "new")
    session.compact("recompacted", keep_recent=1)
    assert contents(reopen(session)) == ["keep", "recompacted", "new"]


def test_failed_live_replace_rolls_back_shortened_copy_on_new_day(chat, monkeypatch):
    session = chat.create()
    say(session, "keep", "tail")
    session.compact("synthetic summary " * 100, keep_recent=1)
    summary, tail = session._read_history()
    shortened = dict(session._trim_record(summary, 300), untrimmed_summary_digest="")
    session._write_history([shortened, tail])
    first = session._daily_history_path()
    first_before = first.read_bytes()
    original_live = session._history_path.read_bytes()
    chat.next_day()
    second = session._daily_history_path()
    replace = os.replace

    def deny_live_publication(staged, destination):
        if destination == session._history_path:
            assert second.is_file()
            raise PermissionError("synthetic live replacement unavailable")
        return replace(staged, destination)

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "replace", deny_live_publication)
        refusal(request(session, "rewind_session", record_index=2), "rewind_result", session)
    assert first.read_bytes() == first_before
    assert session._history_path.read_bytes() == original_live
    assert not second.exists()

    assert request(session, "rewind_session", record_index=2)["ok"]
    session = reopen(session)
    assert session._read_history() == [shortened]
    assert session._archive_records()[3] == [shortened]


@windows
def test_long_session_can_delete_an_abandoned_rewind_stage(chat):
    session = chat.create(269)
    say(session, "fixture")
    daily = archive_io(session._daily_history_path())
    with history._staged_session_file(daily, (b"synthetic stage",), binary=True) as staged:
        ordinary = Path(str(staged).removeprefix("\\\\?\\"))
        assert history._windows_path_units(ordinary) < 260
    # Preserve the temporary file as if the process stopped before its cleanup.
    ordinary.write_bytes(b"synthetic stage")
    assert history.Session.delete(session.session_id, session.cwd)
    assert not session.dir_path.exists()


def test_rewind_rejects_non_regular_day(chat):
    session = chat.create()
    say(session, "keep", "tail")
    chat.next_day()
    session._daily_history_path().mkdir()
    refusal(request(session, "list_history", include_records=True), "history_list", session)
    refusal(request(session, "rewind_session", record_index=1), "rewind_result", session)
    assert [row["content"] for row in session._read_history()] == ["keep", "tail"]


def test_listing_denial_during_native_review_recovery_keeps_connection(desktop, monkeypatch, tmp_path):
    assert Path(os.environ["EMRG_FORK_HOME"]).resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    session = desktop._get_or_create_session("rewind", desktop.runtime.repo)
    say(session, "keep", "tail")
    scope = str(session.dir_path.resolve())
    assert desktop._team_journal.begin(scope, "pending")
    history_dir = session._history_dir()
    iterdir = Path.iterdir

    def deny_archive_scan(path):
        if path == history_dir:
            raise PermissionError("synthetic archive directory unavailable")
        return iterdir(path)

    async def exercise():
        ui, transport = await connect(desktop)
        request = dict(type="list_history", session_id=session.session_id, cwd=str(session.cwd),
                       include_records=True)
        try:
            with monkeypatch.context() as scoped:
                scoped.setattr(Path, "iterdir", deny_archive_scan)
                ui.incoming.put_nowait(request)
                frame = await ui.wait_frame(type="history_list")
                refusal(frame, "history_list", session)
                assert desktop._team_journal.get(scope, "pending")["state"] == "running"
            ui.incoming.put_nowait(request)
            frame = await ui.wait_frame(type="history_list")
            assert [row["content"] for row in frame["messages"][:2]] == ["keep", "tail"]
        finally:
            ui.incoming.put_nowait(None)
            await asyncio.wait_for(transport, 5)
            await desktop.llm.close()

    asyncio.run(exercise())


def test_metadata_denial_after_rewind_uses_published_checkpoint(chat, monkeypatch):
    session = chat.create()
    session.set_sandbox("read-only")
    say(session, "keep", "remove")
    metadata = session._meta_path.read_bytes()

    def deny(*args):
        raise PermissionError("synthetic metadata denial")

    with monkeypatch.context() as scoped:
        scoped.setattr(history.Session, "_save_history_meta", deny)
        assert request(session, "rewind_session", record_index=1)["ok"]

    assert session._meta_path.read_bytes() == metadata
    session = reopen(session)
    assert contents(session) == ["keep"]
    assert session.message_count == 1
    assert session.sandbox == "read-only"
