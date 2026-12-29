"""Exercise session deletion only with a disposable Windows fork installation."""

import json
import os
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from emrg import sessions_index
from emrg.fork.state import bind, open_state
from emrg.session import Session

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows path length boundary")

ARCHIVE_NAME = "history_261229.jsonl"
RECORD = {"role": "user", "content": "fixture", "timestamp": "2026-12-29T10:00:00"}


def extended(path):
    return Path("\\\\?\\" + str(path))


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

    def create(length):
        sessions = runtime / "projects" / "winfix" / ".emrg" / "sessions"
        sample = sessions / "fixture" / "history" / ARCHIVE_NAME
        padding = length - len(str(sample).encode("utf-16-le")) // 2
        assert padding >= 0, "use a short pytest --basetemp"
        session_id = "fixture" + "x" * padding
        archive = sessions / session_id / "history" / ARCHIVE_NAME
        assert len(str(archive).encode("utf-16-le")) // 2 == length
        assert archive.parent.parent.resolve().is_relative_to(tmp_path.resolve())
        session = Session.create_with_id(session_id, project)
        assert session.dir_path == archive.parent.parent
        return session, project, archive

    return create


@pytest.mark.parametrize("length", [259, 260, 265, 267])
@pytest.mark.parametrize("origin", ["append", "migration"])
def test_delete_session_with_daily_archive(archive_case, length, origin):
    session, project, archive = archive_case(length)
    neighbor = Session.create_with_id("neighbor", project)
    marker = neighbor.dir_path / "marker.txt"
    marker.write_text("neighbor", encoding="utf-8")
    if origin == "migration":
        legacy = session.dir_path / ARCHIVE_NAME
        legacy.write_text(json.dumps(RECORD) + "\n", encoding="utf-8")
    else:
        session.append_message(RECORD.copy())

    # Reopen through the public factory, which performs the legacy migration.
    session = Session.load(session.session_id, project)
    assert not (session.dir_path / ARCHIVE_NAME).exists()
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


def test_delete_session_leaves_history_junction_target(archive_case, tmp_path):
    import _winapi

    session, project, archive = archive_case(265)
    outside = tmp_path / "outside-session"
    outside.mkdir()
    marker = outside / ARCHIVE_NAME
    marker.write_text("keep", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(archive.parent))
    try:
        assert Session.delete(session.session_id, project)
        assert not session.dir_path.exists()
        assert marker.read_text(encoding="utf-8") == "keep"
    finally:
        if os.path.lexists(archive.parent):
            archive.parent.rmdir()
