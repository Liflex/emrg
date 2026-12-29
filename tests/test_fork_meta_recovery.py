import builtins
import ctypes
import errno
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from emrg import session as storage
from emrg.session import Session, SessionMetadataError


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


_RESTART = """
import json
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from emrg import home_layout, sessions_index
from emrg.session import Session, SessionMetadataError
root = Path(sys.argv[2])
home_layout.home_root = lambda: root / 'synthetic-home'
sessions_index.sessions_index_path = lambda: root / 'restart-index.json'
def say(session, label):
    session.append_message({'role': 'user', 'content': label})
phase, operation = sys.argv[3:]
if phase == 'write':
    session = Session.create_with_id('restart-fixture', root)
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
    session = Session.load('restart-fixture', root)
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


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("operation", ["append", "compact"])
def test_restart_recovers_uncommitted_history(tmp_path, operation):
    repo = Path(__file__).resolve().parents[1]
    for phase in ("write", "resume"):
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _RESTART, str(repo), str(tmp_path), phase, operation],
            cwd=tmp_path, capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("operation", ["clear", "rewind"])
def test_interrupted_intentional_history_rewrite_preserves_counts(tmp_path, operation):
    owner = Session.create(tmp_path)
    for label in ("first", "REMOVE", "last"):
        _say(owner, label)
    with owner._meta_path.open("rb"):
        with pytest.raises(SessionMetadataError, match="cannot save session metadata"):
            owner.clear() if operation == "clear" else owner.rewind_to(1)
    restored = Session.load(owner.session_id, tmp_path)
    expected = 0 if operation == "clear" else 1
    assert restored.message_count == expected
    assert _listed(tmp_path, owner.session_id)["message_count"] == expected
    _say(restored, "new")
    restored = Session.load(owner.session_id, tmp_path)
    assert restored.message_count == expected + 1
    assert "REMOVE" not in str(restored.get_messages_for_llm())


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
