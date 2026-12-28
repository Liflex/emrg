import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from emrg.memory import NotARegularFile
from emrg.session import Session, _daily_archive_io_path


@pytest.fixture(autouse=True)
def freeze_archive_day(monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 12, tzinfo=tz)

    monkeypatch.setattr("emrg.session.datetime", FixedDateTime)


def archive_session(tmp_path, length):
    tail = r"\.emrg\sessions\fixture\history\history_261229.jsonl"
    padding = length - len(str(tmp_path)) - len(tail) - 1
    assert padding > 4, "use a short pytest --basetemp"
    project = tmp_path / ("Архив" + "x" * (padding - 5))
    session = Session("fixture", project)
    archive = session._daily_history_path()
    assert len(str(archive)) == length
    archive.parent.mkdir()
    return session, project, archive


@pytest.mark.skipif(os.name != "nt", reason="Windows path length boundary")
@pytest.mark.parametrize("length", [257, 260, 265, 268])
def test_daily_archive_round_trips_after_reopen(tmp_path, length):
    session, project, archive = archive_session(tmp_path, length)
    first = {"role": "user", "content": "Синтетическое сообщение", "timestamp": "2026-12-29T10:00:00"}
    second = {"role": "assistant", "content": "Синтетический ответ", "timestamp": "2026-12-29T10:01:00"}
    session.append_message(first.copy())
    assert archive.name in os.listdir(archive.parent)
    reopened = Session("fixture", project)
    reopened.append_message(second.copy())

    # Force the public transcript reader to fetch the first line from the archive.
    reopened._write_history([second])
    assert Session("fixture", project).read_transcript() == [first, second]


@pytest.mark.skipif(os.name != "nt", reason="Windows path length boundary")
def test_daily_archive_refuses_long_directory_at_file_path(tmp_path):
    session, _, archive = archive_session(tmp_path, 265)
    extended = "\\\\?\\" + str(archive)
    os.mkdir(extended)
    with pytest.raises(NotARegularFile):
        session.append_message({"role": "user", "content": "fixture"})
    assert os.path.isdir(extended)


@pytest.mark.skipif(os.name != "nt", reason="Windows path syntax")
@pytest.mark.parametrize("root", [
    "C:", "relative\\", "\\\\server\\share\\", "\\\\.\\C:\\", "\\\\?\\C:\\",
    "C:\\..\\", "C:\\NUL\\", "C:\\trailing.\\", "C:\\name:stream\\",
])
def test_daily_archive_keeps_unsupported_windows_spelling(root):
    path = Path(root + "x" * 245 + "\\history\\history_261229.jsonl")
    assert _daily_archive_io_path(path) == path


@pytest.mark.skipif(os.name != "nt", reason="Windows junction and path length boundary")
def test_daily_archive_does_not_extend_path_through_junction(tmp_path):
    import _winapi

    _, _, archive = archive_session(tmp_path, 265)
    archive.parent.rmdir()
    target = tmp_path / "other"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(archive.parent))
    try:
        assert _daily_archive_io_path(archive) == archive
    finally:
        archive.parent.rmdir()


@pytest.mark.skipif(os.name != "nt", reason="Windows path length boundary")
def test_daily_archive_merges_legacy_file_into_long_destination(tmp_path):
    session, project, archive = archive_session(tmp_path, 265)
    active = {"role": "user", "content": "fixture", "timestamp": "2026-12-29T10:01:00"}
    earlier = {"role": "user", "content": "legacy", "timestamp": "2026-12-29T10:00:00"}
    session.append_message(active.copy())
    legacy = archive.parent.parent / archive.name
    legacy.write_text(json.dumps(earlier) + "\n", encoding="utf-8")
    reopened = Session("fixture", project)
    assert not legacy.exists()
    assert reopened.read_transcript() == [earlier, active]
