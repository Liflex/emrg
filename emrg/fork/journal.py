"""Durable intake, admission and ownership. Only the controller owns writes."""
from contextlib import contextmanager
import sqlite3

from .state import Record


@contextmanager
def write(db):
    if db.in_transaction:
        yield
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


class Journal:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS active (
          id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL,
          bundle TEXT NOT NULL, previous TEXT, phase TEXT NOT NULL);
        INSERT OR IGNORE INTO active VALUES (1,1,'initial',NULL,'running');
        CREATE TABLE IF NOT EXISTS messages (
          rid TEXT PRIMARY KEY, sid TEXT NOT NULL, body TEXT NOT NULL, received INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS jobs (
          rid TEXT PRIMARY KEY REFERENCES messages, state TEXT NOT NULL, result TEXT);
        CREATE TABLE IF NOT EXISTS slots(task TEXT, due TEXT, PRIMARY KEY(task,due));
        """)

    def current(self) -> Record:
        return dict(self.db.execute("SELECT * FROM active WHERE id=1").fetchone())

    def enqueue(self, rid: str, sid: str, text: str) -> str:
        with write(self.db):
            self.db.execute("INSERT OR IGNORE INTO messages(rid,sid,body) VALUES(?,?,?)",
                            (rid, sid, text))
            row = self.db.execute("SELECT sid,body FROM messages WHERE rid=?", (rid,)).fetchone()
            if tuple(row) != (sid, text):
                raise ValueError("Request ID reused with different content")
        return rid

    def _require(self, generation):
        current = self.current()
        if current["generation"] != generation or current["phase"] != "running":
            raise ValueError("Inactive generation")

    def receive(self, rid: str, generation: int) -> bool:
        with write(self.db):
            self._require(generation)
            first = self.db.execute("UPDATE messages SET received=1 WHERE rid=? AND received=0",
                                    (rid,)).rowcount
            if first:
                self.db.execute("INSERT INTO jobs VALUES(?,'queued',NULL)", (rid,))
            return bool(first)

    def start(self, rid: str, generation: int) -> bool:
        with write(self.db):
            self._require(generation)
            return bool(self.db.execute(
                "UPDATE jobs SET state='started' WHERE rid=? AND state='queued'", (rid,)
            ).rowcount)

    def finish(self, rid: str, generation: int, result: str, state: str = "done"):
        with write(self.db):
            if self.current()["generation"] != generation or state not in {"done", "inspect", "failed"}:
                raise ValueError("Stale completion")
            if not self.db.execute(
                "UPDATE jobs SET state=?,result=? WHERE rid=? AND state='started'",
                (state, result, rid),
            ).rowcount:
                raise ValueError("Job not started")

    def slot(self, task: str, due: str) -> bool:
        with write(self.db):
            return bool(self.db.execute("INSERT OR IGNORE INTO slots VALUES(?,?)",
                                        (task, due)).rowcount)

    def switch(self, expected: int, bundle: str) -> int:
        with write(self.db):
            if self.db.execute("SELECT 1 FROM jobs WHERE state='started'").fetchone():
                raise ValueError("Active work")
            if not self.db.execute(
                "UPDATE active SET previous=bundle,bundle=?,generation=generation+1,"
                "phase='restoring' WHERE id=1 AND generation=?", (bundle, expected)
            ).rowcount:
                raise ValueError("Stale generation")
            return expected + 1

    def recover(self) -> Record:
        with write(self.db):
            self.db.execute("UPDATE jobs SET state='inspect' WHERE state='started'")
            def ids(query):
                return [r[0] for r in self.db.execute(query)]
            return {**self.current(),
                    "jobs": ids("SELECT rid FROM jobs WHERE state='queued' ORDER BY rowid"),
                    "inspect": ids("SELECT rid FROM jobs WHERE state='inspect' ORDER BY rowid"),
                    "pending": ids("SELECT rid FROM messages WHERE received=0 ORDER BY rowid")}
