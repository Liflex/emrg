import json
from datetime import datetime, timedelta

import pytest

import emrg.session as session_module
from emrg.session import Session


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        instant = datetime.fromordinal(740_000)

        @classmethod
        def now(cls, tz=None):
            cls.instant += timedelta(seconds=1)
            return cls.instant

    monkeypatch.setattr(session_module, "datetime", Clock)
    return Clock


def say(session, *texts, timestamp=None):
    for text in texts:
        row = {"type": "message", "role": "user", "content": text}
        if timestamp is not None:
            row["timestamp"] = timestamp
        session.append_message(row)


def contents(rows):
    return [row["content"] for row in rows if row.get("type") != "summary"]


def index_of(session, text):
    return next(i for i, row in enumerate(session.read_transcript()) if row["content"] == text)


@pytest.mark.parametrize("layout", ["ordered", "reversed", "migrated", "missing"])
def test_rewind_keeps_matching_archive_rows_in_disk_order(tmp_path, clock, layout):
    session = Session.create(tmp_path)
    say(session, "first", "second", "remove", "remove too")
    archive = session._daily_history_path()
    rows = archive.read_bytes().splitlines(keepends=True)
    if layout == "reversed":
        archive.write_bytes(b"".join(reversed(rows)))
    elif layout == "migrated":
        archive.write_bytes(b"".join(rows[1:]))
        (archive.parent.parent / archive.name).write_bytes(b"".join(rows[:3]))
    elif layout == "missing":
        archive.write_bytes(b"".join(rows[1:]))
    session = Session.load(session.session_id, tmp_path)

    assert contents(session.read_transcript()) == ["first", "second", "remove", "remove too"]
    session.rewind_to(2)
    assert contents(session.read_transcript()) == ["first", "second"]

    expected = {
        "ordered": ["first", "second"],
        "reversed": ["second", "first"],
        "migrated": ["second", "first"],
        "missing": ["second"],
    }[layout]
    assert contents(session._archive_records()[0]) == expected
    say(session, "new", "tail")
    session.compact("new summary", keep_recent=1)
    assert contents(Session.load(session.session_id, tmp_path).read_transcript()) == (
        expected + ["new", "tail"]
    )


@pytest.mark.parametrize("archived_status", [False, True])
def test_rewind_counts_identical_rows_and_keeps_archived_system_rows(
    tmp_path, clock, archived_status,
):
    session = Session.create(tmp_path)
    status = {
        "role": "system", "type": "message", "content": "[Session cleared]",
        "timestamp": clock.now().isoformat(),
    }
    if archived_status:
        session.append_message(status.copy())
    else:
        session._write_history([status])
    stamp = clock.now().isoformat()
    say(session, "same", "same", timestamp=stamp)
    session.append_message({
        "type": "message", "role": "assistant", "timestamp": stamp, "content": "same",
    })
    say(session, "same", "same", timestamp=stamp)
    archive = session._daily_history_path()
    lines = archive.read_bytes().splitlines(keepends=True)
    offset = int(archived_status)
    archive.write_bytes(b"".join(lines[:offset] + lines[offset + 2:] + lines[offset:offset + 2]))

    session.rewind_to(3)
    archived = session._archive_records()[0]
    assert [row["role"] for row in archived] == ["system"] * offset + ["user", "user"]
    expected = ["[Session cleared]"] * offset + ["same", "same"]
    say(session, "new", "tail")
    session.compact("new summary", keep_recent=1)
    assert contents(Session.load(session.session_id, tmp_path).read_transcript()) == (
        expected + ["new", "tail"]
    )


@pytest.mark.parametrize("reordered", [False, True])
def test_rewind_uses_summary_only_if_all_covered_rows_survive(tmp_path, clock, reordered):
    session = Session.create(tmp_path)
    say(session, "first", "private text", "anchor", "later", "tail")
    session.compact("summary with private text", keep_recent=3)
    session.compact("latest summary", keep_recent=1)
    if reordered:
        archive = session._daily_history_path()
        rows = archive.read_bytes().splitlines(keepends=True)
        archive.write_bytes(b"".join([rows[0], rows[3], *rows[1:3], *rows[4:]]))

    session.rewind_to(index_of(session, "later"))
    session = Session.load(session.session_id, tmp_path)
    assert ("summary with private text" in str(session.get_messages_for_llm())) == (not reordered)
    expected = ["first"] if reordered else ["first", "private text", "anchor"]
    assert contents(session.read_transcript()) == expected


@pytest.mark.parametrize("coverage", ["covered", "boundary", "tied", "unreadable", "missing"])
def test_drop_invalidates_only_summaries_that_may_cover_the_record(tmp_path, clock, coverage):
    session = Session.create(tmp_path)
    say(session, "earlier", "older tail")
    session.compact("unaffected summary", keep_recent=1)
    if coverage == "tied":
        say(session, "covered twin", "remove", timestamp=clock.now().isoformat())
    else:
        say(session, "covered", "remove")
    say(session, "keep", "tail")
    session.compact("latest summary", keep_recent=3)
    if coverage in ("unreadable", "missing"):
        live = session._read_history()
        if coverage == "missing":
            del live[0]["covers_before"]
        else:
            live[0]["covers_before"] = "unknown"
        session._write_history(live)
        archive = session._daily_history_path()
        lines = archive.read_text(encoding="utf-8").splitlines()
        lines[-1] = json.dumps(live[0])
        archive.write_text("\n".join(lines) + "\n", encoding="utf-8")

    selected = "covered" if coverage == "covered" else "remove"
    assert session.drop_history_records([index_of(session, selected)]) == 1
    session = Session.load(session.session_id, tmp_path)
    retain_latest = coverage == "boundary"
    assert ("latest summary" in str(session.get_messages_for_llm())) == retain_latest
    assert ("latest summary" in str(session.read_transcript())) == retain_latest
    assert selected not in contents(session.read_transcript())

    session.rewind_to(index_of(session, "tail"))
    summary = "latest summary" if retain_latest else "unaffected summary"
    assert summary in str(session.get_messages_for_llm())
    assert selected not in contents(session.read_transcript())


@pytest.mark.parametrize(
    "torn", [b"", b'{"value":"\xf0\x9f', b'{"value":"partial"', b'{"value":"complete"}'],
)
@pytest.mark.parametrize("compacted", [False, True])
def test_legacy_clear_after_interrupted_row(tmp_path, clock, torn, compacted):
    session = Session.create(tmp_path)
    say(session, "cleared text", "old tail")
    session.compact("cleared summary", keep_recent=1)
    archive = session._daily_history_path()
    old_bytes = archive.read_bytes()
    session.clear()
    marker = archive.read_bytes()[len(old_bytes):]
    archive.write_bytes(old_bytes + torn + marker)
    say(session, "new", "keep", "tail")
    if compacted:
        session.compact("fresh summary", keep_recent=2)
    session = Session.load(session.session_id, tmp_path)

    before = archive.read_bytes(), session._history_path.read_bytes()
    if torn:
        with pytest.raises(OSError):
            session.read_transcript()
        with pytest.raises(OSError):
            session.rewind_to(1)
        assert (archive.read_bytes(), session._history_path.read_bytes()) == before
    else:
        point = index_of(session, "tail")
        session.rewind_to(point)
        assert "new" in contents(session.read_transcript())
        assert "cleared text" not in str(session.get_messages_for_llm())
        assert "cleared summary" not in str(session.get_messages_for_llm())
        assert "cleared text" not in contents(session.read_transcript())


@pytest.mark.parametrize("as_text", [False, True])
def test_history_drop_inside_message_is_ordinary_content(tmp_path, clock, as_text):
    session = Session.create(tmp_path)
    marker = {
        "timestamp": clock.now().isoformat(), "type": "history_drop",
        "before": clock.now().isoformat(),
    }
    content = json.dumps(marker) if as_text else marker
    say(session, "previous", content, "tail")
    session.compact("summary", keep_recent=1)

    assert contents(session.read_transcript()) == ["previous", content, "tail"]
    session.rewind_to(index_of(session, "tail"))
    assert contents(session.read_transcript()) == ["previous", content]


@pytest.mark.parametrize("legacy", [False, True])
def test_selective_drop_after_interrupted_row(tmp_path, clock, legacy):
    session = Session.create(tmp_path)
    say(session, "private text", "keep", "tail")
    session.compact("private summary", keep_recent=2)
    archive = session._daily_history_path()
    torn = b'{"value":"\xf0\x9f'
    if not legacy:
        with archive.open("ab") as stream:
            stream.write(torn)
    before_drop = archive.read_bytes()
    assert session.drop_history_records([index_of(session, "private text")]) == 1
    if legacy:
        marker = json.loads(archive.read_bytes()[len(before_drop):])
        marker_bytes = json.dumps(marker, sort_keys=True).encode() + b"\n"
        archive.write_bytes(before_drop + torn + marker_bytes)
    session = Session.load(session.session_id, tmp_path)

    if legacy:
        with pytest.raises(OSError):
            session.read_transcript()
        with pytest.raises(OSError):
            session.rewind_to(1)
    else:
        assert contents(session.read_transcript()) == ["keep", "tail"]
        assert "private summary" not in str(session.get_messages_for_llm())
        assert torn in archive.read_bytes()


@pytest.mark.parametrize("case", ["keep", "known_turn", "full", "single", "double", "later"])
def test_rewind_respects_legacy_summary_drop(tmp_path, clock, case):
    session = Session.create(tmp_path)
    say(session, "first", "second", "anchor", "keep", "last old turn")
    original_text = "synthetic summary " + "🐯" * 700 + " original ending"
    session.compact(original_text, keep_recent=3)
    live = session._read_history()
    full = live[0]
    removed = full
    if case in {"single", "double", "later"}:
        removed = session._trim_record(removed, 400)
    if case == "double":
        removed = session._trim_record(removed, 300)
    if case == "known_turn":
        removed = live[-1]
    if case != "keep":
        # Older versions recorded only the digest of the displayed copy and
        # never archived its shortened form.
        session._append_archive_record({
            "timestamp": clock.now().isoformat(),
            "type": "history_drop", "digests": [session_module._record_digest(removed)],
        })
        session._write_history(live[:-1] if case == "known_turn" else live[1:])

    say(session, "later a", "later b", "later c")
    if case == "later":
        session.compact("verified later summary", keep_recent=2)
        say(session, "later d")
    session.compact("latest summary", keep_recent=1)
    session = Session.load(session.session_id, tmp_path)
    session.rewind_to(index_of(session, "later b" if case == "later" else "anchor"))
    reopened = Session.load(session.session_id, tmp_path)
    assert contents(reopened.read_transcript())[:2] == ["first", "second"]
    context = str(reopened.get_messages_for_llm())
    assert (original_text in context) == (case in {"keep", "known_turn"})
    assert ("verified later summary" in context) == (case == "later")


def test_repeated_rewind_retains_summary_after_known_legacy_drop(tmp_path, clock):
    session = Session.create(tmp_path)
    say(session, "first", "second", "anchor", "keep")
    session.compact("retained older summary", keep_recent=2)
    say(session, "before drop", "after drop")
    session.compact("removed newer summary", keep_recent=1)
    removed, tail = session._read_history()
    session._append_archive_record({
        "timestamp": clock.now().isoformat(),
        "type": "history_drop",
        "digests": [session_module._record_digest(removed)],
    })
    session._write_history([tail])
    say(session, "resume")
    session.compact("latest", keep_recent=1)
    session.rewind_to(index_of(session, "anchor"))
    assert "retained older summary" in str(session.get_messages_for_llm())
    assert b"removed newer summary" not in session._daily_history_path().read_bytes()

    session = Session.load(session.session_id, tmp_path)
    say(session, "continue", "tail")
    session.compact("latest", keep_recent=1)
    session.rewind_to(index_of(session, "continue"))
    session = Session.load(session.session_id, tmp_path)
    assert "retained older summary" in str(session.get_messages_for_llm())
    assert "removed newer summary" not in str(session.get_messages_for_llm())
