import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from emrg.fork.activity import Activity
from emrg.fork.bundles import fingerprint, prepare_bundle
from emrg.fork.control import Control
from emrg.fork.delivery import Delivery
from emrg.fork.initiative import Queue
from emrg.fork.initiative_cards import InitiativeCards, build_proposal
from emrg.fork.state import open_state
from emrg.fork.trees import Trees, git
from tests.test_fork_trees import repository


@pytest.fixture
def stand(tmp_path, monkeypatch):
    repo, _ = repository(tmp_path)
    (repo / "owned.md").write_text("original", encoding="utf-8")
    notes = repo / "emrg/fork/notes.py"
    notes.parent.mkdir(parents=True)
    source = (Path(__file__).resolve().parents[1] / "emrg/fork/notes.py").read_text(encoding="utf-8")
    notes.write_bytes(source.replace('resolved = "missing"', 'resolved = "open"', 1).encode())
    git(repo, "add", "--", "owned.md", "emrg/fork/notes.py")
    git(repo, "commit", "-m", "Synthetic notes and ordinary document")
    base = git(repo, "rev-parse", "HEAD")
    (tmp_path / "install.json").write_text(json.dumps({"format": 1}), encoding="utf-8")
    db = open_state(tmp_path, "local")
    modules = {}
    activity = Activity()
    delivery = Delivery(db, activity, repo, base, lambda: modules)
    delivery.source = True
    queue = Queue(tmp_path, "local")
    queue.configure("auto", ["defect"], ["provider / model"], "binding", 0,
                    limits={"idle_seconds": 1, "interval_seconds": 1})
    runtime = SimpleNamespace(root=tmp_path, repo=repo, db=db, cards=delivery.cards,
                              journal=delivery.journal, generation=1, activity=activity,
                              delivery=delivery, initiatives=queue,
                              initiative_current=queue.valid, profile_binding="binding",
                              initiative_runtime=SimpleNamespace(notes_healthy=True, review_allowed=lambda: True))
    monkeypatch.setattr("emrg.fork.initiative_cards.profile_revision",
                        lambda runtime: runtime.profile_binding)
    layer = InitiativeCards(runtime)
    delivery.initiative = layer
    return runtime, layer


def job_for(runtime, sources, now=2):
    q = runtime.initiatives
    q.submit("defect", "restore", sources)
    q.sync(now, runtime.generation, runtime.profile_binding, busy=False)
    job = q.claim(now, runtime.generation)
    assert job is not None
    return job


def proposal_for(runtime, job, *, changes=None, name="proof", summary="Synthetic report", proof=None):
    base = runtime.journal.current()["bundle"]
    counter = len(list((runtime.root / "trees").glob("*")))
    work = Trees(runtime.repo, runtime.root / "trees").prepare(base, f"test-{counter}")
    changes = changes or [{"path": "owned.md", "old": "original", "new": "value=2", "operation": "replace"}]
    for change in changes:
        path = work / change["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(change["new"].encode("utf-8"))
    git(work, "add", "--", *[row["path"] for row in changes])
    git(work, "commit", "-m", f"Checked candidate {counter}")
    sealed = {"status": "ok", "commit": git(work, "rev-parse", "HEAD"),
              "tree": git(work, "rev-parse", "HEAD^{tree}"), "revision": name}
    proof = proof or {"ready": True, "revision": name, "reason": "independent_automatic_pass",
                      "reviews": {}, "dissent": []}
    return build_proposal(runtime, job, sealed, changes, proof, summary=summary)


def decide(layer, card, action="accept", rid="decision", comment="", scope=None):
    return layer.decide(card["id"], card["rev"], card["version"], action, rid, comment, scope)


def test_one_file_revision_request_keeps_local_comment_without_omission(stand):
    runtime, layer = stand
    job = job_for(runtime, ["missing:8"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    assert runtime.initiatives.finish(job, "done")
    card = runtime.cards.get(cid)
    assert decide(layer, card, "condition", rid="invalid-omission", comment="Omit it",
                  scope={"omit": card["paths"]}) == "invalid"
    assert decide(layer, card, "revise", rid="feedback", comment="Compare a second example") == "rechecking"
    revised = runtime.cards.get(cid)
    assert revised["comments"] == ["Compare a second example"]
    assert revised["scope"] is None and not revised["approved"]
    retry = job_for(runtime, job["sources"], 3)
    assert layer.retry_scope(retry) == {"different": fingerprint(card["changes"])}
    assert "Compare a second example" not in repr(retry)
    changed = [{"path": "owned.md", "old": "original", "new": "second example", "operation": "replace"}]
    assert layer.stage(retry, {"proposal": proposal_for(runtime, retry, changes=changed, name="second")}) == cid
    updated = runtime.cards.get(cid)
    assert updated["rev"] == card["rev"] + 1 and not updated["approved"]
    assert decide(layer, card, rid="old-revision") == "stale"


def test_condition_and_partial_erasure(stand):
    runtime, layer = stand
    job = job_for(runtime, ["note:7:2", "missing:8"])
    changes = [
        {"path": "owned.md", "old": "original", "new": "value=2", "operation": "replace"},
        {"path": "extra.md", "old": "", "new": "checked=True", "operation": "create"},
    ]
    proposal = proposal_for(runtime, job, changes=changes)
    cid = layer.stage(job, {"proposal": proposal})
    assert runtime.initiatives.finish(job, "done")
    parent = runtime.cards.get(cid)
    assert decide(layer, parent, "condition", rid="unstructured", comment="Private constraint") == "invalid"
    assert decide(layer, parent, "condition", comment="Omit the extra file",
                  scope={"omit": ["extra.md"]}) == "rechecking"
    assert decide(layer, parent, rid="stale") == "stale"
    child_job = job_for(runtime, job["sources"], 3)
    assert layer.retry_scope(child_job) == {"retain": {"owned.md": parent["changes"]["owned.md"]},
                                            "commit": parent["bundle"]["commit"]}
    child = proposal_for(runtime, child_job, changes=changes[:1], name="rechecked")
    assert layer.stage(child_job, {"proposal": child}) == cid
    assert runtime.initiatives.finish(child_job, "done")
    card = runtime.cards.get(cid)
    assert card["state"] == "review" and card["rev"] == parent["rev"] + 1
    assert decide(layer, card, rid="exact", comment="Synthetic sensitive comment") == "accepted"
    assert layer.revoke_basis(7)["state"] == "rechecking"
    assert decide(layer, card, rid="exact", comment="Synthetic sensitive comment") == "stale"
    assert not runtime.cards.get(cid)["bundle"]
    assert "Synthetic sensitive comment" not in "\n".join(runtime.db.iterdump())
    next_job = job_for(runtime, ["missing:8"], 4)
    assert layer.retry_scope(next_job) == {}
    assert layer.stage(next_job, {"proposal": proposal_for(runtime, next_job, changes=changes[:1], name="surviving")}) == cid
    assert runtime.initiatives.finish(next_job, "done")
    current = runtime.cards.get(cid)
    assert current["state"] == "review" and not current["approved"]
    assert layer.revoke_basis(8)["state"] == "closed"
    assert runtime.cards.get(cid)["state"] == "closed"


@pytest.mark.parametrize("change", ["modules", "profile", "generation", "stop"])
def test_approval_expires_on_binding_change(stand, change):
    runtime, layer = stand
    job = job_for(runtime, ["observation:scenario"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    card = runtime.cards.get(cid)
    assert decide(layer, card) == "accepted"
    if change == "modules":
        runtime.delivery.modules()["new"] = {"id": "new"}
    elif change == "profile":
        runtime.profile_binding = "cleared"
    elif change == "generation":
        runtime.generation += 1
    else:
        runtime.initiatives.stop()
    assert layer.revalidate(cid) in ("stale", "blocked")
    assert runtime.cards.get(cid)["state"] != "waiting"


def test_module_recheck_requires_fresh_owner_review(stand):
    runtime, layer = stand
    job = job_for(runtime, ["observation:scenario"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    assert runtime.initiatives.finish(job, "done")
    parent = runtime.cards.get(cid)
    assert decide(layer, parent) == "accepted"
    runtime.delivery.modules()["new"] = {"id": "new"}
    layer.invalidate("modules_changed")
    assert decide(layer, parent) == "stale"
    assert decide(layer, runtime.cards.get(cid), "recheck", "recheck") == "rechecking"
    fresh = job_for(runtime, job["sources"], 3)
    assert layer.stage(fresh, {"proposal": proposal_for(runtime, fresh)}) == cid
    current = runtime.cards.get(cid)
    assert (current["rev"], current["state"], current["approved"]) == (parent["rev"] + 1, "review", False)


def test_stable_goal_ban_applies_after_rewording(stand):
    runtime, layer = stand
    job = job_for(runtime, ["observation:scenario"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    assert decide(layer, runtime.cards.get(cid), "forbid") == "rejected"
    assert runtime.initiatives.finish(job, "done")
    fresh = job_for(runtime, ["observation:other"], 3)
    proposal = proposal_for(runtime, fresh, summary="Reworded title")
    assert not layer.goal_allowed(fresh)
    assert layer.stage(fresh, {"proposal": proposal}) is None
    assert decide(layer, runtime.cards.get(cid), "permit_goal", "permit") == "goal_allowed"
    assert layer.goal_allowed(fresh)


def test_review_presentation_and_bundle_cannot_drift(stand):
    runtime, layer = stand
    job = job_for(runtime, ["observation:scenario"])
    proposal = proposal_for(runtime, job)
    assert layer.stage(job, {"proposal": {**proposal, "diff": "Unrelated diff"}}) is None
    fake = {**proposal, "changes": {"owned.md": fingerprint(["original", "unreviewed", "replace"])}}
    bundle = proposal["bundle"]
    policy = {**bundle["policy"], "changes": fingerprint(fake["changes"])}
    fake["bundle"] = prepare_bundle(Path(bundle["root"]), bundle["modules"], policy)
    assert layer.stage(job, {"proposal": fake}) is None
    cid = layer.stage(job, {"proposal": proposal})
    card = runtime.cards.get(cid)
    assert decide(layer, card) == "accepted"
    card = runtime.cards.get(cid)
    card["proof"]["dissent"] = [{"kind": "privacy"}]
    with runtime.db:
        runtime.cards.save(card, "unexpected")
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "blocked"
    assert runtime.journal.current()["generation"] == 1


def test_revocation_recovers_after_queue_unavailable(stand, monkeypatch):
    runtime, layer = stand
    job = job_for(runtime, ["note:7:2", "missing:8"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    card = runtime.cards.get(cid)
    assert decide(layer, card) == "accepted"
    revoke = runtime.initiatives.revoke

    def offline(_):
        raise OSError("Queue unavailable")

    monkeypatch.setattr(runtime.initiatives, "revoke", offline)
    assert layer.revoke_basis(7)["state"] == "rechecking"
    assert runtime.cards.get(cid)["bundle"] is None
    assert runtime.db.execute("SELECT source FROM initiative_revocations").fetchone()[0] == "note:7:2"
    monkeypatch.setattr(runtime.initiatives, "revoke", revoke)
    InitiativeCards(runtime)
    assert not runtime.db.execute("SELECT 1 FROM initiative_revocations").fetchone()
    assert not runtime.initiatives.valid(job)
    remaining = job_for(runtime, ["missing:8"], 3)
    assert "note:7:2" not in remaining["sources"]
    assert layer.stage(remaining, {"proposal": proposal_for(runtime, remaining, name="fresh")}) == cid
    assert runtime.cards.get(cid)["state"] == "review"


def test_control_replay_and_generic_delivery_gate(stand):
    runtime, layer = stand
    job = job_for(runtime, ["observation:scenario"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job)})
    card = runtime.cards.get(cid)
    assert runtime.cards.decide(cid, card["rev"], card["version"], "accept", "generic") == "unchecked"
    control = Control(runtime.db)
    control.initiative = layer
    payload = dict(op="decide", id=cid, action="accept", rid="exact",
                   rev=card["rev"], version=card["version"])
    assert control.dispatch("agent", payload)["status"] == "denied"
    assert control.dispatch("owner", payload)["status"] == "accepted"
    assert control.dispatch("owner", payload)["status"] == "accepted"
    runtime.delivery.initiative = None
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "blocked"
    assert runtime.journal.current()["generation"] == 1
