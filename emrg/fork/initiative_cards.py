"""Local review and revocation for independently checked initiative proposals."""
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from bootstrap.authority import Authority, _git as source_git, protected_transition

from .bundles import fingerprint, prepare_bundle, verify_bundle
from .cards import OPEN, PENDING
from .initiative_runtime import profile_revision
from .initiative_switch import record_switch
from .journal import write
from .laboratory import card_policy
from .trees import Trees, commit_id, file_at, git


_ERRORS = (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError, TypeError, KeyError)
_CARD_FIELDS = ("summary", "paths", "diff", "checks", "changes", "permissions", "modules",
                "bundle", "proof", "evidence")
_SOURCES = re.compile(r"(?:note|missing):(\d+)(?::\d+)?\Z")
_REDACTED = "Основание инициативы отозвано"


def _proof_matches(proof, revision):
    if proof["ready"] is not True or proof["revision"] != revision or proof.get("dissent") != []:
        return False
    if proof["reason"] == "independent_automatic_pass":
        return proof.get("reviews", {}) == {}
    if proof["reason"] != "independent_review_pass":
        return False
    participants = proof["participants"]
    reviews = proof["reviews"]
    return (len(participants) == 2 and participants.keys() == reviews.keys()
            and len({row["identity"] for row in participants.values()}) == 2
            and all(row["status"] == "pass" for row in reviews.values()))


def _change_paths(repo, base, target):
    return git(repo, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z",
               base, target, "--").rstrip("\0").split("\0")


def _content_at(repo, revision, path):
    entry = source_git(repo, "ls-tree", "-z", revision, "--", path)
    if not entry:
        return None
    if entry.split(b" ", 1)[0] not in (b"100644", b"100755"):
        raise ValueError("Unsupported initiative file")
    return source_git(repo, "show", f"{revision}:{path}").decode("utf-8")


def _file_change(repo, base, target, path):
    old, new = (_content_at(repo, commit, path) for commit in (base, target))
    if old == new:
        raise ValueError("Initiative candidate has no content change")
    return old, new, "create" if old is None else "delete" if new is None else "replace"


def _diff(repo, base, target):
    return git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", base, target, "--")


def _goal(job):
    # Queue topics are canonical controller identifiers. Model titles never identify a goal.
    kind = "defect" if job["kind"] == "risk" else job["kind"]
    return fingerprint([kind, job["topic"]])


def _branch(repo):
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD")


def build_proposal(runtime, job, sealed, changes, proof, *, summary, evidence=None):
    """Package one Lab.seal receipt and its exact challenge evidence without executing code."""
    base = runtime.journal.current()["bundle"]
    target = commit_id(sealed["commit"])
    if (sealed["status"] != "ok" or not _proof_matches(proof, sealed["revision"])
            or not runtime.initiative_current(job)
            or git(runtime.repo, "rev-list", "--parents", "-n", "1", target) != f"{target} {base}"
            or git(runtime.repo, "rev-parse", target + "^{tree}") != sealed["tree"]):
        raise ValueError("Unchecked initiative candidate")
    paths = _change_paths(runtime.repo, base, target)
    if not paths or paths != sorted({change["path"] for change in changes}):
        raise ValueError("Initiative path mismatch")
    patch = {}
    for change in changes:
        path = change["path"]
        file_at(runtime.repo, path)
        old, new, operation = _file_change(runtime.repo, base, target, path)
        if (old or "", new or "", operation) != (change["old"], change["new"], change["operation"]):
            raise ValueError("Reviewed initiative content changed")
        patch[path] = fingerprint([old, new, operation])
    diff = _diff(runtime.repo, base, target)
    if not diff or len(diff) > 2_000_000 or "Binary files " in diff:
        raise ValueError("Manual inspection required")
    trees = Trees(runtime.repo, runtime.root / "trees")
    name = "initiative-" + target
    work = trees.root / name
    if not work.exists():
        work = trees.prepare(target, name)
    if (work.resolve() != work or git(work, "rev-parse", "HEAD") != target
            or git(work, "status", "--porcelain", "--ignored")):
        raise ValueError("Initiative materialization changed")
    modules = runtime.delivery.modules()
    bundle = prepare_bundle(work, modules, {"base": base, "checks": ["independent"],
                                          "initiative": sealed["revision"],
                                          "proof": fingerprint(proof), "changes": fingerprint(patch),
                                          "diff": fingerprint(diff),
                                          "job": fingerprint([job["id"], job["attempt"]])})
    return dict(bundle=bundle, changes=patch, paths=paths, diff=diff, permissions=paths,
                checks={"ok": True, "independent": True}, modules=sorted(modules),
                summary=summary, proof=proof, evidence=evidence or {})


def seal_review(result, inputs):
    """Bind the displayed evidence to its checked bundle and local review context."""
    return fingerprint({"review": {key: result[key] for key in _CARD_FIELDS}, "inputs": inputs})


class InitiativeCards:
    def __init__(self, runtime):
        self.runtime = runtime
        self.cards = runtime.cards
        self.db = runtime.db
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("""CREATE TABLE IF NOT EXISTS initiative_reviews (
            cid TEXT PRIMARY KEY, body TEXT NOT NULL
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS initiative_goals (
            goal TEXT PRIMARY KEY
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS initiative_effects (
            cid TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(cid, kind)
        )""")
        self.db.execute("CREATE TABLE IF NOT EXISTS initiative_revocations (source TEXT PRIMARY KEY)")
        self.recover()

    def _record(self, cid):
        row = self.db.execute("SELECT body FROM initiative_reviews WHERE cid=?", (cid,)).fetchone()
        try:
            record = json.loads(row[0]) if row else None
            return record if isinstance(record, dict) else None
        except ValueError:
            return None

    def _save(self, cid, record):
        self.db.execute("INSERT OR REPLACE INTO initiative_reviews VALUES (?,?)",
                        (cid, json.dumps(record)))

    def _binding(self, kind):
        r = self.runtime
        if r.initiatives is None:
            raise ValueError("Initiative queue unavailable")
        authority_revision, stopped = Authority(r.root).status()
        status = r.initiatives.status()
        direction = "defect" if kind == "risk" else kind
        if (status["mode"] != "auto" or direction not in status["directions"] or not status["routes"]
                or status["reason"] in {"stopped", "profile", "crashes", "clock"}
                or self.db.execute("SELECT 1 FROM initiative_revocations").fetchone()
                or stopped):
            raise ValueError("Initiative authority withdrawn")
        return dict(profile=profile_revision(r), modules=r.delivery.modules(), generation=r.generation,
                    branch=_branch(r.repo), base=r.journal.current()["bundle"], schema=1,
                    authority_revision=authority_revision,
                    permission=fingerprint({key: status[key] for key in
                                            ("mode", "directions", "routes", "limits")}))

    def _banned(self, goal):
        return self.db.execute("SELECT 1 FROM initiative_goals WHERE goal=?", (goal,)).fetchone() is not None

    def goal_allowed(self, job):
        return not self._banned(_goal(job))

    def retry_scope(self, job):
        """Resolve an exact retry to its local structured scope and checked commit."""
        markers = {source for source in job["sources"] if source.startswith("revision:")}
        if not markers:
            return {}
        if len(markers) != 1:
            return None
        revision, stopped = Authority(self.runtime.root).status()
        if stopped:
            return None
        sources = set(job["sources"]) - markers
        for card in self.cards.all():
            if card["source"] != "initiative" or card["state"] != "rechecking":
                continue
            record = self._record(card["id"])
            if (not record or record.get("retry") not in markers or record["context"]["goal"] != _goal(job)
                    or record.get("retry_authority_revision") != revision
                    or set(record["context"]["sources"]) != sources):
                continue
            if "omission" in record:
                return {"retain": record["omission"], "commit": card["bundle"]["commit"]}
            return {"different": record["patch"]} if record.get("patch") and not record.get("allow_same") else {}
        return None

    def _validate_proposal(self, review, base):
        bundle = review["bundle"]
        policy = bundle["policy"]
        repo, target = self.runtime.repo, bundle["commit"]
        paths = _change_paths(repo, base, target)
        excluded = set(card_policy(c for c in self.cards.all() if c["source"] != "initiative")["excluded"])
        return (review["checks"]["ok"] is True and review["checks"]["independent"] is True
                and review["paths"] == review["permissions"] == paths
                and bool(paths) and set(review["changes"]) == set(paths)
                and not (set(paths) & excluded)
                and policy["base"] == base
                and policy["changes"] == fingerprint(review["changes"])
                and policy["diff"] == fingerprint(review["diff"])
                and policy["proof"] == fingerprint(review["proof"])
                and _proof_matches(review["proof"], policy["initiative"])
                and ("emrg/fork/notes.py" not in map(str.casefold, paths)
                     or review["proof"]["reason"] == "independent_review_pass")
                and bundle["schema"] == bundle["controller"] == 1
                and bundle["modules"] == self.runtime.delivery.modules()
                and Path(bundle["root"]).resolve().parent == (self.runtime.root / "trees").resolve()
                and verify_bundle(bundle)
                and review["diff"] == _diff(repo, base, target)
                and review["changes"] == {path: fingerprint(_file_change(repo, base, target, path))
                                          for path in paths})

    def stage(self, job, result):
        proposal = result.get("proposal")
        if not proposal or not self.runtime.delivery.source or not self.runtime.initiative_current(job):
            return None
        goal = _goal(job)
        attempt = fingerprint([job["id"], job["attempt"]])
        sources = sorted(source for source in set(job["sources"]) if not source.startswith("revision:"))
        revision_sources = set(job["sources"]) - set(sources)
        try:
            with write(self.db):
                if not self.goal_allowed(job) or not sources:
                    return None
                binding = self._binding(job["kind"])
                if (binding["generation"] != job["generation"]
                        or proposal["bundle"]["policy"]["job"] != attempt
                        or not self._validate_proposal(proposal, binding["base"])):
                    return None
                review = {key: proposal[key] for key in _CARD_FIELDS}
                if not isinstance(review["summary"], str) or not review["summary"].strip():
                    return None
                cost = result.get("model_cost")
                if isinstance(cost, dict):
                    review["evidence"] = {**review["evidence"], "cost": {
                        key: value for key, value in cost.items() if key in {"calls", "tokens"}
                        and type(value) is int and value >= 0}}
                trial = result.get("comparison")
                if isinstance(trial, dict):
                    review["evidence"] = {**review["evidence"], "comparison": fingerprint(trial),
                                          "choice": trial.get("choice")}
                patch = fingerprint(review["changes"])
                context = dict(binding, goal=goal, attempt=attempt, sources=sources)
                record = dict(context=context, kind=job["kind"], topic=job["topic"],
                              seal=seal_review(review, context), patch=patch, approved=None)
                candidate = None
                for card in self.cards.all():
                    prior = self._record(card["id"]) if card["source"] == "initiative" else None
                    if not prior or prior["context"]["goal"] != goal:
                        continue
                    if prior["context"].get("attempt") == attempt and prior.get("seal") == record["seal"]:
                        return card["id"]
                    if card["state"] == "rejected" and prior.get("patch") == patch:
                        return None
                    if prior["context"].get("sources") != sources:
                        continue
                    if (card["state"] == "rechecking" and candidate is None
                            and (not prior.get("retry") or prior["retry"] in revision_sources)):
                        candidate = (card, prior)
                    elif card["state"] in (OPEN | {"waiting", "committed"}):
                        return None
                if revision_sources and candidate is None:
                    return None
                if (not self.runtime.initiative_current(job)
                        or Authority(self.runtime.root).status() != (binding["authority_revision"], False)):
                    return None
                protected = protected_transition(self.runtime.repo, binding["base"],
                                                 review["bundle"]["commit"], initiative=True)
                blockers = ["initiative_protection"] if protected else []
                if candidate:
                    card, prior = candidate
                    expected = prior.get("omission")
                    if ((expected is not None and review["changes"] != expected)
                            or not prior.get("allow_same") and prior.get("patch") == patch):
                        return None
                    cid = card["id"]
                    card.update(review, state="review", base=binding["base"], scope=None,
                                blockers=blockers, previous_diff=card["diff"], rev=card["rev"] + 1,
                                redacted=False, approved=False)
                    self.cards.save(card, "initiative_checked")
                else:
                    cid = self.cards.create("initiative", binding["base"], state="review",
                                            blockers=blockers, approved=False, **review)
                record["revision"] = proposal["bundle"]["policy"]["initiative"]
                self._save(cid, record)
                self.db.execute("INSERT OR IGNORE INTO initiative_commits VALUES (?)",
                                (review["bundle"]["commit"],))
                return cid
        except _ERRORS:
            return None

    def _verified(self, card, record):
        binding = self._binding(record["kind"])
        context = record["context"]
        return (card["source"] == "initiative" and not self._banned(context["goal"])
                and all(context.get(key) == value for key, value in binding.items())
                and binding["base"] == card["base"] == git(self.runtime.repo, "rev-parse", "HEAD")
                and self.runtime.journal.current()["phase"] == "running"
                and not git(self.runtime.repo, "status", "--porcelain")
                and record["seal"] == seal_review(card, context)
                and self._validate_proposal(card, binding["base"]))

    def _reviewable(self, card, record):
        try:
            return bool(record and self._verified(card, record) and not protected_transition(
                self.runtime.repo, card["base"], card["bundle"]["commit"], initiative=True))
        except _ERRORS:
            return False

    def _retry(self, record):
        context = record["context"]
        try:
            if (not self._banned(context["goal"])
                    and Authority(self.runtime.root).status() == (record.get("retry_authority_revision"), False)):
                self.runtime.initiatives.submit(record["kind"], record["topic"],
                                                [*context["sources"], record["retry"]],
                                                owner=True, urgent=True)
        except _ERRORS:
            # The proposal stays unapproved until a new checked result is staged.
            pass

    def _flush_revocations(self):
        if self.runtime.initiatives is None:
            return False
        pending = self.db.execute("SELECT source FROM initiative_revocations").fetchall()
        try:
            for row in pending:
                self.runtime.initiatives.revoke(row["source"])
                with write(self.db):
                    self.db.execute("DELETE FROM initiative_revocations WHERE source=?", (row["source"],))
        except _ERRORS:
            return False
        return True

    def recover(self):
        if self._flush_revocations():
            for card in self.cards.all():
                if card["source"] == "initiative" and card["state"] == "rechecking":
                    record = self._record(card["id"])
                    if record and record.get("retry"):
                        self._retry(record)

    def _clear_approval(self, record):
        if record and record.get("approved"):
            self.db.execute("UPDATE decisions SET result='stale' WHERE rid=?", (record["approved"]["rid"],))
            record["approved"] = None

    def decide(self, cid, rev, version, action, rid, comment="", scope=None):
        if not rid or not isinstance(comment, str):
            raise ValueError("Invalid request")
        payload = json.dumps([cid, "initiative", fingerprint([rev, version, action, comment, scope])])
        retry = None
        with write(self.db):
            row = self.db.execute("SELECT payload,result FROM decisions WHERE rid=?", (rid,)).fetchone()
            if row:
                if row["payload"] != payload:
                    raise ValueError("Request ID conflict")
                return row["result"]
            card = self.cards.get(cid)
            record = self._record(cid)
            state = card["state"]
            if (rev, version) != (card["rev"], card["version"]):
                status = "stale"
            elif card["source"] != "initiative" or record is None:
                status = "unchecked"
            elif state == "rejected" and action == "permit_goal":
                self.db.execute("DELETE FROM initiative_goals WHERE goal=?", (record["context"]["goal"],))
                status = "goal_allowed"
            elif state == "applied" and action == "effect" and not card.get("redacted"):
                current = self.runtime.journal.current()
                if (current["generation"] != self.runtime.generation or current["phase"] != "running"
                        or current["bundle"] != (card["bundle"] or {}).get("commit")):
                    return "stale"
                if (not isinstance(scope, dict) or set(scope) != {"verdict"}
                        or scope["verdict"] not in ("better", "same", "worse")):
                    return "invalid"
                self.record_effect(cid, {"kind": "owner", "verdict": scope["verdict"]})
                status = "recorded"
            elif state in ("committed", "applied"):
                status = "rollback_required"
            elif action == "comment" and comment.strip() and state in OPEN:
                card["comments"].append(comment)
                self.cards.save(card, action)
                status = "commented"
            elif action == "accept" and state in OPEN:
                if not self._reviewable(card, record):
                    status = "blocked"
                else:
                    card.update(state="waiting", approved=True, scope=None)
                    self.cards.save(card, "initiative_accepted")
                    record["approved"] = dict(rev=rev, version=card["version"], rid=rid)
                    self._save(cid, record)
                    status = "accepted"
            elif ((state in OPEN and action in {"revise", "condition", "defer", "reject", "forbid"})
                  or state in OPEN and action == "recheck" and not card["checks"].get("ok")
                  or state in PENDING and action == "cancel"
                  or state in PENDING and (action == "forbid" or action == "reject" and scope == {"goal": True})
                  or state == "waiting" and action == "defer"):
                if action in ("condition", "revise") and not comment.strip():
                    return "comment_required"
                if action in ("condition", "revise", "recheck"):
                    authority_revision, stopped = Authority(self.runtime.root).status()
                    if stopped:
                        return "blocked"
                if action == "condition":
                    if (not isinstance(scope, dict) or set(scope) != {"omit"}
                            or not isinstance(scope["omit"], list)
                            or any(not isinstance(path, str) for path in scope["omit"])
                            or not set() < set(scope["omit"]) < set(card["paths"])):
                        return "invalid"
                    record["omission"] = {p: d for p, d in card["changes"].items() if p not in scope["omit"]}
                if action == "forbid" or action == "reject" and scope == {"goal": True}:
                    self.db.execute("INSERT OR IGNORE INTO initiative_goals VALUES (?)",
                                    (record["context"]["goal"],))
                if comment.strip():
                    card["comments"].append(comment)
                status = {"condition": "rechecking", "revise": "rechecking", "recheck": "rechecking",
                          "defer": "deferred",
                          "reject": "rejected", "forbid": "rejected", "cancel": "cancelled"}[action]
                card.update(state=status, approved=False, scope=scope if action == "condition" else None)
                self._clear_approval(record)
                if status == "rechecking":
                    card["checks"] = {}
                    record["allow_same"] = action == "recheck"
                    if record.get("retry"):
                        self.db.execute("INSERT OR IGNORE INTO initiative_revocations VALUES (?)", (record["retry"],))
                    record["retry"] = "revision:" + fingerprint([cid, rev, version])
                    record["retry_authority_revision"] = authority_revision
                    retry = record
                self.cards.save(card, action)
                self._save(cid, record)
            else:
                status = "closed"
            self.db.execute("INSERT INTO decisions VALUES (?,?,?)", (rid, payload, status))
        if retry and self._flush_revocations():
            self._retry(retry)
        return status

    def invalidate(self, reason):
        with write(self.db):
            for card in self.cards.all():
                if card["source"] == "initiative" and card["state"] in PENDING:
                    self._invalidate(card, self._record(card["id"]), reason)

    def invalidate_authority(self, revision):
        with write(self.db):
            for card in self.cards.all():
                if card["source"] != "initiative" or card["state"] not in PENDING:
                    continue
                record = self._record(card["id"])
                if record:
                    bound = (record.get("retry_authority_revision") if card["state"] == "rechecking"
                             else record["context"].get("authority_revision"))
                    if bound == revision:
                        continue
                if record and (retry := record.pop("retry", None)):
                    self.db.execute("INSERT OR IGNORE INTO initiative_revocations VALUES (?)", (retry,))
                    self._save(card["id"], record)
                self._invalidate(card, record, "authority_stopped")
        self._flush_revocations()

    def _invalidate(self, card, record, reason):
        if card["blockers"] != [reason] or card.get("approved") or card["state"] == "waiting":
            state = ("rechecking" if card["state"] == "rechecking"
                     and reason != "authority_stopped" else "review")
            card.update(state=state, approved=False, checks={}, scope=None, blockers=[reason])
            self.cards.save(card, reason)
        if record and record.get("approved"):
            self._clear_approval(record)
            self._save(card["id"], record)

    def revalidate(self, cid):
        with write(self.db):
            self._flush_revocations()
            allowed = self.runtime.initiative_runtime.review_allowed()
            card = self.cards.get(cid)
            if card["source"] != "initiative" or card["state"] != "waiting":
                return "stale"
            record = self._record(cid)
            approved = (record or {}).get("approved")
            if (not allowed or not isinstance(approved, dict)
                    or approved.get("rev") != card["rev"] or approved.get("version") != card["version"]
                    or not self._reviewable(card, record)):
                self._invalidate(card, record, "initiative_recheck_required")
                return "blocked"
            return "ok"

    def record_switch(self, card, expected):
        record = self._record(card["id"])
        record_switch(self.db, expected + 1, card["base"], card["bundle"]["commit"],
                      record["context"]["branch"], kind="forward", card=card["id"],
                      digest=card["bundle"]["digest"],
                      authority_revision=record["context"]["authority_revision"])

    def revoke_basis(self, note, installed=False):
        result = dict(state="missing", redacted=False, rollback_available=False)
        rechecks = []
        revoked = set()
        with write(self.db):
            for card in self.cards.all():
                if card["source"] != "initiative":
                    continue
                cid = card["id"]
                record = self._record(cid)
                if not record:
                    continue
                sources = record["context"].get("sources", [])
                matches = [source for source in sources if (match := _SOURCES.fullmatch(source))
                           and int(match[1]) == note]
                if not matches:
                    continue
                revoked.update(matches)
                retry = record.pop("retry", None)
                authority_revision = record.pop("retry_authority_revision", record["context"].get("authority_revision"))
                if retry:
                    revoked.add(retry)
                remaining = [source for source in sources if source not in matches]
                committed = installed or card["state"] in {"committed", "applied", "rolled_back"}
                state = card["state"] if committed else "rechecking" if remaining else "closed"
                if state == "rechecking":
                    record["retry"] = "revision:" + fingerprint([cid, card["rev"], card["version"], "basis"])
                    record["retry_authority_revision"] = authority_revision
                    rechecks.append(record)
                record["context"] = dict(goal=record["context"]["goal"], sources=remaining)
                record.update(approved=None, seal=None, patch=None, revision=None)
                record.pop("omission", None)
                target = (card["bundle"] or {}).get("commit") or card.get("installed_commit")
                for key in ("proof", "evidence", "changes", "operation", "effects", "followup"):
                    card.pop(key, None)
                card.update(summary=_REDACTED, state=state, checks={}, comments=[], dialog="",
                            diff="", previous_diff="", paths=[], permissions=[], modules=[], risks=[],
                            scope=None, blockers=["initiative_basis_revoked"], bundle=None,
                            redacted=True, approved=False)
                if committed:
                    card["installed_commit"] = target
                self.db.execute("DELETE FROM events WHERE cid=?", (cid,))
                self.db.execute("UPDATE decisions SET result='stale' WHERE json_extract(payload,'$[0]')=?",
                                (cid,))
                self.db.execute("DELETE FROM initiative_effects WHERE cid=?", (cid,))
                self.cards.save(card, "initiative_redacted" if committed else "initiative_revoked")
                self._save(cid, record)
                active = self.runtime.journal.current()
                if committed or result["state"] != "redacted":
                    result = dict(state="redacted" if committed else state, redacted=True,
                                  rollback_available=result["rollback_available"] or (
                                      committed and active["previous"] == card["base"] and
                                      active["bundle"] == target))
            self.db.executemany("INSERT OR IGNORE INTO initiative_revocations VALUES (?)",
                                ((source,) for source in revoked))
        if self._flush_revocations():
            for record in rechecks:
                self._retry(record)
        return result

    def record_effect(self, change, observation):
        kind = observation["kind"]
        if kind == "startup" and type(observation["ok"]) is bool:
            body = {"ok": observation["ok"]}
        elif kind == "operations" and isinstance(observation.get("environment"), str) and all(
                type(observation[key]) is int and observation[key] >= 0 for key in ("before", "after")):
            body = dict(environment=fingerprint(observation["environment"]),
                        before=observation["before"], after=observation["after"])
        elif kind == "owner" and observation["verdict"] in ("better", "same", "worse"):
            body = {"verdict": observation["verdict"]}
        else:
            raise ValueError("Invalid initiative observation")
        with write(self.db):
            card = self.cards.get(change)
            if card["source"] != "initiative" or card.get("redacted"):
                return
            self.db.execute("INSERT OR REPLACE INTO initiative_effects VALUES (?,?,?)",
                            (change, kind, json.dumps(body)))
            effects = {row["kind"]: json.loads(row["body"]) for row in self.db.execute(
                "SELECT kind,body FROM initiative_effects WHERE cid=?", (change,))}
            operations = effects.get("operations")
            worsened = bool(operations and operations["after"] > operations["before"]
                            or effects.get("owner", {}).get("verdict") == "worse")
            card["effects"] = effects
            if worsened:
                card["followup"] = {"state": "review", "previous": card["base"],
                                    "change": change, "rollback_available": card["state"] == "applied"}
            else:
                card.pop("followup", None)
            self.cards.save(card, "initiative_effect")
