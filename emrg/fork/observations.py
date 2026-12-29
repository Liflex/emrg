"""Opt-in local observations, with a one-shot collector for the GUI log."""

import argparse
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from uuid import uuid4


_DAY = 86400
_MAX_LINE = 16 * 1024
_READ_LIMIT = 1024 * 1024
_ANCHOR_SIZE = 256
_MODES = ("off", "local", "auto")
_SOURCES = ("all", "gui", "app")
_OPERATIONS = {
    "app": ("read",),
    "storage": ("history_view", "history_clear", "recall_save", "recall_list", "inbox_write"),
    "window": ("restore", "save", "start"),
    "launcher": ("start",),
    "controller": ("request", "tick"),
    "provider": ("request",),
    "switch": ("prepare", "apply", "restore"),
}
_OUTCOMES = ("success", "error", "timeout", "unavailable")
SELF_CHECKS = (
    "usage_24h", "persona_history", "persona_revert", "reflection_off", "cancel_scope", "task_replay",
    "session_settings", "history_rewind", "stream_replay",
)
_SELF_CHECK_OUTCOMES = ("regression", "unavailable")
_ID = re.compile(r"[0-9a-f]{32}")
_VERSION = re.compile(r"[0-9a-f]{7,64}")
_LINE = re.compile(rb"\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z)\] \[(INFO|DEBUG|WARN|ERROR)\] (.*)")
_GUI_EVENTS = (
    (b"DEBUG", b"[gui] window restore failed: ", "restore"),
    (b"DEBUG", b"[gui] window save failed: ", "save"),
    (b"ERROR", b"[gui] AppImage extraction failed (retry on next launch) ", "start"),
)
_GROUP_FIELDS = ("source", "component", "operation", "outcome", "version", "scope_id")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS settings (
        id INTEGER PRIMARY KEY CHECK(id = 1), mode TEXT NOT NULL, enabled_at INTEGER NOT NULL,
        watermark INTEGER NOT NULL DEFAULT -1
    )""",
    """CREATE TABLE IF NOT EXISTS cursor (
        id INTEGER PRIMARY KEY CHECK(id = 1), identity TEXT, position INTEGER NOT NULL,
        observed INTEGER NOT NULL, anchor BLOB NOT NULL, skipping INTEGER NOT NULL
    )""",
    "CREATE TABLE IF NOT EXISTS gaps (source TEXT PRIMARY KEY, seen INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, component TEXT NOT NULL,
        operation TEXT NOT NULL, outcome TEXT NOT NULL, version TEXT NOT NULL, scope_id TEXT NOT NULL,
        last_seen INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS open_group
       ON groups(source, component, operation, outcome, version, scope_id) WHERE closed = 0""",
    "CREATE INDEX IF NOT EXISTS group_age ON groups(last_seen)",
    """CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups ON DELETE CASCADE,
        episode TEXT NOT NULL, operation TEXT NOT NULL, seen INTEGER NOT NULL, steps INTEGER, duration_ms INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS event_age ON events(seen)",
    "CREATE INDEX IF NOT EXISTS event_group ON events(group_id)",
    """CREATE TABLE IF NOT EXISTS counts (
        group_id INTEGER NOT NULL REFERENCES groups ON DELETE CASCADE,
        seen INTEGER NOT NULL, hits INTEGER NOT NULL, PRIMARY KEY(group_id, seen)
    )""",
    "CREATE INDEX IF NOT EXISTS count_age ON counts(seen)",
    """CREATE TABLE IF NOT EXISTS members (
        group_id INTEGER NOT NULL REFERENCES groups ON DELETE CASCADE,
        kind TEXT NOT NULL, member TEXT NOT NULL, seen INTEGER NOT NULL, PRIMARY KEY(group_id, kind, member)
    )""",
    "CREATE INDEX IF NOT EXISTS member_age ON members(seen)",
    """CREATE VIEW IF NOT EXISTS aggregates AS
        WITH totals AS (
            SELECT group_id, min(seen) AS first_seen, sum(hits) AS hits FROM counts GROUP BY group_id
        ), distinct_members AS (
            SELECT group_id, sum(kind='episode') AS episodes, sum(kind='operation') AS operations
            FROM members GROUP BY group_id
        )
        SELECT g.*, t.first_seen, m.episodes, t.hits - m.episodes AS repeats, m.operations
        FROM groups g JOIN totals t ON t.group_id=g.id JOIN distinct_members m ON m.group_id=g.id""",
)


def _integer(value, maximum=2**63 - 1):
    return type(value) is int and 0 <= value <= maximum


def _time(now):
    if not _integer(now):
        raise ValueError("Invalid observation time")
    return now


def _local_path(root, *parts):
    path = root.resolve().joinpath("local", *parts)
    if path.resolve() != path:
        raise OSError("Observation path was redirected")
    return path


@contextmanager
def _database(root, mode="rw", *, timeout=5):
    path = _local_path(root, "observations.sqlite3")
    if mode == "rwc":
        path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True, timeout=timeout)) as db, db:
        db.row_factory = sqlite3.Row
        if mode != "ro":
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
        yield db


def _settings(db):
    row = db.execute("SELECT mode, enabled_at FROM settings WHERE id=1").fetchone()
    return tuple(row) if row else ("off", 0)


def _prune(db, now):
    watermark = db.execute("SELECT watermark FROM settings WHERE id=1").fetchone()[0]
    if now <= watermark:
        return watermark
    db.execute("UPDATE settings SET watermark=? WHERE id=1", (now,))
    db.execute("DELETE FROM events WHERE seen <= ?", (now - 7 * _DAY,))
    horizon = now - 30 * _DAY
    db.execute("DELETE FROM groups WHERE last_seen <= ?", (horizon,))
    db.execute("DELETE FROM counts WHERE seen <= ?", (horizon,))
    db.execute("DELETE FROM members WHERE seen <= ?", (horizon,))
    db.execute("DELETE FROM gaps WHERE seen <= ?", (horizon,))
    return now


@contextmanager
def _gui_file(root):
    path = _local_path(root, "global", "logs", "emrg-gui.log")
    if not stat.S_ISREG(path.stat().st_mode):
        raise OSError("GUI log is not a regular file")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("GUI log is not a regular file")
        yield stream, f"{info.st_dev:x}:{info.st_ino:x}", info.st_size


def _anchor(stream, position):
    length = min(position, _ANCHOR_SIZE)
    stream.seek(position - length)
    return sha256(stream.read(length)).digest()


def _save_cursor(db, identity, position, observed, anchor, skipping):
    db.execute("INSERT OR REPLACE INTO cursor VALUES (1, ?, ?, ?, ?, ?)",
               (identity, position, observed, anchor, skipping))


def _gap(db, now):
    db.execute("""INSERT INTO gaps VALUES ('gui', ?) ON CONFLICT(source)
                  DO UPDATE SET seen=max(seen, excluded.seen)""", (now,))


def configure(root: Path, mode: str, now: int) -> None:
    """Begin observing after the current end of the GUI log on each off-to-on transition."""
    _time(now)
    if mode not in _MODES:
        raise ValueError("Unknown observation mode")
    with _database(root, "rwc") as db:
        for statement in _SCHEMA:
            db.execute(statement)
        previous, enabled = _settings(db)
        if previous == "off" and mode != "off":
            enabled = now
            try:
                with _gui_file(root) as (stream, identity, size):
                    anchor = _anchor(stream, size)
                    skipping = False
                    if size:
                        stream.seek(size - 1)
                        skipping = stream.read(1) != b"\n"
                    _save_cursor(db, identity, size, size, anchor, skipping)
            except FileNotFoundError:
                _save_cursor(db, None, 0, 0, b"", False)
            except OSError:
                # The first readable file gets a fresh baseline rather than a retrospective scan.
                _save_cursor(db, None, 0, 0, b"", True)
                _gap(db, now)
        db.execute("""INSERT INTO settings (id, mode, enabled_at) VALUES (1, ?, ?)
                      ON CONFLICT(id) DO UPDATE SET mode=excluded.mode, enabled_at=excluded.enabled_at""", (mode, enabled))
        _prune(db, now)


def _categories(event):
    if not isinstance(event, dict):
        return None
    component, operation, outcome = (event.get(field) for field in ("component", "operation", "outcome"))
    if (type(component) is str and type(operation) is str and type(outcome) is str
            and operation in _OPERATIONS.get(component, ()) and outcome in _OUTCOMES
            and (component != "storage" or outcome == "error")):
        return component, operation, outcome
    return None


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _insert(db, group, event_id, episode, operation, now, steps=None, duration=None):
    duplicate = db.execute(f"""SELECT {', '.join('g.' + field for field in _GROUP_FIELDS)},
                                  e.episode, e.operation, e.steps, e.duration_ms
                               FROM events e JOIN groups g ON g.id=e.group_id WHERE e.id=?""", (event_id,)).fetchone()
    if duplicate is not None:
        return tuple(duplicate) == (*group, episode, operation, steps, duration)
    clause = " AND ".join(f"{field}=?" for field in _GROUP_FIELDS)
    found = db.execute(f"SELECT id FROM groups WHERE closed=0 AND {clause}", group).fetchone()
    if found is None:
        columns = ", ".join((*_GROUP_FIELDS, "last_seen"))
        group_id = db.execute(f"INSERT INTO groups ({columns}) VALUES (?, ?, ?, ?, ?, ?, ?)", (*group, now)).lastrowid
    else:
        group_id = found["id"]
        db.execute("UPDATE groups SET last_seen=max(last_seen, ?) WHERE id=?", (now, group_id))
    db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
               (event_id, group_id, episode, operation, now, steps, duration))
    db.execute("""INSERT INTO counts VALUES (?, ?, 1)
                  ON CONFLICT(group_id, seen) DO UPDATE SET hits=hits+1""", (group_id, now))
    db.executemany("""INSERT INTO members VALUES (?, ?, ?, ?)
                      ON CONFLICT(group_id, kind, member) DO UPDATE SET seen=max(seen, excluded.seen)""",
                   ((group_id, "episode", episode, now), (group_id, "operation", operation, now)))
    return True


def emit(root: Path, event: dict, *, allowed: Callable[[], bool] | None = None) -> bool:
    """Persist one allowlisted structured observation; callers can supply a stable retry ID."""
    categories = _categories(event)
    if categories is None:
        return False
    event_id = event.get("event_id", uuid4().hex)
    episode = event.get("episode_id", event_id)
    operation = event.get("operation_id", episode)
    scope = event.get("scope_id", "")
    version = event.get("version", "unknown")
    now = event.get("now", int(time.time()))
    steps = event.get("steps")
    duration = event.get("duration_ms")
    if (not all(_matches(_ID, value) for value in (event_id, episode, operation))
            or (scope != "" and not _matches(_ID, scope))
            or (version != "unknown" and not _matches(_VERSION, version))
            or not _integer(now) or (steps is not None and not _integer(steps, 10000))
            or (duration is not None and not _integer(duration, 3600000))):
        return False
    try:
        if not _local_path(root, "observations.sqlite3").is_file():
            return False
        with _database(root) as db:
            # A worker may have waited while the controller changed consent.
            if allowed is not None and not allowed():
                return False
            mode, enabled = _settings(db)
            if mode == "off" or now < enabled:
                return False
            if now <= _prune(db, now) - 7 * _DAY:
                return False
            return _insert(db, ("app", *categories, version, scope), event_id, episode, operation, now, steps, duration)
    except (OSError, sqlite3.Error):
        return False


def emit_self_checks(root: Path, failures: dict, *, generation: int, version: str, now: int) -> bool:
    """Persist only local diagnostic categories, with one event per check/revision/generation."""
    if (type(failures) is not dict or not failures or len(failures) > len(SELF_CHECKS)
            or any(check not in SELF_CHECKS or outcome not in _SELF_CHECK_OUTCOMES
                   for check, outcome in failures.items())
            or not _integer(generation) or not _integer(now)
            or (version != "unknown" and not _matches(_VERSION, version))):
        return False
    try:
        # Never wait on another writer from the controller loop.
        with _database(root, timeout=0) as db:
            mode, enabled = _settings(db)
            if mode == "off" or now < enabled or now <= _prune(db, now) - 7 * _DAY:
                return False
            for check, outcome in failures.items():
                event_id = sha256(f"self_check:{generation}:{version}:{check}".encode("ascii")).hexdigest()[:32]
                _insert(db, ("app", "self_check", check, outcome, version, ""), event_id, event_id, event_id, now)
        return True
    except (OSError, sqlite3.Error):
        return False


def _gui_event(db, line, enabled, now):
    """Recognize fixed logger messages without decoding or storing their payloads."""
    match = _LINE.fullmatch(line.rstrip(b"\r\n"))
    if match is None:
        # Electron's logger can append indented stack frames on separate lines.
        if line.strip() and not line.startswith((b"    at ", b"\tat ")):
            _gap(db, now)
        return
    stamp, level, message = match.groups()
    for wanted_level, prefix, operation in _GUI_EVENTS:
        if level == wanted_level and message.startswith(prefix):
            try:
                seen = int(datetime.fromisoformat(stamp.decode("ascii")).timestamp())
            except ValueError:
                _gap(db, now)
                return
            if max(enabled, now - 7 * _DAY + 1) <= seen:
                key = uuid4().hex
                _insert(db, ("gui", "window", operation, "error", "unknown", ""), key, key, key, min(seen, now))
            return
    if level in (b"WARN", b"ERROR"):
        _gap(db, now)


def _read_gui(db, root, enabled, now):
    saved = db.execute("SELECT identity, position, observed, anchor, skipping FROM cursor WHERE id=1").fetchone()
    old_identity, position, observed, anchor, skipping = saved if saved else (None, 0, 0, b"", False)
    try:
        with _gui_file(root) as (stream, identity, size):
            if old_identity is None and skipping:
                # An unreadable baseline establishes no trustworthy starting point.
                position = observed = size
                skipping = False
                if size:
                    stream.seek(size - 1)
                    skipping = stream.read(1) != b"\n"
            elif old_identity is not None and (identity != old_identity or size < observed
                                               or _anchor(stream, observed) != anchor):
                _gap(db, now)
                position = observed = 0
                skipping = False
            stop = min(size, position + _READ_LIMIT)
            stream.seek(position)
            while position < stop:
                limit = min(_MAX_LINE + 1, stop - position)
                line = stream.readline(limit)
                if not line:
                    # The open file changed during this bounded read. Retry from the saved cursor.
                    raise OSError("GUI log changed during read")
                observed = max(observed, position + len(line))
                if line.endswith(b"\n"):
                    if not skipping:
                        _gui_event(db, line, enabled, now)
                    skipping = False
                elif not skipping:
                    if len(line) > _MAX_LINE:
                        _gap(db, now)
                        skipping = True
                    else:
                        break
                position += len(line)
            if os.fstat(stream.fileno()).st_size < observed:
                raise OSError("GUI log was truncated during read")
            _save_cursor(db, identity, position, observed, _anchor(stream, observed), skipping)
            return stop < size
    except FileNotFoundError:
        _gap(db, now)
        return False


def receipt_mismatches(notes) -> tuple[set[int], dict[int, str]]:
    """Compare committed receipt metadata with the queue before recovery can change it."""
    receipts = notes.receipts_path.resolve().as_uri() + "?mode=ro"
    queue = notes.queue_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(receipts, uri=True, timeout=5)) as db, db:
        db.execute("ATTACH DATABASE ? AS queue", (queue,))
        db.execute("BEGIN")
        notes._check_binding(db)
        missing = {number for number, in db.execute("""
            SELECT r.note_id FROM receipts r
            JOIN integrity i ON i.note_id = r.note_id
            LEFT JOIN queue.notes n ON n.id = r.note_id
            WHERE r.creation = 1 AND r.state IN ('open','clarify','prioritized','deferred')
                  AND n.id IS NULL
        """)}
        terminal = dict(db.execute("""
            SELECT note_id, state FROM receipts
            WHERE creation = 1 AND state IN ('deleted','cancelled','forbidden')
        """))
    return missing, terminal


def collect(root: Path, source: str, now: int, *, missing=()) -> dict:
    """Ingest one bounded batch and return retained observation counts and collection gaps."""
    _time(now)
    if source not in _SOURCES:
        raise ValueError("Unknown observation source")
    result = dict(mode="off", episodes=0, repeats=0, operations=0, gap=False, pending=False,
                  missing=sorted({number for number in missing if _integer(number) and number > 0}))
    try:
        if not _local_path(root, "observations.sqlite3").is_file():
            return result
        with _database(root) as db:
            mode, enabled = _settings(db)
            result["mode"] = mode
            # Expire the old groups and gaps before ingesting and reporting this batch.
            now = _prune(db, now)
            if mode != "off":
                if source in ("all", "gui"):
                    db.execute("SAVEPOINT gui_read")
                    try:
                        result["pending"] = _read_gui(db, root, enabled, now)
                    except (OSError, sqlite3.Error):
                        db.execute("ROLLBACK TO gui_read")
                        _gap(db, now)
                    db.execute("RELEASE gui_read")
                where = "WHERE (? = 'all' OR source = ?)"
                counts = db.execute(f"SELECT sum(episodes), sum(repeats), sum(operations) FROM aggregates {where}",
                                    (source, source)).fetchone()
                result.update(zip(("episodes", "repeats", "operations"), (count or 0 for count in counts)))
                result["gap"] = db.execute(f"SELECT 1 FROM gaps {where}", (source, source)).fetchone() is not None
        return result
    except (OSError, sqlite3.Error):
        return dict(result, episodes=0, repeats=0, operations=0, gap=True, pending=False)


def recent(root: Path) -> list[dict]:
    """Return local groups in most recently observed order while observation is enabled."""
    try:
        if not _local_path(root, "observations.sqlite3").is_file():
            return []
        with _database(root, "ro") as db:
            return [dict(row, gap=bool(row["gap"])) for row in db.execute("""SELECT
                g.id, g.source, g.component, g.operation, g.outcome, g.version, g.scope_id,
                g.episodes, g.repeats, g.operations, g.first_seen, g.last_seen,
                EXISTS(SELECT 1 FROM gaps WHERE source=g.source) AS gap
                FROM aggregates g JOIN settings s ON (s.mode!='off') ORDER BY g.last_seen DESC, g.id DESC""")]
    except (OSError, sqlite3.Error):
        return []


def split(root: Path, group_id: int, now: int) -> bool:
    """Close a local group to new events, keeping its existing counts until expiry."""
    _time(now)
    if not _integer(group_id) or group_id == 0:
        return False
    try:
        with _database(root) as db:
            _prune(db, now)
            return db.execute("""UPDATE groups SET closed=1 WHERE id=? AND closed=0
                                 AND EXISTS(SELECT 1 FROM settings WHERE mode!='off')""", (group_id,)).rowcount == 1
    except (OSError, sqlite3.Error):
        return False


def scenario(event: dict) -> dict | None:
    """Build a fresh synthetic example from permitted categories and coarse counts."""
    categories = _categories(event)
    if categories is None:
        return None
    component, operation, outcome = categories
    repeats, episodes = event.get("repeats", 0), event.get("episodes", 1)
    if not _integer(repeats) or not _integer(episodes):
        return None
    pattern = "repeat" if repeats else "independent" if episodes > 1 else "single"
    return dict(kind="synthetic", component=component, operation=operation, outcome=outcome,
                pattern=pattern, sample_size=3 if pattern != "single" else 1, uncertain=event.get("gap") is True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", choices=_SOURCES, default="all")
    parser.add_argument("--now", type=int)
    options = parser.parse_args()
    now = int(time.time()) if options.now is None else options.now
    if not _integer(now):
        parser.error("--now must be a nonnegative Unix timestamp")
    print(json.dumps(collect(options.root, options.source, now)))


if __name__ == "__main__":
    main()
