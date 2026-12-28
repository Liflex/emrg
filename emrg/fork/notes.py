"""Installation-local owner notes and independently durable write receipts."""

from contextlib import closing, contextmanager
import hmac
import json
from pathlib import Path
from secrets import token_bytes
import sqlite3

from .state import component


_STATES = {"now": "prioritized", "defer": "deferred", "forbid": "forbidden", "cancel": "cancelled"}
_PROOF_BYTES = 32
_VISIBLE = """FROM queue.notes n JOIN receipts r
              ON r.note_id = n.id AND r.creation = 1 AND r.version = n.version AND r.state = n.state"""


class _Collision(ValueError):
    pass


def _nonempty(value):
    return _utf8(value) and bool(value.strip())


def _utf8(value):
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _number(value):
    return type(value) is int and 0 < value < 2**63


def _public_note(row):
    note = {key: row[key] for key in ("id", "version", "text", "source", "state", "sid", "message")}
    return {**note, "history": json.loads(row["history"])}


def _note(row):
    if row is None:
        return {"status": "missing"}
    return {"status": "ok", "note": _public_note(row)}


class Notes:
    def __init__(self, root: Path, installation: str):
        home = root / component(installation)
        home.mkdir(parents=True, exist_ok=True)
        self.receipts_path = home / "note-receipts.sqlite3"
        self.queue_path = home / "notes.sqlite3"
        with self._transaction(initialize=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS identity (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1), installation TEXT NOT NULL, key BLOB NOT NULL
            )""")
            db.execute("INSERT OR IGNORE INTO identity VALUES (1, ?, ?)", (installation, token_bytes(32)))
            stored, self._key = db.execute("SELECT installation, key FROM identity").fetchone()
            if stored != installation:
                raise ValueError("Incompatible notes installation")
            self._binding = self._sign("queue", installation)
            db.execute("""CREATE TABLE IF NOT EXISTS queue.identity (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1), binding BLOB NOT NULL
            )""")
            db.execute("INSERT OR IGNORE INTO queue.identity VALUES (1, ?)", (self._binding,))
            self._check_binding(db)
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                token BLOB PRIMARY KEY, fingerprint BLOB, note_id INTEGER NOT NULL,
                version INTEGER, state TEXT NOT NULL, creation INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS integrity (
                note_id INTEGER PRIMARY KEY, scope BLOB NOT NULL, digest BLOB NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS priority_intents (
                note_id INTEGER PRIMARY KEY, version INTEGER NOT NULL, proof BLOB NOT NULL
            )""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS note_number ON receipts(note_id) WHERE creation = 1")
            db.execute("""CREATE TABLE IF NOT EXISTS queue.notes (
                id INTEGER PRIMARY KEY, project TEXT NOT NULL, version INTEGER NOT NULL, text TEXT NOT NULL,
                source TEXT NOT NULL, state TEXT NOT NULL, sid TEXT NOT NULL, message TEXT NOT NULL, history TEXT NOT NULL
            )""")

    @contextmanager
    def _transaction(self, *, initialize=False):
        # A missing receipt file must never reset numbering when a queue already exists.
        mode = "rwc" if initialize and not self.queue_path.exists() else "rw"
        uri = self.receipts_path.resolve().as_uri() + "?mode=" + mode
        queue_mode = "rwc" if initialize else "rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("ATTACH DATABASE ? AS queue", (self.queue_path.resolve().as_uri() + "?mode=" + queue_mode,))
            for schema in ("main", "queue"):
                # Rollback journals allow atomic edits across the attached databases.
                if db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] != "delete":
                    raise sqlite3.OperationalError("Notes require DELETE journal mode")
                db.execute(f"PRAGMA {schema}.synchronous=FULL")
                db.execute(f"PRAGMA {schema}.secure_delete=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not initialize:
                    self._check_binding(db)
                yield db

    def _check_binding(self, db):
        binding = db.execute("SELECT key, binding FROM main.identity, queue.identity").fetchone()
        if binding is None or tuple(binding) != (self._key, self._binding):
            raise sqlite3.DatabaseError("Notes database binding mismatch")

    def _sign(self, *parts):
        payload = json.dumps(parts, separators=(",", ":")).encode("ascii")
        return hmac.digest(self._key, payload, "sha256")

    def put(self, project: str, rid: str, source: str, text: str, *, sid="", message="", clarify=False) -> int:
        project = component(project)
        if not (_nonempty(rid) and source in ("owner", "agent") and _nonempty(text)
                and _utf8(sid) and _utf8(message)):
            raise ValueError("Invalid note")
        payload = (project, source, text, sid, message, "clarify" if clarify else "open")
        token = self._sign("request", project, rid)
        fingerprint = self._sign("put", *payload)
        number = self._reserve(token, fingerprint)
        self._store(number, payload)
        self._confirm(number)
        return number

    def _reserve(self, token, fingerprint):
        with self._transaction() as db:
            receipt = db.execute("SELECT * FROM receipts WHERE token = ?", (token,)).fetchone()
            if receipt is not None:
                if not receipt["creation"] or receipt["fingerprint"] not in (None, fingerprint):
                    raise _Collision("Request identifier already used")
                return receipt["note_id"]
            number = db.execute("SELECT COALESCE(MAX(note_id), 0) + 1 FROM receipts WHERE creation = 1").fetchone()[0]
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, 1, 'pending', 1)", (token, fingerprint, number))
            return number

    def _store(self, number, payload):
        with self._transaction() as db:
            project, source, text, sid, message, state = payload
            history = json.dumps([{"version": 1, "action": "add", "state": state}])
            db.execute("""INSERT INTO queue.notes
                SELECT ?, ?, 1, ?, ?, ?, ?, ?, ? FROM receipts
                WHERE note_id = ? AND creation = 1 AND state = 'pending'
                ON CONFLICT(id) DO NOTHING""", (number, project, text, source, state, sid, message, history, number))

    def _confirm(self, number):
        with self._transaction() as db:
            receipt = db.execute("SELECT * FROM receipts WHERE note_id = ? AND creation = 1", (number,)).fetchone()
            if self._reconcile(db, receipt) == "pending":
                raise sqlite3.DatabaseError("Note data could not be confirmed")

    def _digest(self, row):
        return self._sign("row", *(row[k] for k in (
            "id", "project", "version", "text", "source", "state", "sid", "message", "history")))

    def _seal(self, db, row):
        db.execute("INSERT OR REPLACE INTO integrity VALUES (?, ?, ?)",
                   (row["id"], self._sign("scope", row["project"]), self._digest(row)))

    def _verified(self, db, row):
        if row is None:
            return False
        stored = db.execute("SELECT digest FROM integrity WHERE note_id = ?", (row["id"],)).fetchone()
        return stored is not None and isinstance(stored[0], bytes) and hmac.compare_digest(stored[0], self._digest(row))

    def _reconcile(self, db, receipt):
        number, state = receipt["note_id"], receipt["state"]
        if state in ("deleted", "missing", "cancelled", "forbidden"):
            return state
        row = db.execute("SELECT * FROM queue.notes WHERE id = ?", (number,)).fetchone()
        if state == "pending":
            if row is None or row["version"] != 1 or row["state"] not in ("open", "clarify"):
                return state
            payload = (row["project"], row["source"], row["text"], row["sid"], row["message"], row["state"])
            if receipt["fingerprint"] != self._sign("put", *payload):
                return state
            self._seal(db, row)
            resolved = row["state"]
        elif self._verified(db, row) and (row["version"], row["state"]) == (receipt["version"], state):
            resolved = state
        else:
            resolved = "missing"
        if resolved != state:
            db.execute("UPDATE receipts SET state = ? WHERE token = ?", (resolved, receipt["token"]))
        return resolved

    def recover(self) -> dict[int, str]:
        with self._transaction() as db:
            db.execute("""DELETE FROM queue.notes WHERE id IN (
                SELECT note_id FROM receipts WHERE creation = 1 AND state = 'deleted'
            )""")
            receipts = db.execute("SELECT * FROM receipts WHERE creation = 1 ORDER BY note_id").fetchall()
            return {row["note_id"]: self._reconcile(db, row) for row in receipts}

    def priority_intents(self):
        """Return dispatch intents for the current, verified owner note versions."""
        with self._transaction() as db:
            rows = db.execute("SELECT n.*, p.proof " + _VISIBLE + """
                JOIN priority_intents p ON p.note_id = n.id AND p.version = n.version
                WHERE n.state = 'prioritized' AND n.source = 'owner' ORDER BY n.id
            """)
            intents = []
            for row in rows:
                proof = row["proof"]
                if not isinstance(proof, bytes) or len(proof) <= _PROOF_BYTES:
                    continue  # Old proofs did not bind the objective.
                try:
                    payload = proof[_PROOF_BYTES:].decode("ascii")
                except UnicodeDecodeError:
                    continue
                identity = (row["project"], row["id"], row["version"])
                expected = self._sign("priority-objective", *identity, payload)
                if hmac.compare_digest(proof[:_PROOF_BYTES], expected) and self._verified(db, row):
                    intents.append((*identity, tuple(json.loads(payload))))
            return intents

    def act(self, project: str, request: dict, *, priority_objective=None) -> dict:
        try:
            project = component(project)
        except (TypeError, ValueError):
            return {"status": "invalid"}
        action = request.get("action") if isinstance(request, dict) else None
        if not isinstance(action, str):
            return {"status": "invalid"}
        number, version = request.get("id"), request.get("version")
        rid, text = request.get("rid"), request.get("text")
        if action in ("add", "append") and not _nonempty(text):
            return {"status": "invalid"}
        if action == "add":
            if not _nonempty(rid):
                return {"status": "invalid"}
            try:
                number = self.put(project, rid, "owner", text)
            except _Collision:
                return {"status": "conflict"}
            action = "get"

        with self._transaction() as db:
            if action == "list":
                rows = db.execute("""SELECT n.*, r.note_id, r.state AS receipt_state
                    FROM receipts r JOIN integrity i ON i.note_id = r.note_id
                    LEFT JOIN queue.notes n ON n.id = r.note_id AND n.project = ?
                        AND n.version = r.version AND n.state = r.state
                    WHERE i.scope = ? AND r.creation = 1 ORDER BY r.note_id""",
                    (project, self._sign("scope", project)))
                visible, missing = [], []
                for item in rows:
                    state = item["receipt_state"]
                    if state == "missing":
                        missing.append(item["note_id"])
                    elif item["id"] is not None and self._verified(db, item):
                        visible.append(_public_note(item))
                    elif state in ("cancelled", "forbidden"):
                        missing.append(item["note_id"])
                return {"status": "ok", "notes": visible, **({"missing": missing} if missing else {})}
            if not _number(number):
                return {"status": "invalid"}
            row = self._get(db, project, number)
            if action == "get":
                return _note(row)
            if action not in _STATES and action not in ("append", "delete"):
                return {"status": "invalid"}
            if not (_number(version) and _nonempty(rid)):
                return {"status": "invalid"}
            token = self._sign("request", project, rid)
            fingerprint = self._sign("edit", action, number, version, text if action == "append" else None)
            receipt = db.execute("SELECT * FROM receipts WHERE token = ?", (token,)).fetchone()
            if receipt is not None:
                if (receipt["creation"] or receipt["note_id"] != number
                        or receipt["fingerprint"] not in (None, fingerprint)):
                    return {"status": "conflict"}
                if receipt["state"] == "removed" and action == "delete":
                    return {"status": "ok"}
                return _note(row)
            if row is None:
                return {"status": "missing"}
            if version != row["version"]:
                return {**_note(row), "status": "stale"}
            return self._edit(db, row, action, text, token, fingerprint, priority_objective)

    def _get(self, db, project, number):
        row = db.execute("SELECT n.* " + _VISIBLE + " WHERE n.id = ? AND n.project = ?", (number, project)).fetchone()
        return row if self._verified(db, row) else None

    def _edit(self, db, row, action, text, token, fingerprint, priority_objective):
        number = row["id"]
        if action == "delete":
            db.execute("DELETE FROM queue.notes WHERE id = ?", (number,))
            db.execute("DELETE FROM integrity WHERE note_id = ?", (number,))
            db.execute("DELETE FROM priority_intents WHERE note_id = ?", (number,))
            db.execute("UPDATE receipts SET fingerprint = NULL, version = NULL, state = 'deleted' WHERE note_id = ?",
                       (number,))
            db.execute("INSERT INTO receipts VALUES (?, NULL, ?, NULL, 'removed', 0)", (token, number))
            return {"status": "ok"}

        version = row["version"] + 1
        if row["state"] in ("cancelled", "forbidden") and action != "cancel":
            return {"status": "invalid"}
        if row["state"] == "clarify" and action in ("now", "defer"):
            return {"status": "invalid"}
        state = _STATES.get(action, "open" if row["state"] == "clarify" else row["state"])
        body = row["text"] + "\n" + text if action == "append" else row["text"]
        history = json.loads(row["history"])
        history.append({"version": version, "action": action, "state": state})
        db.execute("UPDATE queue.notes SET version = ?, state = ?, text = ?, history = ? WHERE id = ?",
                   (version, state, body, json.dumps(history), number))
        db.execute("UPDATE receipts SET version = ?, state = ? WHERE note_id = ? AND creation = 1",
                   (version, state, number))
        self._seal(db, db.execute("SELECT * FROM queue.notes WHERE id = ?", (number,)).fetchone())
        db.execute("INSERT INTO receipts VALUES (?, ?, ?, NULL, 'applied', 0)", (token, fingerprint, number))
        objective = (priority_objective(row["text"])
                     if action == "now" and row["source"] == "owner" and priority_objective else None)
        if objective:
            payload = json.dumps(objective, separators=(",", ":"))
            proof = self._sign("priority-objective", row["project"], number, version, payload)
            # Keep the existing table shape for source rollback. The proof carries the signed objective.
            db.execute("INSERT OR REPLACE INTO priority_intents VALUES (?, ?, ?)",
                       (number, version, proof + payload.encode("ascii")))
        else:
            db.execute("DELETE FROM priority_intents WHERE note_id = ?", (number,))
        return _note(self._get(db, row["project"], number))
