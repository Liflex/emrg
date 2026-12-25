"""Installation-local state. Unknown database versions are never migrated implicitly."""
import hashlib
import os
from pathlib import Path
import re
import sqlite3

Record = dict[str, object]


def component(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", value):
        raise ValueError("Invalid local identifier")
    return value


def open_state(root: Path, installation: str) -> sqlite3.Connection:
    folder = root / component(installation)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "control.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                db.execute("CREATE TABLE installation(id TEXT PRIMARY KEY)")
                db.execute("INSERT INTO installation VALUES (?)", (installation,))
                db.execute("CREATE TABLE bindings(tree TEXT PRIMARY KEY, project TEXT NOT NULL)")
                db.execute("PRAGMA user_version=1")
            elif version != 1 or db.execute("SELECT id FROM installation").fetchone()[0] != installation:
                raise ValueError("Incompatible installation or schema")
        return db
    except BaseException:
        db.close()
        raise


def bind(db: sqlite3.Connection, project: str, tree: Path) -> None:
    key = os.path.normcase(str(tree.resolve(strict=True)))
    if not tree.is_dir():
        raise NotADirectoryError(tree)
    with db:
        db.execute("INSERT OR IGNORE INTO bindings VALUES (?,?)", (key, component(project)))
        if db.execute("SELECT project FROM bindings WHERE tree=?", (key,)).fetchone()[0] != project:
            raise ValueError("Tree belongs to another project")


def chat_dir(root: Path, installation: str, project: str, sid: str) -> Path:
    from emrg.agent import Agent
    data = root / component(installation) / "projects" / component(project) / ".emrg"
    return Agent.session_root(data) / component(sid)


def project_dir(home: Path, tree: Path) -> Path:
    key = os.path.normcase(str(tree.resolve()))
    uri = (home / "control.sqlite3").resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        row = db.execute("SELECT project FROM bindings WHERE tree=?", (key,)).fetchone()
    finally:
        db.close()
    pid = component(row[0]) if row else "unbound-" + hashlib.sha256(key.encode()).hexdigest()
    return home / "projects" / pid / ".emrg"
