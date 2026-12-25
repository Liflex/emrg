"""Controller cutover. A committed generation cannot take work until ready()."""
import json
from pathlib import Path
import asyncio
from .probe import probe

from .bundles import verify_bundle
from .cards import Cards
from .journal import Journal,write
from .snapshot import compatible
from .trees import git,commit_id


class Delivery:
    def __init__(self,db,activity,repo,initial,modules):
        self.db,self.repo,self.activity,self.modules = db,repo,activity,modules
        self.source = False
        self.initial = initial
        self.journal,self.cards = Journal(db),Cards(db)
        with write(db):
            db.execute("CREATE TABLE IF NOT EXISTS versions(sha TEXT PRIMARY KEY, body TEXT)")
            db.execute("UPDATE active SET bundle=? WHERE bundle='initial'",(commit_id(initial),))
            db.execute("INSERT OR IGNORE INTO versions VALUES(?,?)",
                       (initial,json.dumps(dict(root=str(repo),commit=initial))))

    def version(self,sha):
        row = self.db.execute("SELECT body FROM versions WHERE sha=?",(sha,)).fetchone()
        return json.loads(row[0]) if row else None

    def valid(self,bundle):
        if not bundle:
            return False
        if "digest" in bundle:
            return verify_bundle(bundle)
        if self.source and (bundle["commit"]==self.initial or bundle.get("manual")):
            return git(self.repo,"rev-parse","HEAD") in (bundle["commit"],self.journal.current()["bundle"])
        return git(self.repo,"rev-parse","HEAD") == bundle["commit"] and not git(
            self.repo,"diff","--name-only","HEAD")

    def reload_source(self,expected):
        """An explicit local owner action, independent of proposal acceptance."""
        current = self.journal.current()
        if not self.source or expected != current["generation"]:
            return "stale"
        if self.activity.drain():
            return "draining"
        tip = git(self.repo,"rev-parse","HEAD")
        with write(self.db):
            self.db.execute("INSERT OR IGNORE INTO versions VALUES(?,?)",
                (tip,json.dumps(dict(root=str(self.repo),commit=tip,manual=True))))
            self.journal.switch(expected,tip)
            if tip == current["bundle"]:
                self.db.execute("UPDATE active SET previous=?",(current["previous"],))
        return "restoring"

    async def transition(self,cid,expected):
        current = self.journal.current()
        card = self.cards.get(cid)
        if current["generation"] != expected or current["phase"] != "running":
            return "stale"
        if card["state"] != "waiting":
            self.activity.resume()
            return "cancelled"
        if not self.cards.current_import(card):
            with write(self.db):
                card.update(state="outdated",checks={},scope=None,blockers=["decisions_changed"])
                self.cards.save(card,"decisions_changed")
            self.activity.resume()
            return "stale"
        if self.activity.drain():
            return "draining"
        bundle = card["bundle"]
        if self.source and (git(self.repo,"status","--porcelain") or
                            git(self.repo,"rev-parse","HEAD")!=current["bundle"]):
            with write(self.db):
                card.update(state="deferred",blockers=["Сохраните изменения в папке исходников"])
                self.cards.save(card,"dirty_source")
            self.activity.resume()
            return "blocked"
        valid = (card["base"] == current["bundle"] and card["checks"].get("ok") is True
                 and bundle and bundle["policy"]["base"] == current["bundle"]
                 and bundle["modules"] == self.modules() and self.valid(bundle)
                 and compatible(self.db,bundle["commit"]))
        with write(self.db):
            if self.cards.get(cid)["version"] != card["version"]:
                self.activity.resume()
                return "stale"
            if not valid:
                card.update(state="review",checks={},blockers=["recheck_required"])
                self.cards.save(card,"invalidated")
                self.activity.resume()
                return "blocked"
            self.db.execute("INSERT OR REPLACE INTO versions VALUES(?,?)",
                            (bundle["commit"],json.dumps(bundle)))
            self.journal.switch(expected,bundle["commit"])
            card.update(state="committed")
            self.cards.save(card,"committed")
        return "restoring"

    async def rollback(self,target,expected):
        current = self.journal.current()
        if (target != current["previous"] or current["generation"] != expected or
                current["phase"] != "running"):
            return "stale"
        if self.activity.drain():
            return "draining"
        if self.source and (git(self.repo,"status","--porcelain") or
                            git(self.repo,"rev-parse","HEAD")!=current["bundle"]):
            self.activity.resume()
            return "blocked"
        version = self.version(target)
        if not self.valid(version) or not compatible(self.db,target) or (
                (Path(version["root"])/"pyproject.toml").exists() and
                not await asyncio.to_thread(probe,Path(version["root"]))):
            self.activity.resume()
            return "blocked"
        self.journal.switch(expected,target)
        return "restoring"

    def ready(self,generation):
        current = self.journal.current()
        if generation != current["generation"] or not self.valid(self.version(current["bundle"])):
            raise ValueError("Invalid activation")
        target = current["bundle"]
        for name,sha in (("approved",target),("running",target),("previous",current["previous"])):
            if sha:
                git(self.repo,"update-ref","refs/emrg/"+name,sha)
        with write(self.db):
            for card in self.cards.all():
                if (card["state"]=="applied" and current["phase"]=="restoring"
                        and (card["bundle"] or {}).get("commit")==current["previous"]
                        and card["base"]==target):
                    card.update(state="rolled_back")
                    self.cards.save(card,"rolled_back")
                if card["state"] == "committed":
                    if (card["bundle"] or {}).get("commit") == target:
                        card.update(state="applied",applications=card["applications"]+1)
                    else:
                        card.update(state="review",checks={},blockers=["startup_failed"])
                    self.cards.save(card,card["state"])
            for other in self.cards.all():
                if "base_changed" not in other["blockers"] and other["base"] != target and other["state"] in ("review","waiting","checking","deferred","editing","rechecking"):
                    other.update(state="review",checks={},scope=None,blockers=["base_changed"])
                    self.cards.save(other,"base_changed")
            self.db.execute("UPDATE active SET phase='running' WHERE generation=?",(generation,))
        self.activity.resume()
