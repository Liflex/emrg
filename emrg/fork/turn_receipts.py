"""Installation-local admission receipts for ordinary desktop requests."""
from dataclasses import dataclass, field
from hashlib import sha256
import logging
import os
import sqlite3


def receipt_scope(directory):
    return sha256(os.fsencode(os.path.normcase(str(directory)))).digest()


def _request_key(request_id):
    return sha256(request_id.encode("utf-8", "surrogatepass")).digest()


@dataclass
class LiveRequest:
    waiters: set = field(default_factory=set)
    started: bool = False
    sandbox: str | None = None
    ceiling: str | None = None


class TurnReceipts:
    """Reserve before inbox delivery. A pending receipt never runs after restart."""

    def __init__(self, db):
        self.db = db
        self.live = {}
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS ordinary_turn_receipts (
                    scope BLOB NOT NULL,
                    request_key BLOB NOT NULL,
                    outcome TEXT NOT NULL CHECK(outcome IN
                        ('pending','completed','cancelled','failed','interrupted','unknown')),
                    PRIMARY KEY (scope, request_key)
                ) WITHOUT ROWID
            """)

    def outcome(self, scope, request_id):
        row = self.db.execute(
            "SELECT outcome FROM ordinary_turn_receipts WHERE scope=? AND request_key=?",
            (scope, _request_key(request_id)),
        ).fetchone()
        if row is None:
            return None
        if row[0] == "pending":
            return "in_progress" if (scope, request_id) in self.live else "interrupted"
        return row[0]

    def reserve(self, scope, request_id, *, legacy=False, sandbox=None):
        """Return None for a new admission, or a status for a previously seen ID."""
        with self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO ordinary_turn_receipts VALUES (?,?,?)",
                (scope, _request_key(request_id), "unknown" if legacy else "pending"),
            )
        if cursor.rowcount and not legacy:
            self.live[scope, request_id] = LiveRequest(sandbox=sandbox, ceiling=sandbox)
            return None
        return self.outcome(scope, request_id)

    def can_deliver(self, scope, request_id):
        active = self.live.get((scope, request_id))
        return not active.started if active is not None else self.outcome(scope, request_id) is None

    def claim_delivery(self, scope, request_id):
        """Claim before touching history, the inbox file or the provider."""
        if not self.can_deliver(scope, request_id):
            return False
        if active := self.live.get((scope, request_id)):
            active.started = True
        return True

    def cancel_waiting(self, scope, request_ids=None):
        waiting = [rid for (owner, rid), active in self.live.items()
                   if owner == scope and not active.started
                   and (request_ids is None or rid in request_ids)]
        return self.finish(scope, waiting, "cancelled")

    def finish(self, scope, request_ids, outcome):
        active = {rid: self.live[scope, rid] for rid in request_ids if (scope, rid) in self.live}
        if active:
            try:
                with self.db:
                    self.db.executemany(
                        "UPDATE ordinary_turn_receipts SET outcome=? "
                        "WHERE scope=? AND request_key=? AND outcome='pending'",
                        [(outcome, scope, _request_key(rid)) for rid in active],
                    )
            except sqlite3.Error:
                # The durable admission still blocks replay. Release the live waiters.
                logging.getLogger(__name__).warning("Could not settle ordinary turn receipts")
                outcome = "interrupted"
            for rid in active:
                self.live.pop((scope, rid))
        return outcome, active


def terminal_outcome(frame):
    if frame.get("cancelled"):
        return "cancelled"
    return "completed" if frame.get("timestamp") and not frame.get("error") else "failed"
