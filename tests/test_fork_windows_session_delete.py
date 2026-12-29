"""Exercise Windows history path boundaries in a disposable fork installation."""

import json
import os
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from emrg import session as session_module, sessions_index
from emrg.fork.state import bind, open_state
from emrg.memory import NotARegularFile
from emrg.session import Session

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows path length boundary")

ARCHIVE_NAME = "history_261229.jsonl"
RECORD = {"role": "user", "content": "fixture", "timestamp": "2026-12-29T10:00:00"}
LENGTHS = [259, 260, 265, 267, 268, 269]


def extended(path):
    return Path("\\\\?\\" + str(path))


def utf16_units(path):
    return len(str(path).encode("utf-16-le")) // 2


@pytest.fixture
def archive_case(tmp_path, monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 12, tzinfo=tz)

    project = tmp_path / "project"
    project.mkdir()
    installation = tmp_path / "installation"
    runtime = installation / "local"
    monkeypatch.setenv("EMRG_FORK_HOME", str(runtime))
    monkeypatch.setattr("emrg.session.datetime", FixedDateTime)
    assert runtime.resolve().is_relative_to(tmp_path.resolve())
    assert sessions_index.sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
    with closing(open_state(installation, "local")) as db:
        bind(db, "winfix", project)

    def create(length, *, non_bmp=False):
        sessions = runtime / "projects" / "winfix" / ".emrg" / "sessions"
        prefix = "fixture\U0001f331" if non_bmp else "fixture"
        sample = sessions / prefix / "history" / ARCHIVE_NAME
        padding = length - utf16_units(sample)
        assert padding >= 0, "use a short pytest --basetemp"
        session_id = prefix + "x" * padding
        archive = sessions / session_id / "history" / ARCHIVE_NAME
        assert utf16_units(archive) == length
        assert archive.parent.parent.resolve().is_relative_to(tmp_path.resolve())
        session = Session.create_with_id(session_id, project)
        assert session.dir_path == archive.parent.parent
        return session, project, archive

    return create


@pytest.mark.parametrize("length", LENGTHS)
@pytest.mark.parametrize("non_bmp", [False, True], ids=["bmp", "non-bmp"])
def test_rewrite_then_empty(archive_case, length, non_bmp):
    session, project, archive = archive_case(length, non_bmp=non_bmp)
    session.set_sandbox("read-only")
    session.append_message(RECORD.copy())
    second = {**RECORD, "content": "keep until rewind", "timestamp": "2026-12-29T10:01:00"}
    session = Session.load(session.session_id, project)
    session.append_message(second.copy())

    session.rewind_to(1)
    checkpoint = session.dir_path / "history-checkpoint.json"
    assert extended(checkpoint).is_file()
    assert [json.loads(line) for line in extended(archive).read_text(encoding="utf-8").splitlines()] == [
        RECORD,
    ]
    session = Session.load(session.session_id, project)
    assert session.sandbox == "read-only"
    assert session.message_count == 1
    assert session.read_transcript() == [RECORD]

    session.rewind_to(0)
    assert not extended(archive).exists()
    assert Session.load(session.session_id, project).read_transcript() == []
    assert Session.delete(session.session_id, project)
    assert not extended(checkpoint).exists()
    assert not session.dir_path.exists()


@pytest.mark.parametrize("length", LENGTHS)
def test_legacy_merge(archive_case, length):
    session, project, archive = archive_case(length, non_bmp=True)
    active = {**RECORD, "content": "active", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(active.copy())
    legacy = extended(session.dir_path / ARCHIVE_NAME)
    legacy.write_text(json.dumps(RECORD) + "\n", encoding="utf-8")

    session = Session.load(session.session_id, project)
    assert not legacy.exists()
    assert [json.loads(line) for line in extended(archive).read_text(encoding="utf-8").splitlines()] == [
        active, RECORD,
    ]
    assert Session.load(session.session_id, project).read_transcript() == [RECORD, active]


@pytest.mark.parametrize("length", LENGTHS)
def test_compact_checkpoint_recovery_then_clear(archive_case, length, monkeypatch):
    session, project, archive = archive_case(length, non_bmp=True)
    session.set_sandbox("read-only")
    session.append_message(RECORD.copy())
    second = {**RECORD, "content": "tail", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(second.copy())
    meta = session.dir_path / "meta.json"
    before = meta.read_bytes()

    def fail_meta_update(*args):
        raise PermissionError("synthetic sharing failure after history replacement")

    with monkeypatch.context() as patch:
        patch.setattr(session, "_save_history_meta", fail_meta_update)
        with pytest.raises(PermissionError, match="synthetic sharing failure"):
            session.compact("fixture summary", keep_recent=1)
    assert meta.read_bytes() == before

    session = Session.load(session.session_id, project)
    assert session.message_count == 1
    assert session.compact_count == 1
    assert session.sandbox == "read-only"
    [listing] = Session.list_sessions(project)
    assert listing["last_compact_at"] == "2026-12-29T12:00:00"
    assert [record["content"] for record in session.read_transcript()] == [
        RECORD["content"], "fixture summary", second["content"],
    ]

    session.clear()
    session = Session.load(session.session_id, project)
    assert session.message_count == 0
    assert session.compact_count == 1
    assert session.sandbox == "read-only"
    assert not any(row["content"] in ("fixture", "tail", "fixture summary")
                   for row in session.read_transcript())
    rows = [json.loads(line) for line in extended(archive).read_text(encoding="utf-8").splitlines()]
    assert [(row.get("type"), row.get("before")) for row in rows if row.get("type") == "history_drop"] == [
        ("history_drop", "2026-12-29T12:00:00"),
    ]
    assert Session.delete(session.session_id, project)


def test_append_with_current_metadata_does_not_read_checkpoint_or_archive(archive_case, monkeypatch):
    session, project, _ = archive_case(269, non_bmp=True)
    session.append_message(RECORD.copy())
    second = {**RECORD, "content": "tail", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(second.copy())
    assert session.compact("summary", keep_recent=1) == 1

    def unexpected_read(*args):
        pytest.fail("matching metadata must not require recovery reads")

    monkeypatch.setattr(session_module, "_rewrite_checkpoints", unexpected_read)
    monkeypatch.setattr(session_module, "_count_history_tail", unexpected_read)
    monkeypatch.setattr(Session, "_iter_archive_rows", unexpected_read)
    session = Session.load(session.session_id, project)
    session.append_message({**RECORD, "content": "next", "timestamp": "2026-12-29T12:01:00"})
    assert Session.load(session.session_id, project).message_count == 2


def test_rewrite_refuses_directory_at_long_checkpoint(archive_case):
    session, project, _ = archive_case(265, non_bmp=True)
    session.set_sandbox("read-only")
    session.append_message(RECORD.copy())
    second = {**RECORD, "content": "tail", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(second.copy())
    checkpoint = extended(session.dir_path / "history-checkpoint.json")
    checkpoint.mkdir()

    with pytest.raises(NotARegularFile):
        session.compact("summary", keep_recent=1)
    assert checkpoint.is_dir()
    assert not [entry for entry in session.dir_path.iterdir() if entry.name.startswith(".history-")]
    reopened = Session.load(session.session_id, project)
    assert reopened.read_transcript() == [RECORD, second]
    assert reopened.sandbox == "read-only"


def test_sharing_conflict_at_long_checkpoint_allows_retry(archive_case):
    session, project, archive = archive_case(269, non_bmp=True)
    session.set_sandbox("read-only")
    session.append_message(RECORD.copy())
    second = {**RECORD, "content": "tail", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(second.copy())
    assert session.compact("first summary", keep_recent=1) == 1
    checkpoint = extended(session.dir_path / "history-checkpoint.json")
    paths = [checkpoint, extended(archive), session.dir_path / "history.jsonl", session.dir_path / "meta.json"]
    before = [path.read_bytes() for path in paths]

    # The Windows CRT opens without delete sharing. A second reader can still stat
    # and read the checkpoint, but atomic publication must report the locked file.
    with checkpoint.open("rb"):
        with pytest.raises(PermissionError):
            session.compact("second summary", keep_recent=1)
    assert [path.read_bytes() for path in paths] == before
    assert not [entry for entry in session.dir_path.iterdir() if entry.name.startswith(".history-")]

    assert session.compact("second summary", keep_recent=1) == 1
    reopened = Session.load(session.session_id, project)
    assert reopened.compact_count == 2
    assert reopened.sandbox == "read-only"


@pytest.mark.parametrize("length", LENGTHS)
@pytest.mark.parametrize("origin", ["append", "migration"])
def test_delete_session_with_daily_archive(archive_case, length, origin):
    session, project, archive = archive_case(length)
    neighbor = Session.create_with_id("neighbor", project)
    marker = neighbor.dir_path / "marker.txt"
    marker.write_text("neighbor", encoding="utf-8")
    legacy = extended(session.dir_path / ARCHIVE_NAME)
    if origin == "migration":
        legacy.write_text(json.dumps(RECORD) + "\n", encoding="utf-8")
    else:
        session.append_message(RECORD.copy())

    # Reopen through the public factory, which performs the legacy migration.
    session = Session.load(session.session_id, project)
    assert not legacy.exists()
    assert json.loads(extended(archive).read_text(encoding="utf-8")) == RECORD
    index = sessions_index.sessions_index_path()
    assert session.session_id in json.loads(index.read_text(encoding="utf-8"))

    assert Session.delete(session.session_id, project)
    assert not extended(archive).exists()
    assert not session.dir_path.exists()
    assert not Session.delete(session.session_id, project)
    assert json.loads(index.read_text(encoding="utf-8")) == {"neighbor": str(neighbor.dir_path)}
    assert marker.read_text(encoding="utf-8") == "neighbor"


def test_delete_session_with_long_archive_staging_and_legacy_files(archive_case):
    session, project, archive = archive_case(268)
    archive.parent.mkdir()
    legacy = session.dir_path / ARCHIVE_NAME
    stages = [archive.with_name(archive.name + suffix) for suffix in (".cut", ".merging")]
    for path in [legacy, *stages]:
        assert len(str(path).encode("utf-16-le")) // 2 >= 260
        extended(path).write_text("synthetic interrupted write", encoding="utf-8")

    assert Session.delete(session.session_id, project)
    assert not session.dir_path.exists()
    assert not any(extended(path).exists() for path in [legacy, *stages])


@pytest.mark.parametrize("length", [265, 269])
def test_delete_session_leaves_history_junction_target(archive_case, tmp_path, length):
    import _winapi

    session, project, archive = archive_case(length)
    outside = tmp_path / "outside-session"
    outside.mkdir()
    marker = outside / ARCHIVE_NAME
    marker.write_text("keep", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(extended(archive.parent)))
    try:
        assert session_module._daily_archive_io_path(archive) == archive
        assert Session.delete(session.session_id, project)
        assert not session.dir_path.exists()
        assert marker.read_text(encoding="utf-8") == "keep"
    finally:
        if os.path.lexists(archive.parent):
            archive.parent.rmdir()
