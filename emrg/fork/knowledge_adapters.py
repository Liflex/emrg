"""Local persistence and ranking implementations for the knowledge broker."""

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from math import sqrt
from pathlib import Path

from . import persona_files as files


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _readable(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            + "\n").encode("utf-8")


def read_json(path: Path):
    # This file may be left behind when the process stopped before replacement.
    files.remove(path.with_suffix(path.suffix + ".new"))
    raw = files.read(path)
    if raw is None:
        return None
    result = json.loads(raw)
    if not isinstance(result, dict) or _readable(result) != raw:
        raise ValueError("Invalid knowledge file serialization")
    return result


def write_json(path: Path, value):
    scratch = path.with_suffix(path.suffix + ".new")
    files.remove(scratch)
    try:
        files.write(scratch, path, _readable(value))
    finally:
        files.remove(scratch)


class JsonStore:
    api_version = 1

    def __init__(self, path: Path):
        self.path = path

    def read(self):
        return read_json(self.path)

    def write(self, image):
        write_json(self.path, image)

    def clear(self):
        files.remove(self.path.with_suffix(self.path.suffix + ".new"))
        files.remove(self.path)


class SQLiteStore:
    api_version = 1

    def __init__(self, path: Path):
        self.path = path
        self.journal = path.with_suffix(path.suffix + "-journal")
        self.wal = path.with_suffix(path.suffix + "-wal")
        self.shm = path.with_suffix(path.suffix + "-shm")

    @contextmanager
    def _connect(self, *, create=False):
        files._regular(self.path)
        files._regular(self.journal)
        if files._regular(self.wal) is not None or files._regular(self.shm) is not None:
            raise ValueError("Unexpected knowledge database sidecar")
        mode = "rwc" if create else "rw"
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True)) as db:
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise ValueError("Invalid knowledge database journal mode")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            yield db

    def read(self):
        if files._regular(self.path) is None:
            if files._regular(self.journal) is not None:
                raise ValueError("Knowledge database is missing")
            return None
        with self._connect() as db:
            version, = db.execute("PRAGMA user_version").fetchone()
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_schema").fetchone():
                return None  # creation interrupted before the first transaction
            if version != 1:
                raise ValueError("Incompatible knowledge database version")
            rows = db.execute("SELECT revision FROM image").fetchall()
            if len(rows) != 1:
                raise ValueError("Invalid database revision")
            return {
                "version": version,
                "revision": rows[0][0],
                "records": {key: json.loads(value)
                            for key, value in db.execute("SELECT id, data FROM records")},
                "receipts": {key: json.loads(value)
                             for key, value in db.execute("SELECT id, data FROM receipts")},
            }

    def write(self, image):
        with self._connect(create=True) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version, = db.execute("PRAGMA user_version").fetchone()
            if version == 0:
                db.execute("CREATE TABLE image (revision TEXT NOT NULL)")
                db.execute("CREATE TABLE records (id TEXT PRIMARY KEY, data BLOB NOT NULL)")
                db.execute("CREATE TABLE receipts (id TEXT PRIMARY KEY, data BLOB NOT NULL)")
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise ValueError("Incompatible knowledge database version")
            db.execute("DELETE FROM image")
            db.execute("INSERT INTO image VALUES (?)", (image["revision"],))
            self._update(db, "records", image["records"])
            self._update(db, "receipts", image["receipts"])

    @staticmethod
    def _update(db, table, entries):
        previous = dict(db.execute(f"SELECT id, data FROM {table}"))
        db.executemany(f"DELETE FROM {table} WHERE id=?", ((key,) for key in previous.keys() - entries))
        db.executemany(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)", (
            (key, payload) for key, value in entries.items()
            if (payload := canonical(value)) != previous.get(key)
        ))

    def clear(self):
        for path in (self.journal, self.wal, self.shm, self.path):
            files.remove(path)


@dataclass(frozen=True, slots=True)
class Candidate:
    id: str
    revision: int
    reason: str


@dataclass(frozen=True, slots=True)
class Ranking:
    snapshot: str
    candidates: tuple[Candidate, ...]


def terms(text):
    return re.findall(r"[^\W_]+", text.casefold())


def _words(record):
    return terms(record.subject + " " + canonical(record.value).decode("utf-8"))


class TermsRetriever:
    api_version = 1

    def rank(self, query, records, cancel, *, snapshot):
        query_words = set(terms(query))
        scores = []
        for record in records:
            if cancel.is_set():
                return Ranking(snapshot, ())
            score = len(query_words.intersection(_words(record)))
            if score:
                scores.append((-score, record.subject, record.id,
                               Candidate(record.id, record.revision, "shared_terms")))
        return Ranking(snapshot, tuple(candidate for _, _, _, candidate in sorted(scores)))


class CosineRetriever:
    api_version = 1

    def rank(self, query, records, cancel, *, snapshot):
        counts = Counter(terms(query))
        scores = []
        for record in records:
            if cancel.is_set():
                return Ranking(snapshot, ())
            document = Counter(_words(record))
            numerator = sum(count * document[word] for word, count in counts.items())
            if numerator:
                norm = sqrt(sum(count * count for count in document.values()))
                scores.append((-numerator / norm, record.subject, record.id,
                               Candidate(record.id, record.revision, "cosine_similarity")))
        return Ranking(snapshot, tuple(candidate for _, _, _, candidate in sorted(scores)))
