"""Versioned proposals. Every state transition and its receipt share a transaction."""
import json
from uuid import uuid4

from .journal import write

ACTIONS = dict(reject="rejected", revise="editing", accept="waiting", condition="checking",
               defer="deferred", cancel="cancelled")
OPEN = {"review", "deferred"}


class Cards:
    def __init__(self, db):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS cards(id TEXT PRIMARY KEY, body TEXT);
        CREATE TABLE IF NOT EXISTS events(cid TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP,
          action TEXT, snapshot TEXT);
        CREATE TABLE IF NOT EXISTS decisions(rid TEXT PRIMARY KEY, payload TEXT, result TEXT);
        """)

    def save(self, c, action):
        c["version"] += 1
        data = json.dumps(c)
        self.db.execute("INSERT OR REPLACE INTO cards VALUES(?,?)", (c["id"], data))
        self.db.execute("INSERT INTO events(cid,action,snapshot) VALUES(?,?,?)",
                        (c["id"], action, data))

    def create(self, source, base, summary, **meta):
        cid = uuid4().hex
        card = dict(id=cid, rev=1, version=0, source=source, base=base, summary=summary,
                    state="editing", paths=[], diff="", previous_diff="", checks={},
                    risks=[], permissions=[], modules=[], comments=[], dialog="",
                    blockers=[], applications=0, bundle=None, scope=None)
        card.update(meta)
        with write(self.db):
            self.save(card, "create")
        return cid

    def get(self, cid):
        row = self.db.execute("SELECT body FROM cards WHERE id=?", (cid,)).fetchone()
        if not row:
            raise ValueError("Unknown proposal")
        return json.loads(row[0])

    def all(self):
        return [json.loads(r[0]) for r in self.db.execute("SELECT body FROM cards ORDER BY rowid DESC")]

    def review(self, cid, version, **fields):
        with write(self.db):
            c = self.get(cid)
            if c["version"] != version or c["state"] not in ("editing", "checking"):
                raise ValueError("Stale revision")
            if c["diff"]:
                c["previous_diff"] = c["diff"]
                c["rev"] += 1
            c.update(fields, state="review", scope=None)
            self.save(c, "review")

    def decide(self, cid, rev, version, action, rid, comment="", scope=None):
        payload = json.dumps([cid, rev, version, action, comment, scope], sort_keys=True)
        if not rid:
            raise ValueError("Missing request ID")
        with write(self.db):
            row = self.db.execute("SELECT * FROM decisions WHERE rid=?", (rid,)).fetchone()
            if row:
                if row["payload"] != payload:
                    raise ValueError("Request ID conflict")
                return row["result"]
            c = self.get(cid)
            state = c["state"]
            if (rev, version) != (c["rev"], c["version"]):
                result = "stale"
            elif action == "comment" and comment.strip():
                c["comments"].append(comment)
                self.save(c, action)
                result = "commented"
            elif state in ("committed", "applied"):
                result = "rollback_required"
            elif action in ("accept","condition") and (state in OPEN or state == "editing") and (
                    not c["bundle"] or c["checks"].get("ok") is not True):
                result = "unchecked"
            elif action not in ACTIONS or (state not in OPEN and not (
                    (action == "cancel" and state in ("editing","checking","waiting","blocked")) or
                    (action == "defer" and state == "waiting"))):
                result = "closed"
            elif action in ("condition","revise") and not comment.strip():
                result = "comment_required"
            else:
                if comment.strip():
                    c["comments"].append(comment)
                if action == "condition" and scope:
                    if set(scope) != {"omit"} or not set(scope["omit"]) < set(c["paths"]):
                        raise ValueError("Invalid omission")
                    c["excluded"] = list(scope["omit"])
                c.update(state=ACTIONS[action], scope=scope if action == "condition" else None)
                self.save(c, action)
                result = "accepted" if action == "accept" else c["state"]
            self.db.execute("INSERT INTO decisions VALUES(?,?,?)", (rid, payload, result))
            return result
