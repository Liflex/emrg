"""Versioned proposals. Every state transition and its receipt share a transaction."""
import json
from uuid import uuid4

from .journal import write

ACTIONS = dict(reject="rejected", skip_history="rejected", revise="editing", accept="waiting", condition="checking",
               defer="deferred", cancel="cancelled", recheck="rechecking")
OPEN = {"review", "deferred"}
PENDING = OPEN | {"waiting","editing","checking","rechecking","blocked"}
RESOLVED = {"applied","rejected","cancelled","rolled_back"}


def decision_history(cards):
    # A comment on a resolved card changes its row order, never its upstream range.
    return sorted([c["id"],c["state"]] for c in cards
                  if c["source"] == "upstream" and c["state"] in RESOLVED)


def can_recheck(card):
    return bool(card["state"] in OPEN and card["bundle"]
                and card["blockers"] == ["modules_changed"]
                and not card.get("blocked_by") and not card.get("conflicts"))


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
        if action in {"base_changed", "decisions_changed", "modules_changed", "invalidated",
                      "review", "adapted", "rechecked", "condition", "revise"}:
            for field in ("agent_review", "review_model", "review_partial"):
                c.pop(field, None)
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

    def current_import(self, card):
        return (card["source"] != "upstream"
                or card.get("decision_history", []) == decision_history(self.all()))

    def expire_imports(self):
        for other in self.all():
            if other["source"] == "upstream" and other["state"] in PENDING:
                other.update(state="outdated", checks={}, scope=None, blockers=["decisions_changed"])
                self.save(other, "decisions_changed")

    def review(self, cid, version, **fields):
        with write(self.db):
            c = self.get(cid)
            if c["version"] != version or c["state"] not in ("editing", "checking"):
                raise ValueError("Stale revision")
            if c["source"] == "initiative":
                raise ValueError("Initiative review requires independent evidence")
            if c["diff"]:
                if c["source"] == "upstream" and "paths" in fields:
                    fields["excluded"] = sorted((set(c.get("excluded", [])) | set(c["paths"]))
                                                - set(fields["paths"]))
                c["previous_diff"] = c["diff"]
                c["rev"] += 1
            c.update(fields, state="review", scope=None)
            self.save(c, "review")

    def decide(self, cid, rev, version, action, rid, comment="", scope=None):
        payload = json.dumps([cid, rev, version, action, comment, scope], sort_keys=True)
        if not rid:
            raise ValueError("Missing request ID")
        with write(self.db):
            c = self.get(cid)
            if c["source"] == "initiative":
                return "unchecked"
            row = self.db.execute("SELECT * FROM decisions WHERE rid=?", (rid,)).fetchone()
            if row:
                if row["payload"] != payload:
                    raise ValueError("Request ID conflict")
                return row["result"]
            state = c["state"]
            if (rev, version) != (c["rev"], c["version"]):
                result = "stale"
            elif action == "comment" and comment.strip():
                c["comments"].append(comment)
                self.save(c, action)
                result = "commented"
            elif action == "skip_history" and not (
                    c["source"] == "upstream" and "history_changed" in c.get("conflicts",[])):
                result = "unchecked"
            elif "history_changed" in c.get("conflicts",[]) and action in ("revise","reject"):
                result = "unchecked"
            elif c["source"] == "upstream" and action == "revise" and (
                    c.get("conflicts") or c.get("blocked_by") or c.get("attention")):
                # A normal model rewrite starts from the active checkout and would
                # lose the incoming side of the merge and its review constraints.
                result = "unchecked"
            elif action == "recheck" and not can_recheck(c):
                result = "unchecked"
            elif state in PENDING and not self.current_import(c):
                c.update(state="outdated", checks={}, scope=None, blockers=["decisions_changed"])
                self.save(c,"decisions_changed")
                result = "stale"
            elif state in ("committed", "applied"):
                result = "rollback_required"
            elif action in ("accept","condition") and (state in OPEN or state == "editing") and (
                    not c["bundle"] or c["checks"].get("ok") is not True):
                result = "unchecked"
            elif action not in ACTIONS or (state not in OPEN and not (
                    (action == "cancel" and state in ("editing","checking","rechecking","waiting","blocked")) or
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
                c.update(state=ACTIONS[action], scope=scope if action == "condition" else None)
                if action == "skip_history":
                    c["restart_range"] = True
                if action in ("recheck","condition","revise"):
                    c["operation"] = rid
                self.save(c, action)
                if c["source"] == "upstream" and action in ("reject","cancel","skip_history"):
                    self.expire_imports()
                result = "accepted" if action == "accept" else c["state"]
            self.db.execute("INSERT INTO decisions VALUES(?,?,?)", (rid, payload, result))
            return result
