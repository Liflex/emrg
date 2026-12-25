"""Check a backup, keep the current database for both upgrade and rollback."""
from contextlib import closing
from pathlib import Path
import tempfile
import sqlite3


def check_snapshot(snapshot,target):
    try:
        with closing(sqlite3.connect(snapshot.as_uri()+"?mode=ro",uri=True)) as db:
            return (db.execute("PRAGMA user_version").fetchone()[0] == 1
                    and db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    and not db.execute("SELECT 1 FROM jobs WHERE state='started'").fetchone()
                    and not db.execute("PRAGMA foreign_key_check").fetchone())
    except sqlite3.Error:
        return False


def compatible(db,target):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"snapshot.sqlite3"
        with closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
        return check_snapshot(path,target)
