"""Commit markers shared by initiative delivery and stable source startup."""
import json


def register(db):
    db.execute("""CREATE TABLE IF NOT EXISTS initiative_launch (
        generation INTEGER PRIMARY KEY, body TEXT NOT NULL
    )""")
    db.execute("CREATE TABLE IF NOT EXISTS initiative_commits (sha TEXT PRIMARY KEY)")


def known_commit(db, commit):
    return db.execute("SELECT 1 FROM initiative_commits WHERE sha=?", (commit,)).fetchone() is not None


def record_switch(db, generation, previous, target, branch, *, kind, card=None, digest=None,
                  authority_revision=None):
    if kind not in {"forward", "rollback"} or previous == target:
        raise ValueError("Invalid initiative switch")
    body = dict(previous=previous, target=target, branch=branch, kind=kind,
                card=card, digest=digest)
    if kind == "forward":
        if not card or not digest or not known_commit(db, target):
            raise ValueError("Forward switch requires a registered reviewed candidate")
        if type(authority_revision) is not int or authority_revision < 0:
            raise ValueError("Forward switch requires a Stop revision")
        body["authority_revision"] = authority_revision
    db.execute("INSERT INTO initiative_launch VALUES (?,?)", (generation, json.dumps(body)))


def read_switch(db, generation):
    row = db.execute("SELECT body FROM initiative_launch WHERE generation=?", (generation,)).fetchone()
    return json.loads(row[0]) if row else None
