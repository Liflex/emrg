"""The session inbox file: one line per unread letter, and the file is the only state.

What a reader and a writer of ``<session dir>/inbox.jsonl`` must keep:

* a row is one letter, keyed by ``request_id`` — appending the same id again is refused
  rather than duplicated, because a retry is not a second letter;
* the whole file is rewritten through one atomic replace at mode 0o644, and a rewrite
  that fails says so instead of quietly dropping a letter;
* a line that does not parse is kept verbatim by every rewrite: the file is the
  letter's receipt, and a reader must not delete what it could not read;
* positions are counted now, from the file's own order — there is no stored position
  that could go stale after a removal.

No daemon and no session: every call names a `tmp_path` directory.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from emrg.server import atomic, inbox as inbox_mod
from emrg.server.inbox import (
    INBOX_FILENAME,
    INBOX_MODE,
    InboxNotRegular,
    InboxUnwritable,
    append_row,
    clear_rows,
    drop_touched,
    earliest_touched,
    inbox_path,
    mark_all_touched,
    queue_view,
    read_rows,
    remove_row,
)


def _row(request_id: str, prompt: str = "", **extra) -> dict:
    """One letter in the shape the daemon writes."""
    return {
        "request_id": request_id,
        "prompt": prompt or f"prompt {request_id}",
        "images": None,
        "sandbox": None,
        "tools": None,
        "timestamp": "2026-12-24T20:00:00",
        "sender": "sender-address",
        "recipient": "recipient-address",
        "input_history": True,
        "touched": False,
        **extra,
    }


def _ids(rows: list[dict]) -> list[str]:
    return [row["request_id"] for row in rows]


# ── where it lives, and what an absent file means ─────────────────────────


def test_the_inbox_sits_in_the_session_directory(tmp_path):
    assert INBOX_FILENAME == "inbox.jsonl"
    assert inbox_path(tmp_path) == tmp_path / "inbox.jsonl"


def test_a_missing_file_reads_as_empty_and_is_not_created(tmp_path):
    path = inbox_path(tmp_path)

    assert read_rows(path) == []
    assert queue_view(path) == []
    assert earliest_touched(path) is None
    assert drop_touched(path) == 0
    assert mark_all_touched(path) == 0
    assert clear_rows(path) == 0
    assert not path.exists(), "reading an inbox nobody wrote yet created the file"


# ── writing one letter ────────────────────────────────────────────────────


def test_append_row_writes_the_row_and_reads_it_back(tmp_path):
    path = inbox_path(tmp_path)

    assert append_row(path, _row("r1", "first")) is True
    assert append_row(path, _row("r2", "second")) is True

    rows = read_rows(path)
    assert _ids(rows) == ["r1", "r2"]
    assert rows[0]["prompt"] == "first"


def test_appending_the_same_request_id_again_is_refused(tmp_path):
    """A retry is not a second letter: the id already in the file is the letter."""
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", "the original"))

    appended = append_row(path, _row("r1", "a retry"))

    assert appended is False
    rows = read_rows(path)
    assert _ids(rows) == ["r1"], f"the retry duplicated the letter: {rows}"
    assert rows[0]["prompt"] == "the original", "the retry overwrote the letter"


# ── the rewrite: atomic, and world readable like its neighbours ───────────


def test_a_rewrite_is_one_atomic_replace_at_0o644(tmp_path, monkeypatch):
    """The whole file goes through one atomic write; never appended to in place."""
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    calls: list[tuple[str, object, dict]] = []
    real = inbox_mod.atomic_write_bytes

    def spy(data, target, **kwargs):
        calls.append((data, target, kwargs))
        return real(data, target, **kwargs)

    monkeypatch.setattr(inbox_mod, "atomic_write_bytes", spy)
    append_row(path, _row("r2"))

    assert len(calls) == 1, f"one rewrite is one atomic write, got {len(calls)}"
    data, target, kwargs = calls[0]
    assert target == path
    assert kwargs.get("mode") == INBOX_MODE == 0o644
    assert data.count("\n") == 2, f"both rows must be in the rewritten file: {data!r}"
    # Windows has no POSIX permission bits: stat reports 0o666 for any writable file, so
    # the mode the write asked for is the portable claim there.
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert [p.name for p in tmp_path.iterdir()] == ["inbox.jsonl"], (
        "the temp file a rewrite wrote through was left behind"
    )


def test_a_failed_write_is_reported_and_leaves_the_file_as_it_was(tmp_path, monkeypatch):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    before = path.read_text(encoding="utf-8")

    def broken(data, target, **kwargs):
        raise OSError("disk is full")

    monkeypatch.setattr(inbox_mod, "atomic_write_bytes", broken)

    with pytest.raises(InboxUnwritable):
        append_row(path, _row("r2"))

    assert path.read_text(encoding="utf-8") == before
    assert _ids(read_rows(path)) == ["r1"]


# ── what a reader could not parse ─────────────────────────────────────────


def test_an_unparseable_line_survives_every_rewrite(tmp_path, caplog):
    """The file is the letter's receipt: a line nobody could read is kept verbatim."""
    path = inbox_path(tmp_path)
    junk = "this line is not json"
    no_id = '{"no_request_id": true}'
    path.write_text(
        f"{junk}\n{json.dumps(_row('r1'))}\n{no_id}\n", encoding="utf-8",
    )

    append_row(path, _row("r2"))
    mark_all_touched(path)
    remove_row(path, "r1")

    text = path.read_text(encoding="utf-8")
    assert junk in text, "a rewrite deleted a line it could not read"
    assert no_id in text, "a line without a request_id is not ours to drop either"
    assert _ids(read_rows(path)) == ["r2"], "the rows that do parse must be untouched"
    assert junk not in caplog.text
    assert no_id not in caplog.text


# ── marking, dropping, removing ───────────────────────────────────────────


def test_mark_all_touched_sets_the_flag_and_answers_the_count(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    append_row(path, _row("r2"))

    assert mark_all_touched(path) == 2

    assert all(row["touched"] is True for row in read_rows(path))
    assert earliest_touched(path)["request_id"] == "r1", (
        "the oldest marked row is the one a wake starts"
    )


def test_earliest_touched_is_the_oldest_marked_row_only(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", touched=False))
    append_row(path, _row("r2", touched=True))
    append_row(path, _row("r3", touched=True))

    assert earliest_touched(path)["request_id"] == "r2"


def test_drop_touched_removes_the_marked_rows_and_keeps_the_rest(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", touched=False))
    append_row(path, _row("r2", touched=True))
    append_row(path, _row("r3", touched=False))

    assert drop_touched(path) == 1

    assert _ids(read_rows(path)) == ["r1", "r3"]


def test_drop_touched_with_nothing_marked_answers_zero(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", touched=False))

    assert drop_touched(path) == 0
    assert _ids(read_rows(path)) == ["r1"]


def test_remove_row_removes_one_and_answers_whether_it_did(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    append_row(path, _row("r2"))

    assert remove_row(path, "r1") is True
    assert remove_row(path, "r1") is False

    assert _ids(read_rows(path)) == ["r2"]


def test_remove_row_with_a_sender_removes_only_that_senders_letter(tmp_path):
    """Only the sender of a letter may recall it, so the sender is part of the match."""
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", sender="someone-else"))

    assert remove_row(path, "r1", sender="me") is False
    assert _ids(read_rows(path)) == ["r1"], "another sender's letter was recalled"

    assert remove_row(path, "r1", sender="someone-else") is True
    assert read_rows(path) == []


def test_clear_rows_deletes_the_file_and_answers_the_count(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    append_row(path, _row("r2"))

    assert clear_rows(path) == 2

    assert not path.exists()
    assert read_rows(path) == []


# ── the view a client draws ────────────────────────────────────────────────


def test_queue_view_numbers_from_one_in_file_order(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", "first"))
    append_row(path, _row("r2", "second"))
    append_row(path, _row("r3", "third"))

    view = queue_view(path)

    assert [row["request_id"] for row in view] == ["r1", "r2", "r3"]
    assert [row["position"] for row in view] == [1, 2, 3]
    assert [row["preview"] for row in view] == ["first", "second", "third"]


def test_a_position_is_counted_now_so_a_removal_renumbers_the_queue(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1"))
    append_row(path, _row("r2"))
    append_row(path, _row("r3"))

    remove_row(path, "r1")

    assert [(row["request_id"], row["position"]) for row in queue_view(path)] == [
        ("r2", 1), ("r3", 2),
    ]


def test_a_preview_is_one_line_and_marks_where_it_was_cut(tmp_path):
    path = inbox_path(tmp_path)
    append_row(path, _row("r1", "line one\nline two"))
    append_row(path, _row("r2", "x" * 200))

    view = queue_view(path)

    assert view[0]["preview"] == "line one line two", (
        "a multi-line prompt must not break the summary row"
    )
    assert view[1]["preview"].endswith("…")
    assert view[1]["preview"][:-1] == "x" * 60


# ── a path that is not a regular file ─────────────────────────────────────


def test_a_directory_at_the_inbox_path_is_refused_not_read(tmp_path):
    path = inbox_path(tmp_path)
    path.mkdir()

    with pytest.raises(InboxNotRegular):
        read_rows(path)
    with pytest.raises(InboxNotRegular):
        append_row(path, _row("r1"))
    with pytest.raises(InboxNotRegular):
        queue_view(path)


_REWRITES = [
    pytest.param(lambda path: append_row(path, _row("new")), True, id="append"),
    pytest.param(mark_all_touched, 2, id="mark"),
    pytest.param(lambda path: remove_row(path, "old"), True, id="remove"),
    pytest.param(drop_touched, 1, id="drop"),
]


@pytest.mark.parametrize(("mutate", "answer"), _REWRITES)
def test_replace_failure_is_reported_and_can_be_retried(tmp_path, monkeypatch, mutate, answer):
    path = inbox_path(tmp_path)
    append_row(path, _row("old", touched=True))
    append_row(path, _row("waiting"))
    before = path.read_bytes()
    failure = PermissionError("destination is locked")
    attempts = []

    def deny_replace(source, target):
        scratch = Path(source)
        assert scratch.parent == path.parent
        assert scratch.is_file()
        assert target == path
        attempts.append(scratch)
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(atomic.os, "replace", deny_replace)
        assert append_row(path, _row("old")) is False
        assert remove_row(path, "missing") is False
        assert not attempts
        with pytest.raises(InboxUnwritable) as raised:
            mutate(path)

    assert raised.value.__cause__ is failure
    assert len(attempts) == 1
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == before
    assert mutate(path) == answer
    assert path.read_bytes() != before


def test_atomic_writer_keeps_its_default_replace_failure_behavior(tmp_path, monkeypatch):
    path = tmp_path / "data"
    path.write_text("before", encoding="utf-8")

    def deny_replace(source, target):
        raise PermissionError("destination is locked")

    monkeypatch.setattr(atomic.os, "replace", deny_replace)
    atomic.atomic_write_bytes("after", path)
    assert path.read_text(encoding="utf-8") == "before"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(("mutate", "answer"), [*_REWRITES, pytest.param(clear_rows, 2, id="clear")])
def test_torn_utf8_refuses_mutation_and_preserves_every_byte(tmp_path, mutate, answer):
    path = inbox_path(tmp_path)
    append_row(path, _row("old", touched=True))
    append_row(path, _row("waiting"))
    valid = path.read_bytes()
    torn = valid + b'{"prompt":"\xf0\x9f'
    path.write_bytes(torn)

    assert read_rows(path) == []
    with pytest.raises(InboxUnwritable, match="could not read"):
        mutate(path)
    assert path.read_bytes() == torn
    assert list(tmp_path.iterdir()) == [path]

    path.write_bytes(valid)
    assert mutate(path) == answer


@pytest.mark.parametrize("stage", ["stat", "read"])
def test_unreadable_file_is_not_treated_as_missing(tmp_path, monkeypatch, stage):
    path = inbox_path(tmp_path)
    append_row(path, _row("old"))
    before = path.read_bytes()

    def deny_read(*args, **kwargs):
        raise PermissionError("access denied")

    with monkeypatch.context() as patch:
        if stage == "stat":
            patch.setattr(inbox_mod, "non_regular_kind", deny_read)
        else:
            patch.setattr(Path, "read_text", deny_read)
        assert read_rows(path) == []
        with pytest.raises(InboxUnwritable, match="could not read"):
            append_row(path, _row("new"))

    assert path.read_bytes() == before
    assert append_row(path, _row("new")) is True
    assert _ids(read_rows(path)) == ["old", "new"]


@pytest.mark.parametrize("archive_length", [268, 269])
@pytest.mark.parametrize("marker", ["", "\U0001f341"], ids=["ascii", "non-bmp"])
def test_scratch_path_fits_at_long_windows_archive_lengths(
    tmp_path, monkeypatch, archive_length, marker,
):
    def windows_length(path):
        return len(str(path).encode("utf-16-le")) // 2

    archive_tail = "/history/history_000000.jsonl"
    padding = archive_length - windows_length(tmp_path) - 1 - windows_length(marker) - len(archive_tail)
    if padding < 1:
        pytest.skip("test directory is already too long")
    session_dir = tmp_path / (marker + "x" * padding)
    assert windows_length(session_dir / archive_tail.lstrip("/")) == archive_length
    path = inbox_path(session_dir)
    replace = atomic.os.replace

    def check_replace(source, target):
        assert Path(source).parent == session_dir
        assert windows_length(source) < 260
        replace(source, target)

    monkeypatch.setattr(atomic.os, "replace", check_replace)
    assert append_row(path, _row("r1")) is True
    assert _ids(read_rows(path)) == ["r1"]
    assert list(session_dir.iterdir()) == [path]
