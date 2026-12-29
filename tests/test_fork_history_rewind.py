from datetime import datetime, timedelta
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


@pytest.fixture
def history_clock(monkeypatch):
    class Clock(datetime):
        instant = datetime(2026, 1, 1)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.replace(tzinfo=tz)

    monkeypatch.setattr(session_module, "datetime", Clock)
    return Clock


@pytest.mark.parametrize("poison", ["none", "before-marker", "missing-written",
                                   "at-clear", "missing-coverage", "pre-clear-coverage", "live"])
def test_rewind_uses_only_summaries_from_after_last_clear(tmp_path, history_clock, poison):
    clock = history_clock
    session = Session.create(tmp_path)

    def say(content):
        clock.instant += timedelta(seconds=1)
        session.append_message(dict(type="message", role="user", content=content))

    say("old turn")
    say("old tail")
    session.compact("old summary", keep_recent=1)
    assert session.drop_history_records([0]) == 1
    clock.instant += timedelta(days=1)
    session.clear()
    say("between clears")
    say("middle tail")
    session.compact("middle summary", keep_recent=1)
    old = session._read_history()[0]

    clock.instant += timedelta(days=1)
    clear_at = clock.instant.isoformat()
    boundary = (clock.instant + timedelta(seconds=4)).isoformat()
    stale = dict(old, content="poison summary", timestamp=boundary, covers_before=boundary)
    if poison == "before-marker":
        session._append_archive_record(stale)
    session.clear()
    for number in range(4):
        say(f"new {number}")
    if poison == "missing-written":
        session._append_archive_record(dict(stale, timestamp="unknown"))
    invalid_live = {
        "at-clear": dict(stale, timestamp=clear_at, covers_before=clear_at),
        "missing-coverage": dict(stale, covers_before=None),
        "pre-clear-coverage": dict(stale, covers_before=old["covers_before"]),
    }.get(poison)
    if invalid_live is not None:
        session._append_archive_record(invalid_live)
    session.compact("safe summary", keep_recent=2)
    if poison == "live" or invalid_live is not None:
        session._write_history([invalid_live or stale, *session._read_history()[1:]])
    else:
        clock.instant += timedelta(days=1)
        for number in range(4, 8):
            say(f"new {number}")
        session.compact("too recent", keep_recent=2)

    session = Session.load(session.session_id, tmp_path)
    _rewind_to(session, "new 3")
    session = Session.load(session.session_id, tmp_path)
    assert [r["content"] for r in session.read_transcript()] == [
        "new 0", "new 1", "safe summary", "new 2",
    ]
    assert [m["content"] for m in session.get_messages_for_llm()] == [
        "[Previous conversation summary]\nsafe summary", "[2026-01-03 00:00] new 2",
    ]
    assert session._archive_records()[2] == clear_at
    assert [s["content"] for s in session._archive_records()[3]] == ["safe summary"]


@pytest.mark.parametrize("removed", ["covered-turn", "undated-turn", "later-turn", "summary", "shortened", "legacy"])
def test_rewind_cannot_recover_content_removed_by_a_drop(tmp_path, history_clock, removed):
    clock = history_clock
    session = Session.create(tmp_path)

    def say(number):
        clock.instant += timedelta(seconds=1)
        timestamp = "" if number == 1 and removed == "undated-turn" else clock.instant.isoformat()
        session.append_message(dict(type="message", role="user", content=f"turn {number}", timestamp=timestamp))

    for number in range(6):
        say(number)
    original = "synthetic removed summary " + "x" * 800
    session.compact(original, keep_recent=2)
    target = {"covered-turn": "turn 1", "undated-turn": "turn 1", "later-turn": "turn 5"}.get(removed, original)
    if removed in {"shortened", "legacy"}:
        session.compact("intermediate", keep_recent=5, max_tail_chars=810)
        live = session._read_history()
        shortened = live[1]
        assert shortened["truncated"] is True
        if removed == "legacy":
            shortened.pop("untrimmed_summary_digest")
            session._write_history(live)
        target = shortened["content"]

    index = next(i for i, row in enumerate(session.read_transcript()) if row["content"] == target)
    assert session.drop_history_records([index]) == 1
    for number in range(6, 9):
        say(number)
    session.compact("later", keep_recent=1)
    session = Session.load(session.session_id, tmp_path)
    _rewind_to(session, "turn 4")
    session = Session.load(session.session_id, tmp_path)

    expected = [f"turn {number}" for number in range(4)
                if number != 1 or removed not in {"covered-turn", "undated-turn"}]
    display = list(expected)
    if removed == "later-turn":
        display.append(original)
        expected = ["[Previous conversation summary]\n" + original]
    assert [r["content"] for r in session.read_transcript()] == display
    expected_context = (expected if removed == "later-turn" else
                        ["[2026-01-01 00:00] " + text for text in expected])
    assert [m["content"] for m in session.get_messages_for_llm()] == expected_context


@pytest.mark.parametrize("extra_compactions", [1, 2])
def test_upgraded_legacy_summary_keeps_full_unicode_source(tmp_path, history_clock, extra_compactions):
    history_clock.instant = datetime(2026, 1, 2)
    session = Session.create(tmp_path)
    full = "старое начало " + "👁" * 3950 + " конец"
    for number in range(8):
        _append(session, number)
    session.compact(full, keep_recent=5)
    _rewind_to(session, "4")
    _append(session, 8)
    session.compact("trim first", keep_recent=5, max_tail_chars=8192)
    legacy_history = session._read_history()
    legacy = legacy_history[1]
    assert legacy["type"] == "summary" and legacy["truncated"] is True
    legacy.pop("untrimmed_summary_digest")
    session._write_history(legacy_history)

    session = Session.load(session.session_id, tmp_path)
    for step in range(extra_compactions):
        session.compact(f"trim after upgrade {step}", keep_recent=5, max_tail_chars=8192)
    _rewind_to(session, "3")
    session = Session.load(session.session_id, tmp_path)
    assert [row["content"] for row in session._archive_records()[3]] == [full]

    for number in range(9, 15):
        _append(session, number)
    session.compact("later", keep_recent=5, max_tail_chars=8192)
    _rewind_to(session, "9")
    session = Session.load(session.session_id, tmp_path)
    assert [m["content"] for m in session.get_messages_for_llm()] == [
        "[Previous conversation summary]\n" + full,
    ]


@pytest.mark.parametrize("extra_compaction", [False, True])
@pytest.mark.parametrize("operation", ["keep", "keep-collision", "drop-collision", "drop-direct-or-repeated"])
def test_repeated_legacy_truncation_survives_upgrade_or_stays_dropped(
    tmp_path, history_clock, monkeypatch, extra_compaction, operation,
):
    history_clock.instant = datetime(2026, 1, 2)
    session = Session.create(tmp_path)
    full = "Сводка " + "👁" * 3950 + " источник A"
    direct_or_repeated = operation == "drop-direct-or-repeated"
    drop = operation.startswith("drop")
    collision = full + " и другой конец" if direct_or_repeated else full[:-1] + "B"
    for number in range(8):
        _append(session, number)
    session.compact(full, keep_recent=5)
    _rewind_to(session, "4")
    original, = session._archive_records()[3]
    if operation != "keep":
        session._append_archive_record({**original, "content": collision})
    _append(session, 8)

    def legacy_fit_tail(self, recent, max_tail_chars):
        share = max(1, max_tail_chars // len(recent))
        return [
            self._trim_record(row, share) if self._record_chars(row) > share else row
            for row in recent
        ]

    with monkeypatch.context() as legacy:
        legacy.setattr(Session, "_fit_tail", legacy_fit_tail)
        for budget in (8192,) if direct_or_repeated else (8192, 6000, 5000):
            session.compact("", keep_recent=5, max_tail_chars=budget)
    session = Session.load(session.session_id, tmp_path)
    if extra_compaction:
        session.compact("", keep_recent=5, max_tail_chars=4096)
    shortened = next(row for row in session._read_history()
                     if row.get("truncated") and row["content"].startswith("Сводка"))
    assert len(shortened["content"]) < len(full)
    expected_source = full if operation == "keep" else shortened["content"]
    if drop:
        position = next(i for i, row in enumerate(session.read_transcript()) if row == shortened)
        assert session.drop_history_records([position]) == 1
    else:
        _rewind_to(session, "3")
        session = Session.load(session.session_id, tmp_path)
        assert session._read_history() == [shortened]
        assert [row["content"] for row in session._archive_records()[3]] == [expected_source]

    for number in range(9, 15):
        _append(session, number)
    session.compact("later", keep_recent=5)
    _rewind_to(session, "3" if drop else "9")
    session = Session.load(session.session_id, tmp_path)
    if drop:
        assert [row["content"] for row in session.read_transcript()] == ["0", "1", "2"]
        assert [m["content"] for m in session.get_messages_for_llm()] == [
            f"[2026-01-01 00:00] {n}" for n in range(3)
        ]
    else:
        assert [m["content"] for m in session.get_messages_for_llm()] == [
            "[Previous conversation summary]\n" + expected_source,
        ]


def test_legacy_rewind_keeps_only_the_bounded_copy_when_notices_overlap(tmp_path, history_clock):
    history_clock.instant = datetime(2026, 1, 2)
    session = Session.create(tmp_path)
    full = "synthetic origin " + "x" * 1000
    for number in range(8):
        _append(session, number)
    session.compact(full, keep_recent=5)
    _rewind_to(session, "4")
    original, tail = session._read_history()
    first = session._trim_record(original, 300)
    bounded = session._trim_record(first, 299)
    notice = "\n\n[truncated on compaction: "
    assert len(bounded["content"].rsplit(notice, 1)[0]) > len(first["content"].rsplit(notice, 1)[0])
    session._write_history([bounded, tail])

    _rewind_to(session, "3")
    session = Session.load(session.session_id, tmp_path)
    assert session._read_history() == [bounded]
    assert session._archive_records()[3] == [bounded]


@pytest.mark.parametrize("case", [
    "same-day", "mixed", "duplicate-clear", "clear-after-merge", "destination-clear",
])
def test_same_day_clear_survives_archive_migration_and_rewind(tmp_path, history_clock, case):
    clock = history_clock
    session = Session.create(tmp_path)

    def say(content):
        clock.instant += timedelta(seconds=1)
        session.append_message({"type": "message", "role": "user", "content": content})

    def fresh_batch(prefix):
        for number in range(8):
            say(f"{prefix} {number}")
        session.compact(f"{prefix} summary", keep_recent=5)
        session.compact(f"{prefix} late summary", keep_recent=1)

    say("old before clear")
    say("old tied with clear")
    if case != "same-day":
        clock.instant += timedelta(seconds=1)
    future = (clock.instant + timedelta(seconds=2)).isoformat()
    stale = {
        "type": "summary", "content": "old future summary", "timestamp": future,
        "covers_before": future, "compact_id": "c_001",
    }
    session._append_archive_record(stale)
    session.clear()
    daily = session._daily_history_path()
    legacy = daily.parent.parent / daily.name
    if case == "destination-clear":
        legacy.write_text(json.dumps(stale) + "\n", encoding="utf-8")
    elif case != "same-day":
        daily.rename(legacy)
        if case == "duplicate-clear":
            # The destination already contains the same cutoff, so the legacy
            # summary is appended but the marker is deduplicated.
            daily.write_bytes(legacy.read_bytes().splitlines(keepends=True)[-1])
        else:
            session._append_archive_record({**stale, "content": "old unconfirmed summary"})
    fresh_batch("first")
    if case != "same-day":
        legacy_bytes = legacy.read_bytes()
        original_lines = list(dict.fromkeys(daily.read_bytes().splitlines() + legacy_bytes.splitlines()))
    session = Session.load(session.session_id, tmp_path)
    assert not legacy.exists()
    if case != "same-day":
        merged = daily.read_bytes()
        original_set = set(original_lines)
        assert [line for line in merged.splitlines() if line in original_set] == original_lines
        # A retry after publishing the destination but before unlinking the source.
        legacy.write_bytes(legacy_bytes)
        session = Session.load(session.session_id, tmp_path)
        assert not legacy.exists()
        assert daily.read_bytes() == merged
    assert [row["content"] for row in session.read_transcript()][:7] == [
        f"first {n}" for n in range(7)
    ]

    prefix = "first"
    if case == "clear-after-merge":
        session.clear()
        prefix = "second"
        fresh_batch(prefix)
    # The earlier boundary would accept the stale summary based on timestamps
    # alone. The genuine compacted summary covers three turns.
    no_summary = case in ("duplicate-clear", "destination-clear")
    point = 2 if no_summary else 3
    _rewind_to(session, f"{prefix} {point}")
    session = Session.load(session.session_id, tmp_path)
    kept = [f"{prefix} {n}" for n in range(point)]
    if no_summary:
        context = [f"[2026-01-01 00:00] {text}" for text in kept]
    else:
        kept.append(f"{prefix} summary")
        context = [f"[Previous conversation summary]\n{prefix} summary"]
    assert [row["content"] for row in session.read_transcript()] == kept
    assert [message["content"] for message in session.get_messages_for_llm()] == context


@pytest.mark.parametrize("case", [
    "current", "legacy", "legacy-no-id", "ambiguous", "missing-original",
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


def test_rewind_rejects_live_variant_of_dropped_original(tmp_path, history_clock):
    session = Session.create(tmp_path)
    full = "removed summary " + "x" * 800
    for number in range(6):
        history_clock.instant += timedelta(seconds=1)
        session.append_message(dict(type="message", role="user", content=f"turn {number}"))
    session.compact(full, keep_recent=2)
    original, = session._archive_records()[3]
    live = session._read_history()
    shortened, = session._fit_tail(live[:1], 300)
    session._write_history([shortened, *live[1:]])
    assert shortened["content"].startswith("removed summary")
    session._note_dropped_records([original])

    session = Session.load(session.session_id, tmp_path)
    _rewind_to(session, "turn 4")
    session = Session.load(session.session_id, tmp_path)
    assert [r["content"] for r in session.read_transcript()] == [
        "turn 0", "turn 1", "turn 2", "turn 3",
    ]
    assert [m["content"] for m in session.get_messages_for_llm()] == [
        f"[2026-01-01 00:00] turn {number}" for number in range(4)
    ]
    assert session._archive_records()[3] == []
