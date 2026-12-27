import asyncio
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest

from bootstrap.authority import Authority, _git, protected_transition
from bootstrap.launch import restore, run_source, select_source, selected
from emrg.fork.bundles import prepare_bundle
from emrg.fork.challenge import challenge
from emrg.fork.instance import Runtime
from emrg.fork.routes import Route
from emrg.fork.trees import git
from tests.test_fork_initiative_cards import decide, job_for, proposal_for, stand


def reviewed(stand, *, changes=None):
    runtime, layer = stand
    job = job_for(runtime, ["note:7:2"])
    cid = layer.stage(job, {"proposal": proposal_for(runtime, job, changes=changes)})
    assert cid is not None
    cfg = dict(source=True, repo=str(runtime.repo), initial=runtime.journal.current()["bundle"])
    return runtime, layer, cid, cfg


def test_drain_revoke_and_no_replay(stand):
    runtime, layer, cid, _ = reviewed(stand)
    delivery = runtime.delivery
    card = runtime.cards.get(cid)
    token = delivery.activity.enter("chat")
    assert decide(layer, card) == "accepted"
    assert asyncio.run(delivery.transition(cid, 1)) == "draining"
    assert layer.revoke_basis(7)["state"] == "closed"
    delivery.activity.leave(token)
    assert asyncio.run(delivery.transition(cid, 1)) == "cancelled"
    assert decide(layer, card) == "stale"
    assert runtime.journal.current()["generation"] == 1


def test_ordinary_switch_and_rollback_preserve_new_data(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    delivery = runtime.delivery
    card = runtime.cards.get(cid)
    base = card["base"]
    target = card["bundle"]["commit"]
    assert decide(layer, card) == "accepted"
    assert asyncio.run(delivery.transition(cid, 1)) == "restoring"
    assert asyncio.run(delivery.transition(cid, 1)) == "stale"
    assert selected(runtime.root, cfg)[1] == 2
    for _ in range(2):
        select_source(runtime.root, cfg, 2)
    assert git(runtime.repo, "rev-parse", "HEAD") == target
    delivery.ready(2)
    assert runtime.cards.get(cid)["applications"] == 1
    runtime.journal.enqueue("after", "session", "synthetic input")
    runtime.journal.receive("after", 2)
    runtime.journal.start("after", 2)
    runtime.journal.finish("after", 2, "new data")
    layer.record_effect(cid, {"kind": "operations", "environment": "fixture",
                              "before": 1, "after": 2})
    layer.record_effect(cid, {"kind": "owner", "verdict": "worse"})
    assert runtime.db.execute("SELECT COUNT(*) FROM initiative_effects").fetchone()[0] == 3
    result = layer.revoke_basis(7)
    assert result == {"state": "redacted", "redacted": True, "rollback_available": True}
    assert runtime.cards.get(cid)["bundle"] is None
    assert asyncio.run(delivery.rollback(base, 2)) == "restoring"
    select_source(runtime.root, cfg, 3)
    delivery.ready(3)
    assert runtime.cards.get(cid)["state"] == "rolled_back"
    assert runtime.db.execute("SELECT result FROM jobs WHERE rid='after'").fetchone()[0] == "new data"
    assert asyncio.run(delivery.rollback(target, 3)) == "blocked"


@pytest.mark.parametrize("drift", ["dirty", "head", "branch", "stop", "stop_resume"])
def test_stable_launch_blocks_drift_after_commit(stand, drift):
    runtime, layer, cid, cfg = reviewed(stand)
    assert decide(layer, runtime.cards.get(cid)) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    if drift == "dirty":
        (runtime.repo / "owned.py").write_text("owner edit")
    elif drift == "head":
        git(runtime.repo, "commit", "--allow-empty", "-m", "Unapproved HEAD")
    elif drift == "branch":
        git(runtime.repo, "switch", "-c", "different")
    else:
        Authority(runtime.root).stop()
        if drift == "stop_resume":
            Authority(runtime.root).resume()
    before = git(runtime.repo, "rev-parse", "HEAD")
    with pytest.raises(PermissionError):
        select_source(runtime.root, cfg, 2)
    assert git(runtime.repo, "rev-parse", "HEAD") == before
    if drift == "dirty":
        assert (runtime.repo / "owned.py").read_text() == "owner edit"


def test_unsampled_stop_revokes_vote_during_drain_and_allows_manual_reload(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    card = runtime.cards.get(cid)
    activity = runtime.delivery.activity
    token = activity.enter("chat")
    assert decide(layer, card) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "draining"
    Authority(runtime.root).stop()
    Authority(runtime.root).resume()
    activity.leave(token)

    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "blocked"
    assert decide(layer, card) == "stale"
    assert not runtime.cards.get(cid)["approved"]
    assert not activity.draining
    assert runtime.delivery.reload_source(1) == "restoring"
    select_source(runtime.root, cfg, 2)
    runtime.delivery.ready(2)
    assert runtime.journal.current()["bundle"] == card["base"]


def test_stop_after_checkout_prevents_controller_ready(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    card = runtime.cards.get(cid)
    (runtime.root / "install.json").write_text(json.dumps(dict(cfg, format=1)), encoding="utf-8")
    assert decide(layer, card) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    select_source(runtime.root, cfg, 2)
    reopened = Runtime(runtime.root, 2)
    try:
        Authority(runtime.root).stop()
        Authority(runtime.root).resume()
        with pytest.raises(PermissionError, match="Independent Stop revoked initiative startup"):
            reopened.ready()
        assert reopened.journal.current()["phase"] == "restoring"
        assert reopened.cards.get(cid)["applications"] == 0
    finally:
        reopened.db.close()
    assert restore(runtime.root)
    select_source(runtime.root, cfg, 3)
    assert git(runtime.repo, "rev-parse", "HEAD") == card["base"]


def test_legacy_forward_marker_keeps_running_version_but_cannot_resume_activation(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    assert decide(layer, runtime.cards.get(cid)) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    select_source(runtime.root, cfg, 2)
    runtime.delivery.ready(2)
    with runtime.db:
        runtime.db.execute("UPDATE initiative_launch SET body=json_remove(body, '$.authority_revision') "
                           "WHERE generation=2")
    assert select_source(runtime.root, cfg, 2) == str(runtime.repo)
    with runtime.db:
        runtime.db.execute("UPDATE active SET phase='restoring' WHERE generation=2")
    with pytest.raises(PermissionError, match="Independent Stop revoked initiative startup"):
        select_source(runtime.root, cfg, 2)


def test_boot_failure_restores_once(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    card = runtime.cards.get(cid)
    assert decide(layer, card) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    select_source(runtime.root, cfg, 2)
    assert restore(runtime.root)
    select_source(runtime.root, cfg, 3)
    runtime.delivery.ready(3)
    assert git(runtime.repo, "rev-parse", "HEAD") == card["base"]
    assert runtime.cards.get(cid)["blockers"] == ["startup_failed"]
    assert not restore(runtime.root)


def test_marker_free_start_checks_the_actual_head(stand):
    runtime, _, cid, cfg = reviewed(stand)
    target = runtime.cards.get(cid)["bundle"]["commit"]
    assert select_source(runtime.root, cfg, 1) == str(runtime.repo)
    git(runtime.repo, "switch", "--detach", target)
    assert selected(runtime.root, cfg)[1] == 1
    with pytest.raises(PermissionError, match="committed selection"):
        select_source(runtime.root, cfg, 1)
    with runtime.db:
        runtime.db.execute("DELETE FROM active")
    with pytest.raises(PermissionError, match="committed selection"):
        select_source(runtime.root, cfg, 1)


def test_child_checks_head_again_before_import(stand, monkeypatch):
    runtime, _, cid, cfg = reviewed(stand)
    (runtime.root / "install.json").write_text(json.dumps({**cfg, "format": 1}), encoding="utf-8")
    assert select_source(runtime.root, cfg, 1) == str(runtime.repo)
    git(runtime.repo, "switch", "-c", "ordinary-looking-name", runtime.cards.get(cid)["bundle"]["commit"])
    monkeypatch.setattr(runpy, "run_module", lambda *a, **k: pytest.fail("Imported unselected HEAD"))
    with pytest.raises(PermissionError, match="committed selection"):
        run_source(runtime.root, str(runtime.repo), 1)


def test_marker_free_owner_checkout_and_reload_remain_available(stand):
    runtime, _, _, cfg = reviewed(stand)
    (runtime.repo / "emrg/config.py").write_text("fixture = True\n", encoding="utf-8")
    git(runtime.repo, "add", "--", "emrg/config.py")
    git(runtime.repo, "commit", "-m", "Unregistered owner revision")
    (runtime.repo / "owned.py").write_text("owner work", encoding="utf-8")
    assert select_source(runtime.root, cfg, 1, checkout=False) == str(runtime.repo)
    assert runtime.delivery.reload_source(1) == "restoring"
    assert select_source(runtime.root, cfg, 2) == str(runtime.repo)
    assert (runtime.repo / "owned.py").read_text(encoding="utf-8") == "owner work"


@pytest.mark.parametrize("path", ["bootstrap/launch.py", "emrg/gui/preload.js", "new.py", "new.toml",
                                  "emrg/config.py", "emrg/gui/renderer/src/components/ApprovalDialog.tsx",
                                  "emrg/fork/persona_context.py", "emrg/fork/feature_log.py",
                                  "emrg/server/llm.py", "emrg/server/prompts/system.j2",
                                  "emrg/protocol.py"])
def test_protection_update_blocks_owner_and_generic_transition(stand, path):
    changes = [{"path": path, "old": "", "new": "# changed", "operation": "create"}]
    runtime, layer, cid, cfg = reviewed(stand, changes=changes)
    card = runtime.cards.get(cid)
    assert card["blockers"] == ["initiative_protection"]
    assert decide(layer, card) == "blocked"
    # Removing the marker from the generic bundle still cannot reopen the reviewed commit.
    bundle = prepare_bundle(Path(card["bundle"]["root"]), {}, {"base": card["base"], "checks": []})
    fake = runtime.cards.create("local", card["base"], "generic bypass", bundle=bundle)
    runtime.cards.review(fake, 1, checks={"ok": True})
    assert runtime.cards.decide(fake, 1, 2, "accept", "generic") == "accepted"
    assert asyncio.run(runtime.delivery.transition(fake, 1)) == "blocked"
    assert runtime.journal.current()["bundle"] == cfg["initial"]


def test_source_selection_loads_stable_sibling_under_isolated_python(stand):
    runtime, layer, cid, cfg = reviewed(stand)
    bootstrap = Path(__file__).resolve().parents[1] / "bootstrap"
    names = ("launch.py", "authority.py")
    for name in names:
        shutil.copyfile(bootstrap / name, runtime.root / name)
    before = [(runtime.root / name).read_bytes() for name in names]
    python = (
        "import json,runpy,sys; from pathlib import Path;"
        "dll = runpy.run_path(sys.argv[1]);"
        "root = Path(sys.argv[1]).parent;"
        "cfg = json.loads(sys.argv[2]);"
        "dll['verify_installation'](root, cfg);"
        "dll['select_source'](root, cfg, int(sys.argv[3]))"
    )

    def select(generation):
        subprocess.run([sys.executable, "-I", "-B", "-c", python, str(runtime.root / "launch.py"),
                        json.dumps(cfg), str(generation)], cwd=runtime.root, check=True, timeout=30)

    select(1)
    assert decide(layer, runtime.cards.get(cid)) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    select(2)
    assert git(runtime.repo, "rev-parse", "HEAD") == runtime.cards.get(cid)["bundle"]["commit"]
    runtime.delivery.ready(2)
    assert asyncio.run(runtime.delivery.rollback(cfg["initial"], 2)) == "restoring"
    select(3)
    assert git(runtime.repo, "rev-parse", "HEAD") == cfg["initial"]
    assert [(runtime.root / name).read_bytes() for name in names] == before


def test_checked_notes_candidate_is_ordinary_source_update(stand):
    runtime, layer = stand
    job = job_for(runtime, ["missing:7"])
    revision = "checked-notes"
    notes = "emrg/fork/notes.py"
    old = _git(runtime.repo, "show", "HEAD:" + notes).decode()
    new = old.replace('resolved = "open"', 'resolved = "missing"', 1)
    change = {"path": notes, "old": old, "new": new, "operation": "replace"}
    unchecked = proposal_for(runtime, job, changes=[change], name="automatic-only")
    assert layer.stage(job, {"proposal": unchecked}) is None

    async def review(route, role, payload):
        assert role == "challenge" and payload["revision"] == revision
        return {"assessment": "Verified synthetic receipt state", "status": "pass", "objections": []}

    selected_routes = [Route("synthetic", model, "https://example.invalid", "", 8192, False)
                       for model in ("reviewer-one", "reviewer-two")]
    proof = asyncio.run(challenge({
        "id": job["id"], "revision": revision, "ask": review,
        "goal": {"kind": "defect", "effect": "Preserve missing receipt state", "affects": ["experience"]},
        "changes": [change],
        "automatic": {"revision": revision, "independent": True, "status": "pass",
                      "checks": [{"id": "receipt-state", "status": "pass"}]},
    }, selected_routes))
    assert proof["ready"] and len(proof["reviews"]) == 2
    proposal = proposal_for(runtime, job, changes=[change], name=revision, proof=proof)
    cid = layer.stage(job, {"proposal": proposal})
    card = runtime.cards.get(cid)
    assert not card["blockers"]
    assert decide(layer, card) == "accepted"
    assert asyncio.run(runtime.delivery.transition(cid, 1)) == "restoring"
    cfg = dict(source=True, repo=str(runtime.repo), initial=card["base"])
    select_source(runtime.root, cfg, 2)
    runtime.delivery.ready(2)
    Authority(runtime.root).stop()
    assert asyncio.run(runtime.delivery.rollback(card["base"], 2)) == "restoring"
    select_source(runtime.root, cfg, 3)
    runtime.delivery.ready(3)
    assert runtime.cards.get(cid)["state"] == "rolled_back"


@pytest.mark.parametrize("extra", ["another-file", "outside-method", "new-call"])
def test_notes_exception_is_limited_to_the_reviewed_receipt_method(stand, extra):
    runtime, _ = stand
    base = runtime.journal.current()["bundle"]
    notes = runtime.repo / "emrg/fork/notes.py"
    candidate = notes.read_bytes().replace(b'resolved = "open"', b'resolved = "missing"', 1)
    if extra == "another-file":
        (runtime.repo / "extra.md").write_text("Other change", encoding="utf-8")
        git(runtime.repo, "add", "--", "extra.md")
    elif extra == "outside-method":
        candidate += b"\nfixture = True\n"
    else:
        candidate = candidate.replace(b'resolved = "missing"', b'resolved = len(state)', 1)
    notes.write_bytes(candidate)
    git(runtime.repo, "commit", "-am", "Synthetic notes scope control")
    target = git(runtime.repo, "rev-parse", "HEAD")
    assert protected_transition(runtime.repo, base, target, initiative=True)
