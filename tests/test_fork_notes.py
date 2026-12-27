from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from shutil import copyfile
import sqlite3

import pytest

from emrg.fork.notes import Notes


def act(notes, action, project="alpha", **request):
    return notes.act(project, {"action": action, **request})


@pytest.mark.parametrize("boundary, before", [
    ("_reserve", True), ("_reserve", False), ("_store", False), ("_confirm", False),
])
def test_retry_each_boundary(tmp_path, monkeypatch, boundary, before):
    notes = Notes(tmp_path, "local")
    for number in range(1, 17):
        assert notes.put("alpha", f"seed-{number}", "owner", "seed") == number

    original = getattr(notes, boundary)

    def interrupt(*args):
        if not before:
            original(*args)
        raise InterruptedError("simulated process interruption")

    monkeypatch.setattr(notes, boundary, interrupt)
    with pytest.raises(InterruptedError):
        notes.put("alpha", "same-event", "owner", "review it", sid="chat", message="m1")

    notes = Notes(tmp_path, "local")
    recovered = notes.recover()
    if before:
        assert 17 not in recovered
    else:
        assert recovered[17] == ("pending" if boundary == "_reserve" else "open")

    for _ in range(2):
        assert notes.put("alpha", "same-event", "owner", "review it", sid="chat", message="m1") == 17
    note = act(notes, "get", id=17)["note"]
    assert (note["text"], note["sid"], note["message"]) == ("review it", "chat", "m1")
    with pytest.raises(ValueError):
        notes.put("alpha", "same-event", "owner", "changed", sid="chat", message="m1")
    assert act(notes, "add", rid="same-event", text="changed") == {"status": "conflict"}

    assert notes.put("alpha", "next", "agent", "observation") == 18
    assert act(notes, "cancel", id=18, version=1, rid="cancel")["status"] == "ok"
    with closing(sqlite3.connect(notes.queue_path)) as db, db:
        db.execute("DELETE FROM notes WHERE id = 17")
    notes = Notes(tmp_path, "local")
    recovered = notes.recover()
    assert (recovered[17], recovered[18]) == ("missing", "cancelled")
    assert notes.put("alpha", "same-event", "owner", "review it", sid="chat", message="m1") == 17
    assert act(notes, "get", id=17) == {"status": "missing"}
    assert act(notes, "list", "beta") == {"status": "ok", "notes": []}


def test_actions_scope_retries_and_deletion(tmp_path):
    notes = Notes(tmp_path, "local")
    note = act(notes, "add", rid="add", text="private body", source="agent")["note"]
    assert (note["id"], note["version"], note["source"]) == (1, 1, "owner")
    assert act(notes, "add", "beta", rid="add", text="other body")["note"]["id"] == 2
    assert act(Notes(tmp_path, "other"), "list") == {"status": "ok", "notes": []}
    for action, request in [("get", {"id": 1}), ("delete", {"id": 1, "version": 1, "rid": "x"})]:
        assert act(notes, action, "beta", **request) == {"status": "missing"}

    append = {"id": 1, "version": 1, "rid": "append", "text": "private addition"}
    added = act(notes, "append", **append)
    assert added == act(Notes(tmp_path, "local"), "append", **append)
    assert added["note"]["text"] == "private body\nprivate addition"
    assert act(notes, "append", **{**append, "text": "changed"}) == {"status": "conflict"}
    assert act(notes, "now", id=1, version=2, rid="add") == {"status": "conflict"}
    assert act(notes, "now", id=1, version=1, rid="old")["status"] == "stale"

    for version, (action, state) in enumerate([
        ("now", "prioritized"), ("defer", "deferred"), ("forbid", "forbidden"),
        ("cancel", "cancelled"),
    ], start=2):
        request = {"id": 1, "version": version, "rid": action}
        updated = act(notes, action, **request)
        assert (updated["note"]["state"], updated["note"]["version"]) == (state, version + 1)
        assert act(notes, action, **request) == updated
    assert "private" not in repr(updated["note"]["history"])
    assert notes.recover() == {1: "cancelled", 2: "open"}

    delete = {"id": 1, "version": 6, "rid": "delete"}
    assert act(notes, "delete", **delete) == {"status": "ok"}
    notes = Notes(tmp_path, "local")
    assert act(notes, "delete", **delete) == {"status": "ok"}
    assert act(notes, "append", **append) == {"status": "missing"}
    assert notes.put("alpha", "add", "owner", "private body") == 1
    assert act(notes, "add", rid="add", text="private body") == {"status": "missing"}
    assert act(notes, "list") == {"status": "ok", "notes": []}
    assert notes.recover() == {1: "deleted", 2: "open"}
    for path in (notes.queue_path, notes.receipts_path):
        assert b"private" not in path.read_bytes()


def test_parallel_repeat_and_competing_edits(tmp_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        def put(_):
            return Notes(tmp_path, "local").put("alpha", "same", "owner", "note")

        numbers = list(pool.map(put, range(16)))
        assert set(numbers) == {1}
        notes = Notes(tmp_path, "local")

        def append(rid):
            return act(notes, "append", id=1, version=1, rid=rid, text=rid)["status"]

        assert sorted(pool.map(append, ["one", "two"])) == ["ok", "stale"]

        def replay(_):
            return act(notes, "append", id=1, version=2, rid="repeat", text="added once")

        results = list(pool.map(replay, range(8)))
        assert all(result == results[0] for result in results)
    note = act(notes, "get", id=1)["note"]
    assert note["version"] == 3
    assert note["text"].count("added once") == 1


def test_full_queue_and_missing_receipts(tmp_path, monkeypatch):
    notes = Notes(tmp_path, "local")
    original = notes._transaction
    text = "note " * 10000

    @contextmanager
    def full():
        with original() as db:
            pages = db.execute("PRAGMA queue.page_count").fetchone()[0]
            db.execute(f"PRAGMA queue.max_page_count = {pages}")
            yield db

    with monkeypatch.context() as patch:
        patch.setattr(notes, "_transaction", full)
        with pytest.raises(sqlite3.OperationalError) as error:
            act(notes, "add", rid="add", text=text)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert notes.recover() == {1: "pending"}
    assert act(notes, "list") == {"status": "ok", "notes": []}
    assert act(notes, "add", rid="add", text=text)["note"]["id"] == 1

    notes.receipts_path.rename(notes.receipts_path.with_suffix(".offline"))
    queue_before = notes.queue_path.read_bytes()
    for put in (lambda: notes.put("alpha", "late", "owner", "new"), lambda: Notes(tmp_path, "local")):
        with pytest.raises(sqlite3.OperationalError):
            put()
    assert notes.queue_path.read_bytes() == queue_before
    assert not notes.receipts_path.exists()


def test_restored_deleted_data_and_foreign_queue(tmp_path):
    notes = Notes(tmp_path, "local")
    notes.put("alpha", "add", "owner", "local private content")
    backup = tmp_path / "backup.sqlite3"
    copyfile(notes.queue_path, backup)
    assert act(notes, "delete", id=1, version=1, rid="delete") == {"status": "ok"}
    copyfile(backup, notes.queue_path)
    assert act(notes, "get", id=1) == {"status": "missing"}
    assert notes.recover() == {1: "deleted"}
    assert b"local private content" not in notes.queue_path.read_bytes()

    foreign = Notes(tmp_path, "foreign")
    foreign.put("alpha", "add", "owner", "foreign private content")
    foreign.put("alpha", "add-2", "owner", "foreign second note")
    notes.put("alpha", "add-2", "owner", "local second note")
    copyfile(foreign.queue_path, notes.queue_path)
    with pytest.raises(sqlite3.DatabaseError, match="binding"):
        act(notes, "list")
    with pytest.raises(sqlite3.DatabaseError, match="binding"):
        Notes(tmp_path, "local")


@pytest.mark.parametrize("payload", [
    {"action": []}, {"action": "get", "id": True}, {"action": "get", "id": 2**80},
    {"action": "add", "text": "empty rid"}, {"action": "add", "rid": "r", "text": " "},
    {"action": "add", "rid": "r", "text": "\ud800"},
    {"action": "append", "id": 1, "rid": "a", "text": "missing version"},
])
def test_invalid_requests(tmp_path, payload):
    notes = Notes(tmp_path, "local")
    assert notes.act("alpha", payload) == {"status": "invalid"}
    assert notes.act("../outside", {"action": "list"}) == {"status": "invalid"}
    assert notes.recover() == {}


def test_changed_project_is_not_disclosed_or_acknowledged(tmp_path):
    notes = Notes(tmp_path, "local")
    notes.put("alpha", "origin", "owner", "private")
    with sqlite3.connect(notes.queue_path) as db:
        db.execute("UPDATE notes SET project = 'beta' WHERE id = 1")
    assert act(notes, "get", "beta", id=1) == {"status":"missing"}
    assert act(notes, "list", "beta") == {"status":"ok","notes":[]}
    assert notes.recover() == {1:"missing"}
    assert act(notes, "list", "alpha") == {"status":"ok","notes":[], "missing":[1]}
    assert act(notes, "list", "beta") == {"status":"ok","notes":[]}


@pytest.mark.parametrize("action, state", [("cancel", "cancelled"), ("forbid", "forbidden")])
@pytest.mark.parametrize("damage", ["absent", "tampered"])
def test_terminal_receipt_preserved_when_queue_row_is_damaged(tmp_path, action, state, damage):
    notes = Notes(tmp_path, "local")
    number = notes.put("alpha", "terminal", "owner", "synthetic note")
    assert act(notes, action, id=number, version=1, rid=action)["note"]["state"] == state
    with closing(sqlite3.connect(notes.receipts_path)) as db:
        receipt = db.execute("SELECT * FROM receipts WHERE creation = 1").fetchone()
        integrity = db.execute("SELECT * FROM integrity").fetchone()
    with closing(sqlite3.connect(notes.queue_path)) as db, db:
        if damage == "absent":
            db.execute("DELETE FROM notes WHERE id = ?", (number,))
        else:
            db.execute("UPDATE notes SET text = 'tampered' WHERE id = ?", (number,))

    reopened = Notes(tmp_path, "local")
    assert reopened.recover() == {number: state}
    assert act(reopened, "list") == {"status": "ok", "notes": [], "missing": [number]}
    assert act(reopened, "list", "beta") == {"status": "ok", "notes": []}
    assert act(reopened, "get", id=number) == {"status": "missing"}
    with closing(sqlite3.connect(reopened.receipts_path)) as db:
        assert db.execute("SELECT * FROM receipts WHERE creation = 1").fetchone() == receipt
        assert db.execute("SELECT * FROM integrity").fetchone() == integrity


def test_process_exit_after_confirmation_before_reply(tmp_path):
    import subprocess
    import sys
    program = """
from pathlib import Path
import os, sys
from emrg.fork.notes import Notes
class Interrupted(Notes):
    def _confirm(self, number):
        super()._confirm(number)
        os._exit(73)
Interrupted(Path(sys.argv[1]), "local").put("project", "retry", "owner", "one")
"""
    child = subprocess.run([sys.executable, "-B", "-c", program, str(tmp_path)], timeout=15)
    assert child.returncode == 73
    notes = Notes(tmp_path, "local")
    assert notes.recover() == {1:"open"}
    assert notes.put("project", "retry", "owner", "one") == 1
    assert len(act(notes, "list", "project")["notes"]) == 1
