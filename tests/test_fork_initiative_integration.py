import asyncio
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

import pytest

from bootstrap.launch import restore, select_source
from emrg.fork import initiative_cycle, initiative_research, initiative_runtime, observations
from emrg.fork.bundles import verify_bundle
from emrg.fork.initiative_cases import NOTES
from emrg.fork.instance import Runtime
from emrg.fork.investigate import Trial
from emrg.fork.native import ProjectTool, _ReadEpisode, _read_episode, _workspace
from emrg.fork.owner import Chat, turn
from emrg.fork.routes import Route
from emrg.fork.trees import git
from emrg.tools.read_tool import ReadTool


SOURCE = Path(__file__).resolve().parents[1]
MODELS = ("author", "reviewer-a", "reviewer-b")
FAULT = '            resolved = "open"'
REPAIR = '            resolved = "missing"'
RECEIPT_PROBE = """
from contextlib import closing
import json, sqlite3, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from emrg.fork.notes import Notes

notes = Notes(Path(sys.argv[2]), 'probe')
if sys.argv[3] == 'seed':
    lost = notes.put('fixture', 'lost', 'owner', 'Fixture lost work order')
    cancelled = notes.put('fixture', 'cancelled', 'owner', 'Fixture cancelled work order')
    assert notes.act('fixture', dict(action='cancel', id=cancelled, version=1, rid='stop'))['status'] == 'ok'
    with closing(sqlite3.connect(notes.queue_path)) as db, db:
        db.execute('DELETE FROM notes WHERE id = ?', (lost,))
print(json.dumps(Notes(Path(sys.argv[2]), 'probe').recover()))
"""


@pytest.fixture
def stand(tmp_path):
    repo = tmp_path / "source"
    git(tmp_path, "clone", "--no-hardlinks", "--no-tags", "--single-branch", "--config",
        "core.autocrlf=false", "--", str(SOURCE), str(repo))
    notes = repo / NOTES
    original = notes.read_text(encoding="utf-8")
    assert original.count(REPAIR) == 1
    notes.write_text(original.replace(REPAIR, FAULT), encoding="utf-8")
    git(repo, "add", "--", NOTES)
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c",
        "commit.gpgsign=false", "commit", "-m", "Inject work-order recovery fault")
    root = tmp_path / "installation"
    root.mkdir()
    cfg = dict(format=1, repo=str(repo), initial=git(repo, "rev-parse", "HEAD"), source=True)
    (root / "install.json").write_text(json.dumps(cfg), encoding="utf-8")
    runtime = Runtime(root, 1)
    runtime.profiles.save(dict(id="fixture", url="https://models.invalid/v1", models=list(MODELS),
                               context_window=32768), None)
    runtime.profiles.select("background", "fixture", "author")
    runtime.profiles.select("default", "fixture", "author")
    try:
        yield runtime, cfg
    finally:
        runtime.db.close()


def decide(runtime, card, action, rid, **fields):
    return runtime.handle(dict(op="decide", action=action, rid=rid, id=card["id"],
                               rev=card["rev"], version=card["version"], desktop=True,
                               window_generation=runtime.generation, **fields))["status"]


async def tick_and_join(runtime):
    await runtime.tick()
    if runtime.running:
        await asyncio.wait_for(asyncio.gather(*runtime.running), timeout=120)


def probe_receipt(runtime, action):
    process = subprocess.run([sys.executable, "-I", "-B", "-c", RECEIPT_PROBE, str(runtime.repo),
                              str(runtime.root / "receipt-probe"), action],
                             cwd=runtime.root, capture_output=True, check=True, timeout=30)
    return json.loads(process.stdout)


@pytest.mark.parametrize("outcome", ["start", "recover", "branch_drift", "bundle_drift", "observed", "late_stop"])
def test_real_initiative_from_work_order_to_switch(stand, monkeypatch, outcome):
    runtime, cfg = stand
    if outcome == "start":
        assert probe_receipt(runtime, "seed") == {"1": "open", "2": "cancelled"}
    now = initiative_runtime.clock()
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    calls = []
    real_investigate = initiative_cycle.investigate
    original_lab = Trial.lab
    stopped = False

    async def stop_after_answer(trial, action, *args, **kwargs):
        nonlocal stopped
        if not stopped and calls == [("author", "solve")] and args == ({"op": "changes"},):
            stopped = True
            assert runtime.handle(dict(op="initiative", action="stop"))["status"] == "ok"
        return await original_lab(trial, action, *args, **kwargs)

    if outcome == "late_stop":
        monkeypatch.setattr(Trial, "lab", stop_after_answer)

    async def ask(route, role, payload, *, max_output_tokens):
        assert max_output_tokens > 0
        assert "SYNTHETIC_PRIVATE" not in repr(payload)
        calls.append((route.model, role))
        if role == "solve":
            assert FAULT in payload["source"]
            return json.dumps({"edits": [{"path": NOTES, "old": FAULT, "new": REPAIR}]})
        assert role == "challenge"
        return json.dumps({"status": "pass", "assessment": "Checked receipt recovery", "objections": []})

    async def scripted_transport(controller, job):
        return await real_investigate(controller, job, ask=ask)

    monkeypatch.setattr(initiative_cycle, "investigate", scripted_transport)

    async def verify():
        nonlocal now
        desktop = dict(desktop=True, window_generation=1)
        route_snapshot = runtime.handle(dict(op="initiative", action="status", **desktop))["initiative"]["route_snapshot"]
        allowed_models = MODELS[:2] if outcome == "observed" else MODELS
        configured = runtime.handle(dict(op="initiative", action="configure", mode="auto", directions=["defect"],
                                         routes=[f"fixture / {model}" for model in allowed_models],
                                         route_snapshot=route_snapshot,
                                         limits={"interval_seconds": 1}, **desktop))
        assert configured["status"] == "ok"
        if outcome == "observed":
            from emrg.fork.notes import Notes

            lost = runtime.notes.put("fixture", "lost", "owner", "SYNTHETIC_PRIVATE")
            cancelled = runtime.notes.put("fixture", "cancelled", "owner", "SYNTHETIC_PRIVATE")
            assert runtime.notes.act("fixture", dict(action="cancel", id=cancelled, version=1, rid="stop"))["status"] == "ok"
            original = Notes._reconcile
            monkeypatch.setattr(Notes, "_reconcile", lambda self, db, receipt:
                                "open" if receipt["note_id"] == lost else original(self, db, receipt))
            with sqlite3.connect(runtime.notes.queue_path) as db:
                db.execute("DELETE FROM notes WHERE id=?", (lost,))
            await tick_and_join(runtime)
            with sqlite3.connect(runtime.initiatives.path) as db:
                basis, owner, state = db.execute("SELECT sources,owner,state FROM jobs WHERE topic='restore'").fetchone()
            assert (json.loads(basis), owner, state) == ([f"missing:{lost}"], 0, "queued")
            assert runtime.note_states[cancelled] == "cancelled"
            assert runtime.cards.all() == []
        else:
            order = runtime.handle(dict(op="notes", action="add", rid="add",
                                        text="Investigate a lost work order (SYNTHETIC_PRIVATE)", **desktop))["note"]
            assert runtime.initiatives.status()["jobs"]["queued"] == 0
            assert runtime.handle(dict(op="notes", action="now", rid="now", id=order["id"],
                                       version=order["version"], **desktop))["status"] == "ok"
        now += 301
        if outcome == "late_stop":
            await runtime.tick()
            tasks = tuple(runtime.running)
            results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=120)
            assert runtime.initiative_runtime.task.cancelled()
            assert sum(isinstance(value, asyncio.CancelledError) for value in results) == 1
            assert all(value is None or isinstance(value, asyncio.CancelledError) for value in results)
            status = runtime.snapshot()["initiative"]
            assert stopped and status["reason"] == "stopped" and status["calls"] == 1
            assert runtime.cards.all() == []
            with sqlite3.connect(runtime.initiatives.path) as db:
                discarded = json.loads(db.execute("SELECT progress FROM jobs WHERE topic='restore'").fetchone()[0])
            assert not discarded.get("model_intent") and "repair_edits" not in discarded
            reopened = Runtime(runtime.root, 1)
            try:
                assert reopened.handle(dict(op="initiative", action="resume"))["status"] == "ok"
                await tick_and_join(reopened)
                assert not reopened.errors, reopened.errors
                assert calls[:2] == [("author", "solve")] * 2
                assert set(calls[2:]) == {("reviewer-a", "challenge"), ("reviewer-b", "challenge")}
                assert len(calls) == 4
                resumed = reopened.snapshot()["initiative"]
                assert resumed["calls"] == 4 and resumed["tokens"] > status["tokens"]
                card, = reopened.cards.all()
                assert card["state"] == "review" and not card["approved"]
            finally:
                reopened.db.close()
            return
        await tick_and_join(runtime)
        assert not runtime.errors, runtime.errors
        assert calls[0] == ("author", "solve")
        expected_reviewers = ("author", "reviewer-a") if outcome == "observed" else ("reviewer-a", "reviewer-b")
        assert set(calls[1:]) == {(reviewer, "challenge") for reviewer in expected_reviewers}
        shown, = runtime.handle(dict(op="snapshot", **desktop))["cards"]
        assert shown["state"] == "review" and not shown["approved"] and not shown["blockers"]
        assert shown["evidence"]["choice"] == "simple"
        assert shown["proof"]["ready"] and "bundle" not in shown
        assert shown["proof"]["author_overlap"] is (outcome == "observed")
        assert shown["proof"]["identity_source"] == "stand_transport"
        card = runtime.cards.get(shown["id"])
        bundle = card["bundle"]
        assert verify_bundle(bundle)
        assert shown["proof"]["revision"] == bundle["policy"]["initiative"]
        assert shown["evidence"]["archive_candidate"]["id"] == bundle["commit"]
        assert shown["evidence"]["cost"]["calls"] == 3
        assert git(runtime.repo, "diff", "--name-only", cfg["initial"], bundle["commit"]) == NOTES
        assert (Path(bundle["root"]) / NOTES).read_text(encoding="utf-8").count(REPAIR) == 1
        assert git(runtime.repo, "rev-parse", "HEAD") == cfg["initial"]
        if outcome == "observed":
            assert decide(runtime, {**card, "version": card["version"] + 1}, "accept", "observed-stale") == "stale"
            assert not runtime.cards.get(card["id"])["approved"]
            assert decide(runtime, card, "accept", "observed-approval") == "accepted"
            assert runtime.cards.get(card["id"])["approved"]
            assert git(runtime.repo, "rev-parse", "HEAD") == cfg["initial"]
            return

        streaming = asyncio.Event()
        release = asyncio.Event()

        class Client:
            async def chat_stream(self, messages):
                assert messages[-1]["content"] == "synthetic chat"
                yield {"content": "stream "}
                streaming.set()
                await release.wait()
                yield {"content": "complete"}

            async def close(self):
                pass

        monkeypatch.setattr(Route, "client", lambda *_: Client())
        # A local cold-start client enters the same controller activity/drain path.
        runtime.handle(dict(op="send", sid="main", rid="chat", body="synthetic chat"))
        await runtime.tick()
        await asyncio.wait_for(streaming.wait(), timeout=5)
        try:
            assert decide(runtime, card, "accept", "accept") == "accepted"
            assert await runtime.tick() == "draining"
            assert runtime.partial["chat"] == "stream "
            assert git(runtime.repo, "rev-parse", "HEAD") == cfg["initial"]
            if outcome == "branch_drift":
                git(runtime.repo, "switch", "-c", "fixture-owner-branch")
            elif outcome == "bundle_drift":
                changed = Path(bundle["root"]) / NOTES
                changed.write_bytes(changed.read_bytes() + b"\n# fixture drift\n")
        finally:
            release.set()
            await asyncio.wait_for(asyncio.gather(*runtime.running), timeout=15)
        assert runtime.history()[0]["result"] == "stream complete"
        if outcome.endswith("_drift"):
            assert await runtime.tick() == "blocked"
            assert not runtime.cards.get(card["id"])["approved"]
            assert decide(runtime, card, "accept", "accept") == "stale"
            assert runtime.journal.current()["generation"] == 1
            assert git(runtime.repo, "rev-parse", "HEAD") == cfg["initial"]
            if outcome == "branch_drift":
                stale = runtime.cards.get(card["id"])
                assert decide(runtime, stale, "recheck", "explicit-recheck") == "rechecking"
                reopened = Runtime(runtime.root, 1)
                try:
                    assert reopened.cards.get(card["id"])["state"] == "rechecking"
                    now += 86_400  # A further checked candidate requires a new daily slot.
                    await tick_and_join(reopened)
                    current = reopened.cards.get(card["id"])
                    assert (current["rev"], current["state"], current["approved"]) == (card["rev"] + 1, "review", False)
                    assert decide(reopened, card, "accept", "accept") == "stale"
                finally:
                    reopened.db.close()
            return
        assert await runtime.tick() == "restoring"
        base, target = cfg["initial"], bundle["commit"]
        select_source(runtime.root, cfg, 2)
        assert git(runtime.repo, "rev-parse", "HEAD") == target
        if outcome == "recover":
            assert restore(runtime.root)
            select_source(runtime.root, cfg, 3)
            active = Runtime(runtime.root, 3)
        else:
            assert probe_receipt(runtime, "reopen") == {"1": "missing", "2": "cancelled"}
            active = Runtime(runtime.root, 2)
        try:
            active.delivery.ready(active.generation)
            new_card = active.cards.get(card["id"])
            assert new_card["effects"]["startup"] == {"ok": outcome == "start"}
            assert active.history()[0]["result"] == "stream complete"
            if outcome == "recover":
                assert new_card["blockers"] == ["startup_failed"]
                assert not restore(runtime.root)
            else:
                assert new_card["state"] == "applied"
                assert decide(active, new_card, "effect", "worsened", scope={"verdict": "worse"}) == "recorded"
                assert decide(active, new_card, "effect", "worsened", scope={"verdict": "worse"}) == "recorded"
                worsened = active.cards.get(card["id"])
                assert worsened["effects"]["owner"] == {"verdict": "worse"}
                assert worsened["followup"]["rollback_available"]
                assert active.handle(dict(op="notes", action="add", rid="after-start", text="A new work order"))["status"] == "ok"
                assert await active.delivery.rollback(base, 2) == "restoring"
                select_source(runtime.root, cfg, 3)
                rolled_back = Runtime(runtime.root, 3)
                try:
                    rolled_back.delivery.ready(3)
                    assert rolled_back.cards.get(card["id"])["state"] == "rolled_back"
                    assert len(rolled_back.handle(dict(op="notes", action="list"))["notes"]) == 2
                finally:
                    rolled_back.db.close()
            assert git(runtime.repo, "rev-parse", "HEAD") == base
        finally:
            active.db.close()

    asyncio.run(verify())


@pytest.mark.parametrize("verified_primary", [True, False])
def test_native_successful_episodes_start_dependency_research(stand, monkeypatch, verified_primary):
    runtime, _ = stand
    now = initiative_runtime.clock()
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    workspace = runtime.root / "work"
    workspace.mkdir()
    names = ("alpha.json", "beta.json")
    for name in names:
        (workspace / name).write_text('{"fixture": true}', encoding="utf-8")
    tool = ProjectTool(ReadTool(), runtime)
    real_investigate = initiative_cycle.investigate
    calls = []
    leases = []
    if not verified_primary:
        monkeypatch.setattr(initiative_research, "_PRECEDENTS", {})

    async def answer(route, role, payload, *, max_output_tokens):
        assert verified_primary and len(leases) == 2, "Research bypassed the source or route gate"
        assert max_output_tokens > 0 and not any(name in repr(payload) for name in names)
        calls.append((route.model, role, payload.get("target")))
        if role == "research":
            mechanism, boundary = payload["packet"]["evidence_pairs"][0]
            return json.dumps(dict(mechanism_source=mechanism, corroborating_source=boundary,
                                   alternative="Use the direct local method", transfer="Trial only",
                                   falsifier="Equivalent behavior without a source change", objections=[]))
        assert role == "cross_review"
        return '{"assessment":"The public evidence supports the bounded trial", "objections":[]}'

    async def scripted_transport(controller, job):
        assert (job["kind"], job["topic"]) == ("capability", "dependency")
        leases.append((job["id"], job["lease"], job["sources"], job["progress"]))
        assert len(job["sources"]) == len(leases) and all(s.startswith("observation:") for s in job["sources"])
        return await real_investigate(controller, job, ask=answer)

    monkeypatch.setattr(initiative_cycle, "investigate", scripted_transport)

    async def read_episode(paths):
        owner = turn.set(Chat("fixture", workspace, "synthetic", {}, request_id=uuid4().hex))
        episode = _read_episode.set(_ReadEpisode(uuid4().hex, runtime.initiative_runtime.observation_epoch))
        selected = _workspace.set((workspace, workspace / "profile", workspace))
        try:
            for name in paths:
                result = await tool.execute({"file_path": name, "intent": "Inspect a synthetic manifest"})
                assert not result.error
        finally:
            _workspace.reset(selected)
            _read_episode.reset(episode)
            turn.reset(owner)

    async def verify():
        nonlocal now
        routes = [f"fixture / {model}" for model in MODELS]

        def configure(selected):
            route_snapshot = runtime.snapshot()["initiative"]["route_snapshot"]
            assert runtime.handle(dict(op="initiative", action="configure", mode="auto", directions=["capability"],
                                       routes=selected, route_snapshot=route_snapshot,
                                       limits={"interval_seconds": 600}))["status"] == "ok"

        def checkpoint():
            with sqlite3.connect(runtime.initiatives.path) as db:
                owner, raw_sources, progress, state, reason = db.execute(
                    "SELECT owner,sources,progress,state,reason FROM jobs WHERE topic='dependency'"
                ).fetchone()
            assert owner == 0
            return json.loads(raw_sources), json.loads(progress), state, reason

        configure(routes[:1] if verified_primary else routes)
        await read_episode(names * 5)
        await tick_and_join(runtime)
        with sqlite3.connect(runtime.initiatives.path) as db:
            assert db.execute("SELECT 1 FROM jobs WHERE topic='dependency'").fetchone() is None
        await read_episode(names)
        await read_episode(names)
        runtime.initiative_runtime.collect_after = 0
        await tick_and_join(runtime)
        now += 301
        await tick_and_join(runtime)
        status = runtime.snapshot()["initiative"]
        assert status["reason"] == "review" and status["calls"] == 0
        expected = "distinct_research_models_required" if verified_primary else "verified_source_basis_missing"
        assert runtime.errors[-1] == "initiative / " + expected
        assert runtime.cards.all() == [] and runtime.note_states == {}
        old_sources, first, state, reason = checkpoint()
        assert (state, reason) == ("waiting", "review")
        assert old_sources == leases[0][2]
        baseline = first["baseline"]
        expected_cases = {"renamed_product", "same_label_different_product", "matching_id_different_namespace"}
        assert len(baseline) == 6
        assert all({row["case"] for row in baseline if row["repeat"] == repeat} == expected_cases for repeat in range(2))
        assert all(row["actual"] == {"manifests_read": 2, "edges": []} for row in baseline)
        packet = first["research_packet"]
        if not verified_primary:
            assert not packet["sufficient"] and packet["records"] == [] and calls == []
            return
        assert packet["sufficient"]
        assert {row["id"] for row in packet["records"]} == {"cargo-metadata", "cyclonedx-1.6", "spdx-2.3"}

        group_id = int(old_sources[0].split(":", 1)[1])
        assert observations.split(runtime.root, group_id, now)
        for _ in range(3):
            await read_episode(names)
        runtime.initiative_runtime.collect_after = 0
        await tick_and_join(runtime)
        new_sources, reset, state, _ = checkpoint()
        assert state == "waiting" and reset == {}
        assert new_sources[0] == old_sources[0] and len(new_sources) == 2
        configure(routes)
        now += 601
        await tick_and_join(runtime)
        assert len(leases) == 2
        assert leases[1][0] == leases[0][0] and leases[1][1] != leases[0][1] and leases[1][3] == {}
        assert [role for _, role, _ in calls] == ["research"] * 3 + ["cross_review"] * 6
        assert len({model for model, _, _ in calls}) == 3 and len(set(calls[3:])) == 6
        sources, checked, state, reason = checkpoint()
        assert sources == new_sources == leases[1][2]
        assert (state, reason) == ("finished", "equivalent_direct_method")
        assert checked["research_packet"] == packet and checked["trial_binding"] != first["trial_binding"]
        assert checked["baseline"] != [] and len(checked["council_outcome"]["reviews"]) == 6
        variants = checked["comparison"]["variants"]
        assert variants["simple"]["gains"] == variants["deep"]["gains"] == [1, 1]
        assert not variants["simple"]["source_changed"] and variants["deep"]["source_changed"]
        assert runtime.snapshot()["initiative"]["calls"] == 9 and runtime.cards.all() == []

    asyncio.run(verify())
