from datetime import datetime
import json

import pytest

from emrg import session as session_module
from emrg.session import Session


def _append(session, number, size=1):
    session.append_message(dict(type="message", role="user", content=str(number) * size,
                                timestamp=f"2026-01-01T00:00:{number:02}"))


def _rewind_to(session, content):
    index = next(i for i, row in enumerate(session.read_transcript()) if row["content"] == content)
    session.rewind_to(index)


@pytest.mark.parametrize("case", [
    "current", "legacy", "legacy-no-id", "ambiguous", "missing-original", "dropped-original",
])
def test_truncated_summary_survives_two_rewinds(tmp_path, monkeypatch, case):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 2, tzinfo=tz)

    monkeypatch.setattr(session_module, "datetime", FixedClock)
    monkeypatch.setattr(Session, "_daily_history_path",
                        lambda self: self._history_dir() / "history_260101.jsonl")
    session = Session.create(tmp_path)
    for number in range(8):
        _append(session, number, 12000 if number < 3 else 1)

    full = "original:" + "x" * 4000 + ":KEPT"
    discarded = full[:-4] + "GONE"
    session.compact(full, keep_recent=5, max_tail_chars=8192)
    _rewind_to(session, "4")
    original, = session._archive_records()[3]

    # Store a competing summary on another archive day. Timestamp, ID, length
    # and retained prefix all agree, but its unseen suffix is different.
    if case not in ("legacy", "legacy-no-id"):
        other_day = session._history_dir() / "history_260102.jsonl"
        other_day.write_text(json.dumps({**original, "content": discarded}) + "\n", encoding="utf-8")
    else:
        session._append_archive_record({**original, "content": discarded + "!"})

    _append(session, 8, 40000)
    session.compact("", keep_recent=5, max_tail_chars=8192)
    if case == "current":
        first_cut = session._read_history()[1]["content"]
        session.compact("", keep_recent=5, max_tail_chars=3500)
        assert len(session._read_history()[2]["content"]) < len(first_cut)

    history = session._read_history()
    shortened = next(row for row in history if row.get("truncated") is True and row["type"] == "summary"
                     and row["content"].startswith("original:"))
    if case in ("legacy", "legacy-no-id", "ambiguous"):
        # This is the on-disk format before the archive source was recorded.
        shortened.pop("untrimmed_summary_digest", None)
        if case == "legacy-no-id":
            shortened.pop("compact_id")
            day = session._daily_history_path()
            rows = [json.loads(line) for line in day.read_text(encoding="utf-8").splitlines()]
            for row in rows:
                if row.get("compact_id") == original["compact_id"]:
                    row.pop("compact_id")
            day.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            original.pop("compact_id")
        session._write_history(history)
    if case == "missing-original":
        day = session._daily_history_path()
        lines = day.read_text(encoding="utf-8").splitlines(keepends=True)
        day.write_text("".join(line for line in lines if json.loads(line).get("content") != full),
                       encoding="utf-8")
    if case == "dropped-original":
        session._note_dropped_records([original])

    session = Session.load(session.session_id, tmp_path)
    _rewind_to(session, "3")
    session = Session.load(session.session_id, tmp_path)
    assert session._read_history() == [shortened]
    expected_archive = original if case in ("current", "legacy", "legacy-no-id") else shortened
    assert session._archive_records()[3] == [expected_archive]

    for number in range(9, 15):
        _append(session, number)
    session.compact("later", keep_recent=5, max_tail_chars=8192)
    _rewind_to(session, "9")

    def forbid_archive_scan(*_args):
        pytest.fail("reopening a session read its archive")

    with monkeypatch.context() as guarded:
        guarded.setattr(Session, "_archive_records", forbid_archive_scan)
        session = Session.load(session.session_id, tmp_path)
        messages = session.get_messages_for_llm()

    assert messages == [{
        "role": "user",
        "content": "[Previous conversation summary]\n" + expected_archive["content"],
    }]
    assert session._archive_records()[3] == [expected_archive]
