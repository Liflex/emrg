import builtins
import ctypes
import errno
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from emrg import session as storage
from emrg.session import ClearHistoryError, Session, SessionMetadataError


def _say(session, content, *, kind="message"):
    session.append_message({"type": kind, "role": "user", "content": content})


def _shown(session):
    return [record["content"] for record in session.read_transcript()]


def _listed(root, session_id):
    return next(row for row in Session.list_sessions(root) if row["session_id"] == session_id)


@contextmanager
def _exclusive_windows_reader(path):
    from ctypes import wintypes as win

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (win.LPCWSTR, win.DWORD, win.DWORD, win.LPVOID,
                       win.DWORD, win.DWORD, win.HANDLE)
    create.restype = win.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (win.HANDLE,)
    close.restype = win.BOOL
    handle = create(str(path), 0x80000000, 0, None, 3, 128, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()

    def release():
        nonlocal handle
        if handle is not None:
            assert close(handle)
            handle = None

    try:
        yield release
    finally:
        release()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle sharing")
@pytest.mark.parametrize("release_on_retry", [True, False])
def test_exclusive_windows_metadata_read_is_bounded(tmp_path, monkeypatch, release_on_retry):
    owner = Session.create(tmp_path)
    owner.set_sandbox("read-only")
    original = owner._meta_path.read_bytes()
    attempts = []
    delays = []
    actual_open = os.open

    def observed_open(path, flags, *args, **kwargs):
        try:
            return actual_open(path, flags, *args, **kwargs)
        except PermissionError as error:
            if Path(path) == owner._meta_path:
                attempts.append((error.errno, getattr(error, "winerror", None)))
            raise

    with _exclusive_windows_reader(owner._meta_path) as release:
        def wait(delay):
            delays.append(delay)
            if release_on_retry:
                release()

        with monkeypatch.context() as patch:
            patch.setattr(os, "open", observed_open)
            patch.setattr(storage.time, "sleep", wait)
            if release_on_retry:
                assert Session.load(owner.session_id, tmp_path).sandbox == "read-only"
                assert len(attempts) == len(delays) == 1
            else:
                with pytest.raises(SessionMetadataError, match="cannot read session metadata"):
                    Session.load(owner.session_id, tmp_path)
                assert 1 < len(attempts) == len(delays) + 1 <= 5

    assert set(attempts) == {(errno.EACCES, None)}
    assert sum(delays) <= 0.15 + 1e-9
    assert owner._meta_path.read_bytes() == original


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("new_session", [False, True])
def test_append_after_windows_reader_recovers_count_and_revocation(tmp_path, new_session):
    owner = Session.create(tmp_path)
    owner.set_sandbox("workspace-write")
    owner.set_sandbox_roots([str(tmp_path)])
    writer = Session.load(owner.session_id, tmp_path)
    owner.set_sandbox("read-only")
    owner.set_sandbox_roots([])
    original = owner._meta_path.read_bytes()
    with owner._meta_path.open("rb"):
        _say(writer, "first")
        _say(writer, "tool", kind="tool_result")
        assert json.loads(owner._meta_path.read_bytes())["message_count"] == 0
    assert owner._meta_path.read_bytes() == original

    if new_session:
        writer = Session.load(owner.session_id, tmp_path)
    assert _listed(tmp_path, owner.session_id)["message_count"] == 1
    _say(writer, "second")
    reopened = Session.load(owner.session_id, tmp_path)
    assert writer.message_count == reopened.message_count == 2
    assert _listed(tmp_path, owner.session_id)["message_count"] == 2
    assert json.loads(owner._meta_path.read_bytes())["message_count"] == 2
    assert _shown(reopened) == ["first", "tool", "second"]
    assert reopened.sandbox == "read-only"
    assert reopened.sandbox_grants == []


def test_stale_instances_allocate_fresh_ids(tmp_path):
    owner = Session.create(tmp_path)
    earlier = Session.load(owner.session_id, tmp_path)
    for label in ("0", "1", "2", "3"):
        _say(owner, label)
    owner.compact("A", keep_recent=1)
    _say(owner, "4")
    earlier.compact("B", keep_recent=1)
    reopened = Session.load(owner.session_id, tmp_path)
    assert reopened.compact_count == 2
    assert [row["compact_id"] for row in reopened._archive_records()[3]] == ["c_001", "c_002"]
    assert _shown(reopened) == ["0", "1", "2", "3", "B", "4"]


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
def test_interrupted_compact_and_two_rewinds_keep_only_surviving_summary(tmp_path):
    owner = Session.create(tmp_path)
    stale = Session.load(owner.session_id, tmp_path)
    owner.set_sandbox("read-only")
    owner.set_mcp_servers([])
    for label in ("0", "1", "2", "REMOVE", "4", "5", "6", "7"):
        _say(owner, label)

    with owner._meta_path.open("rb"):
        with pytest.raises(SessionMetadataError, match="cannot save session metadata"):
            owner.compact("A:0-2")
        assert json.loads(owner._meta_path.read_bytes())["compact_count"] == 0
    recovered = Session.load(owner.session_id, tmp_path)
    first_compacted_at = _listed(tmp_path, owner.session_id)["last_compact_at"]
    assert recovered.compact_count == 1
    assert recovered.message_count == 5
    assert first_compacted_at
    _say(stale, "8")
    assert json.loads(owner._meta_path.read_bytes())["last_compact_at"] == first_compacted_at

    reopened = Session.load(owner.session_id, tmp_path)
    reopened.compact("B:includes REMOVE")
    assert [row["compact_id"] for row in reopened._archive_records()[3]] == ["c_001", "c_002"]
    reopened.rewind_to(_shown(reopened).index("REMOVE"))
    assert _shown(reopened) == ["0", "1", "2", "A:0-2"]
    assert "REMOVE" not in str(reopened.get_messages_for_llm())
    for label in ("x", "y", "z", "t", "u", "v"):
        _say(reopened, label)
    stale.compact("C:includes x")
    assert _shown(reopened) == ["0", "1", "2", "x", "C:includes x", "y", "z", "t", "u", "v"]
    reopened.rewind_to(_shown(reopened).index("x"))
    reopened = Session.load(owner.session_id, tmp_path)
    assert _shown(reopened) == ["0", "1", "2", "A:0-2"]
    assert "REMOVE" not in str(reopened.get_messages_for_llm())
    assert reopened.message_count == 0 and reopened.compact_count == 3
    assert reopened.sandbox == "read-only" and reopened.mcp_servers == []


_RESTART_SETUP = """
import json
import os
import sys
from pathlib import Path

repo, fixture, phase, operation = sys.argv[1:]
fixture = Path(fixture).resolve()
keys = ('EMRG_FORK_HOME', 'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'CODEX_HOME')
paths = [Path(os.environ[key]).resolve() for key in keys]
assert len(set(paths)) == len(keys)
assert all(path.is_relative_to(fixture) and path.is_dir() for path in paths)
assert Path.home().resolve().is_relative_to(fixture)

sys.path.insert(0, repo)
from emrg.home_layout import home_root
from emrg.sessions_index import sessions_index_path

assert home_root().resolve() == paths[0]
assert sessions_index_path().resolve().is_relative_to(fixture)

# Only the explicitly synthetic installation is shared between processes.
root = fixture / 'work'
runtime = (fixture / 'runtime').resolve()
assert root.resolve().is_relative_to(fixture) and runtime.is_relative_to(fixture)
os.environ['EMRG_FORK_HOME'] = str(runtime)
assert home_root().resolve() == runtime
assert sessions_index_path().resolve().is_relative_to(runtime)

from contextlib import closing
from emrg import session as storage
from emrg.fork.state import bind, open_state
from emrg.session import Session, SessionMetadataError, session_dir

with closing(open_state(fixture, runtime.name)) as db:
    bind(db, 'fixture', root)
sid = 'restart-fixture'
assert session_dir(root, sid).resolve().is_relative_to(runtime)

def say(session, label):
    session.append_message({'type': 'message', 'role': 'user', 'content': label})
"""


_RESTART = """
if phase == 'write':
    session = Session.create_with_id(sid, root)
    session.set_sandbox('read-only')
    if operation == 'append':
        with session._meta_path.open('rb'):
            say(session, 'one')
        assert json.loads(session._meta_path.read_bytes())['message_count'] == 0
    else:
        for label in ('one', 'two', 'three'):
            say(session, label)
        with session._meta_path.open('rb'):
            try:
                session.compact('A', keep_recent=1)
            except SessionMetadataError as error:
                assert str(error) == 'cannot save session metadata'
            else:
                raise AssertionError('the metadata file should still be held')
        assert json.loads(session._meta_path.read_bytes())['compact_count'] == 0
else:
    session = Session.load(sid, root)
    assert session.message_count == 1
    assert session.sandbox == 'read-only'
    if operation == 'append':
        say(session, 'two')
        row, = Session.list_sessions(root)
        assert row['message_count'] == session.message_count == 2
        assert [row['content'] for row in session.read_transcript()] == ['one', 'two']
    else:
        assert session.compact_count == 1
        first, = Session.list_sessions(root)
        assert first['last_compact_at']
        say(session, 'four')
        assert json.loads(session._meta_path.read_bytes())['last_compact_at'] == first['last_compact_at']
        session.compact('B', keep_recent=1)
        row, = Session.list_sessions(root)
        assert row['message_count'] == 1 and row['compact_count'] == 2
        assert [summary['compact_id'] for summary in session._archive_records()[3]] == ['c_001', 'c_002']
"""


def _restart_step(fixture, program, phase, operation, *, expected_exit=0):
    repo = Path(__file__).resolve().parents[1]
    environment = os.environ.copy()
    child = Path(tempfile.mkdtemp(prefix="p", dir=fixture))
    keys = ("EMRG_FORK_HOME", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CODEX_HOME")
    for key in keys:
        path = child / key.lower()
        path.mkdir()
        environment[key] = str(path)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _RESTART_SETUP + program,
         str(repo), str(fixture), phase, operation],
        cwd=fixture / "work", env=environment, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == expected_exit, result.stderr


@pytest.fixture
def restart_fixture(tmp_path):
    parent = Path(os.environ.get("RESOLVE_SUBPROCESS_ROOT", tmp_path))
    fixture = Path(tempfile.mkdtemp(prefix="r", dir=parent))
    (fixture / "work").mkdir()
    return fixture


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("operation", ["append", "compact"])
def test_restart_recovers_uncommitted_history(restart_fixture, operation):
    for phase in ("write", "resume"):
        _restart_step(restart_fixture, _RESTART, phase, operation)


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
def test_clear_metadata_replacement_refusal_preserves_active_history(tmp_path, monkeypatch):
    class FixtureClock(datetime):
        instant = datetime(2026, 12, 29, 12)

        @classmethod
        def now(cls, tz=None):
            cls.instant += timedelta(seconds=1)
            return cls.instant if tz is None else cls.instant.astimezone(tz)

    monkeypatch.setattr(storage, "datetime", FixtureClock)
    owner = Session.create(tmp_path)
    owner.set_sandbox("read-only")
    for label in ("first", "REMOVE", "last"):
        _say(owner, label)
    paths = (owner._meta_path, owner._history_path, owner._daily_history_path())
    before = [path.read_bytes() for path in paths]
    with owner._meta_path.open("rb"):
        with pytest.raises(ClearHistoryError, match="Reopen the session and try again"):
            owner.clear()
    assert [path.read_bytes() for path in paths] == before
    reopened = Session.load(owner.session_id, tmp_path)
    assert reopened.message_count == _listed(tmp_path, owner.session_id)["message_count"] == 3
    assert reopened.sandbox == "read-only"
    assert _shown(reopened) == ["first", "REMOVE", "last"]
    assert "REMOVE" in repr(reopened.get_messages_for_llm())
    reopened.clear()
    assert _shown(reopened) == ["[Session cleared]"]
    assert _listed(tmp_path, owner.session_id)["message_count"] == 0
    _say(reopened, "new")
    reopened = Session.load(owner.session_id, tmp_path)
    assert reopened.message_count == 1
    assert "REMOVE" not in repr(reopened.get_messages_for_llm())


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
def test_rewind_metadata_failure_preserves_published_counts(tmp_path):
    owner = Session.create(tmp_path)
    for label in ("first", "REMOVE", "last"):
        _say(owner, label)
    with owner._meta_path.open("rb"):
        with pytest.raises(SessionMetadataError, match="cannot save session metadata"):
            owner.rewind_to(1)
    restored = Session.load(owner.session_id, tmp_path)
    assert restored.message_count == 1
    assert _listed(tmp_path, owner.session_id)["message_count"] == 1
    _say(restored, "new")
    restored = Session.load(owner.session_id, tmp_path)
    assert restored.message_count == 2
    assert "REMOVE" not in str(restored.get_messages_for_llm())


_CLEAR_RESTART = """
expected_count = 0 if operation == 'after-live' else 1
retained_turn = 'synthetic retained turn'
if phase == 'interrupt':
    session = Session.create_with_id(sid, root)
    session.set_sandbox('read-only')
    for label in ('first', 'second', retained_turn):
        say(session, label)
    session.compact('synthetic summary', keep_recent=1)
    assert (session.message_count, session.compact_count) == (1, 1)
    live_before = session._history_path.read_bytes()
    publish = storage._publish_session_file

    def interrupt(staged, destination, *args):
        if destination != session._history_path:
            return publish(staged, destination, *args)
        assert json.loads(session._meta_path.read_bytes())['message_count'] == 0
        assert destination.read_bytes() == live_before
        if operation == 'after-live':
            publish(staged, destination, *args)
            assert json.loads(destination.read_bytes())['content'] == '[Session cleared]'
        os._exit(47)

    storage._publish_session_file = interrupt
    session.clear()
    raise AssertionError('clear returned before the process was interrupted')

session = Session.load(sid, root)
listed, = Session.list_sessions(root)
assert (session.message_count, session.compact_count, session.sandbox) == (expected_count, 1, 'read-only')
assert (listed['message_count'], listed['compact_count']) == (expected_count, 1)
assert listed['last_compact_at']
has_retained_turn = any(item['role'] == 'user' and retained_turn in item['content']
                        for item in session.get_messages_for_llm())
if operation == 'before-live':
    assert has_retained_turn
else:
    assert [row['content'] for row in session.read_transcript()] == ['[Session cleared]']
    assert not has_retained_turn

say(session, 'new')
session = Session.load(sid, root)
listed, = Session.list_sessions(root)
assert (session.message_count, session.compact_count) == (expected_count + 1, 1)
assert (listed['message_count'], listed['compact_count']) == (expected_count + 1, 1)
if operation == 'before-live':
    session.clear()
    session = Session.load(sid, root)
    assert (session.message_count, session.compact_count, session.sandbox) == (0, 1, 'read-only')
    assert [row['content'] for row in session.read_transcript()] == ['[Session cleared]']
"""


@pytest.mark.parametrize("boundary", ["before-live", "after-live"])
def test_interrupted_intentional_history_rewrite_preserves_counts(restart_fixture, boundary):
    _restart_step(restart_fixture, _CLEAR_RESTART, "interrupt", boundary, expected_exit=47)
    _restart_step(restart_fixture, _CLEAR_RESTART, "resume", boundary)


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
def test_unpublished_history_replacement_leaves_previous_checkpoint_usable(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    for label in ("one", "two", "three"):
        _say(session, label)
    with session._meta_path.open("rb"):
        with pytest.raises(SessionMetadataError, match="cannot save session metadata"):
            session.compact("A", keep_recent=2)

    actual_replace = os.replace

    def reject_history_replace(source, destination):
        if Path(destination) == session._history_path:
            raise PermissionError("fixture interrupted before history replacement")
        return actual_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", reject_history_replace)
        with pytest.raises(PermissionError, match="before history replacement"):
            session.compact("unpublished", keep_recent=1)

    reopened = Session.load(session.session_id, tmp_path)
    assert reopened.compact_count == 1
    assert reopened.message_count == 2
    assert _shown(reopened) == ["one", "A", "two", "three"]
    _say(reopened, "four")
    reopened.compact("B", keep_recent=1)
    assert [row["compact_id"] for row in reopened._archive_records()[3]] == ["c_001", "c_002"]
    assert "unpublished" not in _shown(reopened)


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("missing", [False, True])
def test_pending_history_does_not_replace_invalid_governance(tmp_path, missing):
    owner = Session.create(tmp_path)
    owner.set_sandbox("read-only")
    _say(owner, "first")
    _say(owner, "second")
    with owner._meta_path.open("rb"):
        with pytest.raises(SessionMetadataError):
            owner.compact("A", keep_recent=1)
    if missing:
        owner._meta_path.unlink()
    else:
        owner._meta_path.write_bytes(b'{"sandbox":')
    with pytest.raises(SessionMetadataError):
        Session.load(owner.session_id, tmp_path)
    with pytest.raises(SessionMetadataError):
        owner.set_sandbox("workspace-write")
    assert Session.list_sessions(tmp_path) == []
    assert owner._meta_path.exists() != missing
    if not missing:
        assert owner._meta_path.read_bytes() == b'{"sandbox":'


def test_ordinary_appends_do_not_reread_live_history(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    actual_open = builtins.open

    def no_history_reads(path, mode="r", *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path) == session._history_path:
            assert "r" not in mode and "+" not in mode
        return actual_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", no_history_reads)
    for n in range(12):
        _say(session, f"Сообщение {n}")
    session.clear()
    _say(session, "После очистки")
    assert Session.load(session.session_id, tmp_path).message_count == 1
    assert _listed(tmp_path, session.session_id)["message_count"] == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
def test_legacy_clear_and_revocation_survive_a_blocked_append(tmp_path):
    session = Session.create(tmp_path)
    session.set_sandbox("workspace-write")
    _say(session, "REMOVE")
    session.clear()
    legacy = json.loads(session._meta_path.read_bytes())
    legacy.pop("history_revision", None)
    session._meta_path.write_text(json.dumps(legacy), encoding="utf-8")
    (session.dir_path / "history-checkpoint.json").unlink(missing_ok=True)

    with session._meta_path.open("rb"):
        _say(session, "first")
    session.set_sandbox("read-only")
    assert _listed(tmp_path, session.session_id)["message_count"] == 1
    reopened = Session.load(session.session_id, tmp_path)
    _say(reopened, "second")
    assert reopened.message_count == 2
    assert _listed(tmp_path, session.session_id)["message_count"] == 2
    assert reopened.sandbox == "read-only"
    assert "REMOVE" not in str(reopened.get_messages_for_llm())


def test_setters_use_overridable_metadata_io_without_session_init(tmp_path):
    class InMemorySession(Session):
        session_id = "fixture"

        def _read_meta(self):
            return self.meta, ("revision",)

        def _commit_meta(self, meta, revision):
            assert revision == ("revision",)
            self.meta = meta

    session = InMemorySession.__new__(InMemorySession)
    session.meta = {"session_id": "fixture", "message_count": 9, "model": "default-override"}
    session.set_sandbox("read-only")
    session.set_mcp_servers([])
    session.set_model(None)
    session.set_sandbox_roots([str(tmp_path)])
    session.set_sandbox_roots([])
    assert session.meta == {"session_id": "fixture", "message_count": 9,
                            "sandbox": "read-only", "mcp_servers": []}
