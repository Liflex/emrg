"""Verify Windows recall paths and recovery on synthetic sessions."""

import errno
import os
from contextlib import closing
from pathlib import Path

import pytest

from emrg import session as session_module
from emrg.fork.state import bind, open_state
from emrg.memory import NotARegularFile
from emrg.session import Session, session_dir


windows = pytest.mark.skipif(os.name != "nt", reason="Win32 path length boundary")
ARCHIVE_LENGTHS = (259, 260, 264, 265, 267, 268, 269)


def units(path):
    return len(str(path).encode("utf-16-le")) // 2


def disk_path(path):
    if os.name == "nt" and units(path) >= 260:
        return Path("\\\\?\\" + str(path))
    return path


@pytest.fixture
def input_session(tmp_path, monkeypatch):
    installation = tmp_path / "i"
    runtime = installation / "local"
    monkeypatch.setenv("EMRG_FORK_HOME", str(runtime))

    def create(length=None, non_bmp=False):
        project = tmp_path / "project"
        project.mkdir()
        with closing(open_state(installation, "local")) as db:
            bind(db, "typed", project)
        sid = "input-\U0001f331" if non_bmp else "input"
        if length is not None:
            sample = session_dir(project, sid) / "history" / "history_261229.jsonl"
            padding = length - units(sample)
            assert padding >= 0, "use a short pytest --basetemp"
            sid += "x" * padding
        session = Session.create_with_id(sid, project)
        if length is not None:
            assert units(session._daily_history_path()) == length
        path = session.dir_path / "input_history.jsonl"
        return session, project, disk_path(path), disk_path(path.with_suffix(".jsonl.tmp"))
    return create


@windows
@pytest.mark.parametrize("non_bmp", [False, True], ids=["ascii", "non-bmp"])
@pytest.mark.parametrize("length", ARCHIVE_LENGTHS)
def test_input_recall_at_daily_archive_boundaries(input_session, length, non_bmp):
    session, project, path, staging = input_session(length, non_bmp)
    session.append_message({"role": "assistant", "content": "synthetic reply"})
    archive = disk_path(session._daily_history_path())
    archived = archive.read_bytes()

    for prompt in ("first", "first", "second \U0001f95e"):
        session.append_input_history(prompt)
    assert path.is_file()
    assert not staging.exists()
    reopened = Session.load(session.session_id, project)
    assert [row["text"] for row in reopened.read_input_history()] == ["first", "second \U0001f95e"]

    staging.write_text("interrupted write", encoding="utf-8")
    reopened.append_input_history("third")
    assert [row["text"] for row in reopened.read_input_history()] == ["first", "second \U0001f95e", "third"]
    assert not staging.exists()
    assert archive.read_bytes() == archived
    staging.write_text("interrupted write", encoding="utf-8")
    assert Session.delete(session.session_id, project)
    assert not path.exists()
    assert not staging.exists()
    assert Session.create_with_id(session.session_id, project).read_input_history() == []


@windows
def test_long_input_history_retries_replace_and_cleans_failed_staging(input_session, monkeypatch):
    session, _, path, staging = input_session(269, non_bmp=True)
    session.append_input_history("first")
    real_replace = os.replace
    attempts = []

    def held_once(src, dst):
        attempts.append((src, dst))
        if len(attempts) == 1:
            raise PermissionError(errno.EACCES, "synthetic sharing conflict")
        real_replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", held_once)
        session.append_input_history("second")
        session.append_input_history("second")
    assert len(attempts) == 2
    assert not staging.exists()

    def held_forever(src, dst):
        raise PermissionError(errno.EACCES, "synthetic sharing conflict")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", held_forever)
        patch.setattr(session_module, "_INPUT_HISTORY_REPLACE_BUDGET_SECONDS", 0)
        with pytest.raises(PermissionError, match="could not replace"):
            session.append_input_history("third")
    assert path.is_file()
    assert not staging.exists()
    assert [row["text"] for row in session.read_input_history()] == ["first", "second"]


@windows
def test_long_input_history_retries_a_transient_read_lock(input_session, monkeypatch):
    session, _, path, _ = input_session(269, non_bmp=True)
    session.append_input_history("first")
    open_snapshot = session_module._open_snapshot
    attempts = []

    def held_once(subject):
        attempts.append(subject)
        if len(attempts) == 1:
            raise PermissionError(errno.EACCES, "synthetic sharing conflict")
        return open_snapshot(subject)

    with monkeypatch.context() as patch:
        patch.setattr(session_module, "_open_snapshot", held_once)
        session.append_input_history("second")
    assert attempts == [path, path]
    assert [row["text"] for row in session.read_input_history()] == ["first", "second"]


@pytest.mark.parametrize("staged", [False, True], ids=["target", "staging"])
@pytest.mark.parametrize("kind", ["directory", "hard link", "symbolic link"])
@pytest.mark.parametrize("length", [None, pytest.param(269, marks=windows)])
def test_input_history_refuses_nonregular_files_and_aliases(input_session, tmp_path, staged, kind, length):
    session, _, path, staging = input_session(length)
    entry = staging if staged else path
    outside = tmp_path / "other.jsonl"
    original = '{"text":"synthetic sentinel"}\n'
    if kind == "directory":
        entry.mkdir()
    else:
        outside.write_text(original, encoding="utf-8")
        if kind == "hard link":
            os.link(outside, entry)
        else:
            try:
                entry.symlink_to(outside)
            except OSError as error:
                if getattr(error, "winerror", None) == 1314:
                    pytest.skip("Windows requires permission to create symbolic links")
                raise

    if not staged:
        with pytest.raises(NotARegularFile):
            session.read_input_history()
    with pytest.raises(NotARegularFile):
        session.append_input_history("new prompt")

    if kind == "directory":
        assert entry.is_dir()
    else:
        assert outside.read_text(encoding="utf-8") == original


@windows
def test_long_input_history_refuses_ambiguous_directory_spelling(input_session, monkeypatch):
    session, _, path, staging = input_session(269)
    path.write_text('{"text":"synthetic sentinel"}\n', encoding="utf-8")
    monkeypatch.setattr(session, "_dir", session.dir_path.with_name(session.dir_path.name + "."))

    with pytest.raises(NotARegularFile):
        session.read_input_history()
    with pytest.raises(NotARegularFile):
        session.append_input_history("new prompt")
    assert path.read_text(encoding="utf-8") == '{"text":"synthetic sentinel"}\n'
    assert not staging.exists()


@windows
def test_long_input_history_refuses_a_reparse_point_in_its_parents(input_session, tmp_path, monkeypatch):
    session, _, path, staging = input_session(269)
    session.append_input_history("first")
    alias = tmp_path / "alias"
    alias = alias.with_name(alias.name + "x" * (units(session.dir_path) - units(alias)))
    try:
        alias.symlink_to(session.dir_path, target_is_directory=True)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:
            pytest.skip("Windows requires permission to create symbolic links")
        raise
    with monkeypatch.context() as patch:
        patch.setattr(session, "_dir", alias)
        assert units(session._input_history_path()) == 260
        with pytest.raises(NotARegularFile):
            session.read_input_history()
        with pytest.raises(NotARegularFile):
            session.append_input_history("second")
    assert path.is_file()
    assert not staging.exists()
    assert [row["text"] for row in session.read_input_history()] == ["first"]
