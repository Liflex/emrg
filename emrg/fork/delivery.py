"""Controller cutover. A committed generation cannot take work until ready()."""
import json
from pathlib import Path
import asyncio
from bootstrap.authority import protected_transition

from .probe import probe

from .bundles import verify_bundle
from .cards import Cards
from .initiative_switch import known_commit, read_switch, record_switch, register
from .journal import Journal,write
from .snapshot import compatible
from .trees import git,commit_id


class Delivery:
    def __init__(self,db,activity,repo,initial,modules):
        self.db,self.repo,self.activity,self.modules = db,repo,activity,modules
        self.source = False
        self.initiative = None
        self.initial = initial
        self.journal,self.cards = Journal(db),Cards(db)
        with write(db):
            register(db)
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
            if known_commit(self.db, tip):
                self.activity.resume()
                return "blocked"
            if self.initiative is not None:
                self.initiative.invalidate("initiative_generation_changed")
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
        bundle = card["bundle"] if isinstance(card["bundle"], dict) else {}
        policy = bundle.get("policy")
        policy = policy if isinstance(policy, dict) else {}
        initiated = (card["source"] == "initiative"
                     or bool(policy.get("initiative"))
                     or known_commit(self.db, bundle.get("commit")))
        if initiated and (card["source"] != "initiative" or not self.source or self.initiative is None):
            with write(self.db):
                card.update(state="review", checks={}, approved=False, blockers=["initiative_unsealed"])
                self.cards.save(card, "initiative_unsealed")
            self.activity.resume()
            return "blocked"
        if self.source and (git(self.repo,"status","--porcelain") or
                            git(self.repo,"rev-parse","HEAD")!=current["bundle"]):
            with write(self.db):
                card.update(state="deferred",blockers=["Сохраните изменения в папке исходников"])
                self.cards.save(card,"dirty_source")
            self.activity.resume()
            return "blocked"
        valid = (card["base"] == current["bundle"] and card["checks"].get("ok") is True
                 and bundle.get("commit") and policy.get("base") == current["bundle"]
                 and bundle.get("modules") == self.modules() and self.valid(bundle)
                 and compatible(self.db,bundle["commit"]))
        try:
            protected = valid and protected_transition(
                Path(bundle["root"]), current["bundle"], bundle["commit"], initiative=initiated)
        except (OSError, ValueError):
            protected = True
        valid = valid and not protected
        if initiated:
            valid = valid and compatible(self.db, current["bundle"])
        with write(self.db):
            if self.cards.get(cid)["version"] != card["version"]:
                self.activity.resume()
                return "stale"
            if initiated and self.initiative.revalidate(cid) != "ok":
                self.activity.resume()
                return "blocked"
            if not valid:
                reason = "initiative_protection" if protected else "recheck_required"
                card.update(state="review",checks={},approved=False,blockers=[reason])
                self.cards.save(card,"invalidated")
                self.activity.resume()
                return "blocked"
            self.db.execute("INSERT OR REPLACE INTO versions VALUES(?,?)",
                            (bundle["commit"],json.dumps(bundle)))
            if initiated:
                self.initiative.record_switch(card, expected)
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
        marker = read_switch(self.db, expected)
        initiated = bool(marker or known_commit(self.db, current["bundle"]) or known_commit(self.db, target)
                         or (version or {}).get("policy", {}).get("initiative"))
        if initiated and (not self.source or any(
                card.get("redacted") and card.get("installed_commit") == target
                for card in self.cards.all())):
            self.activity.resume()
            return "blocked"
        try:
            protected = protected_transition(self.repo, target, current["bundle"], initiative=initiated)
        except (OSError, ValueError):
            protected = True
        if protected or not self.valid(version) or not compatible(self.db,target) or (
                (Path(version["root"])/"pyproject.toml").exists() and
                not initiated and not await asyncio.to_thread(probe,Path(version["root"]))):
            self.activity.resume()
            return "blocked"
        with write(self.db):
            if self.journal.current() != current or (
                    self.source and (git(self.repo,"status","--porcelain")
                                     or git(self.repo,"rev-parse","HEAD") != current["bundle"])):
                self.activity.resume()
                return "stale"
            if initiated:
                branch = git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
                record_switch(self.db, expected + 1, current["bundle"], target, branch,
                              kind="rollback")
            if self.initiative is not None:
                self.initiative.invalidate("initiative_generation_changed")
            self.journal.switch(expected,target)
        return "restoring"

    def ready(self,generation):
        current = self.journal.current()
        bundle = self.version(current["bundle"])
        if generation != current["generation"] or not self.valid(bundle):
            raise ValueError("Invalid activation")
        target = current["bundle"]
        marker = read_switch(self.db, generation)
        if self.source and not marker:
            head = git(self.repo, "rev-parse", "HEAD")
            if bundle.get("policy", {}).get("initiative") or known_commit(self.db, target) or known_commit(self.db, head):
                raise PermissionError("Initiative source has no committed selection")
        if marker and (not self.source or marker["target"] != target
                       or git(self.repo, "rev-parse", "HEAD") != target
                       or git(self.repo, "status", "--porcelain")):
            raise ValueError("Invalid initiative activation")
        for name,sha in (("approved",target),("running",target),("previous",current["previous"])):
            if sha:
                git(self.repo,"update-ref","refs/emrg/"+name,sha)
        with write(self.db):
            for card in self.cards.all():
                commit = (card["bundle"] or {}).get("commit") or card.get("installed_commit")
                if (card["state"]=="applied" and current["phase"]=="restoring"
                        and commit==current["previous"]
                        and card["base"]==target):
                    card.update(state="rolled_back")
                    if card.get("followup"):
                        card["followup"]["rollback_available"] = False
                    self.cards.save(card,"rolled_back")
                if card["state"] == "committed":
                    if commit == target:
                        card.update(state="applied",applications=card["applications"]+1,approved=False)
                    else:
                        card.update(state="closed" if card.get("redacted") else "review", checks={},
                                    blockers=["startup_failed"], approved=False)
                    self.cards.save(card,card["state"])
                    if card["source"] == "initiative" and self.initiative is not None:
                        self.initiative.record_effect(card["id"], {"kind": "startup", "ok": commit == target})
            for other in self.cards.all():
                if "base_changed" not in other["blockers"] and other["base"] != target and other["state"] in ("review","waiting","checking","deferred","editing","rechecking"):
                    other.update(state="review",checks={},scope=None,blockers=["base_changed"])
                    self.cards.save(other,"base_changed")
            self.db.execute("UPDATE active SET phase='running' WHERE generation=?",(generation,))
        self.activity.resume()
