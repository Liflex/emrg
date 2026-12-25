"""Check a backup, keep the current database for both upgrade and rollback."""
from contextlib import closing
from pathlib import Path
import tempfile
import sqlite3
import json


def check_snapshot(snapshot,target):
    try:
        with closing(sqlite3.connect(snapshot.as_uri()+"?mode=ro",uri=True)) as db:
            if not db.execute("SELECT 1 FROM versions WHERE sha=?",(target,)).fetchone():
                # A new target can still be an approved, staged candidate.
                rows = db.execute("SELECT body FROM cards")
                if not any((json.loads(row[0]).get("bundle") or {}).get("commit")==target
                           for row in rows):
                    return False
            for table in ("cards","versions"):
                for row in db.execute(f"SELECT body FROM {table}"):
                    if not isinstance(json.loads(row[0]),dict):
                        return False
            if db.execute("SELECT 1 FROM jobs WHERE state NOT IN "
                          "('queued','started','done','failed','inspect')").fetchone():
                return False
            return (db.execute("PRAGMA user_version").fetchone()[0] == 1
                    and db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    and not db.execute("SELECT 1 FROM jobs WHERE state='started'").fetchone()
                    and not db.execute("PRAGMA foreign_key_check").fetchone())
    except (sqlite3.Error,ValueError,TypeError):
        return False


def compatible(db,target):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"snapshot.sqlite3"
        with closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
        return check_snapshot(path,target)
