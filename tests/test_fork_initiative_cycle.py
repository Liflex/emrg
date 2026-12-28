import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from emrg.fork import initiative_cycle as cycle
from emrg.fork.bundles import fingerprint, verify_bundle
from emrg.fork.cards import Cards
from emrg.fork.initiative import Queue
from emrg.fork.initiative_cases import NOTES, RESTORE_SOURCES, _offsets, observe_restore, restore_harness
from emrg.fork.initiative_cycle import investigate
from emrg.fork.council import _BLOCKING, _FACT_FIELDS, deliberate, permits
from emrg.fork.initiative_models import Hold, Models, request_messages, strict_object
from emrg.fork.initiative_runtime import profile_revision
from emrg.fork.investigate import Trial, restore_edits
from emrg.fork.journal import Journal
from emrg.fork.laboratory import Lab
from emrg.fork.modules import Modules
from emrg.fork.profiles import Profiles
from emrg.fork.routes import Route
from emrg.fork.state import open_state
from emrg.fork.trees import git
from emrg.fork.trials import compare
from tests.test_fork_laboratory import repository
from tests.test_fork_council import packet, report


_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def stand(tmp_path):
    db = open_state(tmp_path, "local")
    try:
        profiles = Profiles(db, None)
        profiles.save(dict(id="synthetic", url="https://models.invalid/v1",
                           models=["author", "reviewer-a", "reviewer-b"], context_window=32768), None)
        profiles.select("background", "synthetic", "author")
        journal = Journal(db)
        base = git(_REPO, "rev-parse", "HEAD")
        with db:
            db.execute("UPDATE active SET bundle = ?", (base,))
        queue = Queue(tmp_path, "local")
        runtime = SimpleNamespace(initiatives=queue, root=tmp_path, generation=1, profiles=profiles,
                                  journal=journal, cards=Cards(db), repo=_REPO,
                                  modules=Modules(db, tmp_path / "absent-modules", source=False))
        revision = profile_revision(runtime)
        runtime.initiative_current = lambda job, route=None: (
            queue.sync(301, 1, profile_revision(runtime), busy=False) and queue.valid(job, route=route)
        )
        queue.configure("auto", ["defect", "improvement", "capability"],
                        [f"synthetic / {name}" for name in ("author", "reviewer-a", "reviewer-b")], revision, 0)
        yield runtime
    finally:
        db.close()


def claim(runtime, kind="defect", topic="restore"):
    queue = runtime.initiatives
    queue.submit(kind, topic, ["note:901:1"], owner=True)
    job = queue.claim(300, runtime.generation)
    assert job is not None
    return job


def test_model_response_must_be_one_unambiguous_json_object():
    assert strict_object(json.dumps({"edits": []})) == {"edits": []}
    for data in ('{"edits":[],"edits":[]}', '[{"edits":[]}]',
                 '```json\n{}\n```', '{"number": NaN}', '{} {}'):
        with pytest.raises(ValueError):
            strict_object(data)


def http_fixture(monkeypatch, respond):
    class Client:
        async def _get_client(self):
            return httpx.AsyncClient(transport=httpx.MockTransport(respond))

        def _headers(self):
            return {}

    monkeypatch.setattr(Route, "client", lambda *_args: Client())


def http_answer(model, answer):
    response = dict(usage=dict(prompt_tokens=1, completion_tokens=1),
                    choices=[dict(finish_reason="stop", message=dict(content=json.dumps(answer)))])
    if model is not None:
        response["model"] = model
    return httpx.Response(200, stream=httpx.ByteStream(json.dumps(response).encode("utf-8")))


@pytest.mark.parametrize("condition, expected", [
    ("distinct", "verified_protocol"),
    ("collision", "distinct_research_models_required"),
    ("missing", "model_identity_unverified"),
    ("echo", "model_identity_unverified"),
    ("placeholder", "model_identity_unverified"),
    ("drift", "model_identity_changed"),
    ("gateway_timeout", "model_delivery_unknown"),
])
def test_http_response_metadata_qualifies_research_independence(stand, monkeypatch, condition, expected):
    models_called = []
    identities = {"author": "vendor/engine-a", "reviewer-a": "vendor/engine-b",
                  "reviewer-b": "vendor/engine-c"}

    def respond(request):
        body = json.loads(request.content)
        name = body["model"]
        models_called.append(name)
        if condition == "gateway_timeout":
            return httpx.Response(504)
        identity = identities[name]
        if condition == "collision":
            identity = "another-prefix/engine-a-latest"
        elif condition == "missing":
            identity = None
        elif condition == "echo":
            identity = name
        elif condition == "placeholder":
            identity = "vendor/default"
        elif condition == "drift" and len(models_called) > 3:
            identity = "vendor/engine-d"
        answer = report(name) if len(models_called) <= 3 else {"assessment": "OK", "objections": []}
        return http_answer(identity, answer)

    http_fixture(monkeypatch, respond)
    job = claim(stand, "capability", "dependency")
    models = Models(stand, job, lambda: None, None)
    frozen = packet()
    result = asyncio.run(deliberate({"ask": models.ask, "verified_identity": lambda route: models.identity(route)},
                                    frozen, models.reviewers(3)))
    assert (models.hold.reason if models.hold else result["reason"]) == expected
    assert permits(result, frozen["goal"], frozen) is (condition == "distinct")
    if condition == "distinct":
        assert {row["identity"] for row in result["participants"].values()} == {"engine-a", "engine-b", "engine-c"}
    assert len(models_called) == {"distinct": 9, "collision": 2, "missing": 1, "echo": 1, "placeholder": 1,
                                  "drift": 4, "gateway_timeout": 1}[condition]
    assert bool(job["progress"].get("model_intent")) is (condition == "gateway_timeout")


@pytest.mark.parametrize("collision", [False, True])
def test_checked_review_compares_returned_identities_and_reports_overlap(stand, monkeypatch, collision):
    def respond(request):
        name = json.loads(request.content)["model"]
        if name == "author":
            return http_answer("vendor/engine-a", {"edits": []})
        identity = "vendor/engine-b" if name == "reviewer-b" and not collision else "vendor/engine-a"
        return http_answer(identity, {"status": "pass", "assessment": "Checked", "objections": []})

    http_fixture(monkeypatch, respond)
    job = claim(stand)
    trial = Trial(stand, job)
    models = Models(stand, job, trial.current, None)
    author = models.author_route()
    goal = dict(effect="Preserve recovery", affects=["experience"])
    checked = dict(revision="checked", changes=[dict(path=NOTES, old="before", new="after")])
    automatic = dict(revision="checked", status="pass", independent=True, checks=[dict(id="external", status="pass")])
    lab = SimpleNamespace(step=lambda _job, _request: {"status": "ok"})

    async def verify():
        await models.ask(author, "solve", {})
        return await cycle._independent_review(trial, models, lab, goal, checked, automatic,
                                               author, models.reviewers(2))

    if collision:
        with pytest.raises(Hold, match="distinct_bounded_reviewers_required"):
            asyncio.run(verify())
    else:
        outcome = asyncio.run(verify())
        assert outcome["ready"] and outcome["author_overlap"] and outcome["author_provider_overlap"]
        assert outcome["identity_source"] == "provider_response"
        assert {item["identity"] for item in outcome["participants"].values()} == {"engine-a", "engine-b"}


@pytest.mark.parametrize("repeat_patch", [False, True])
def test_second_restore_attempt_uses_measured_categories_and_clean_source(stand, repeat_patch):
    files = {path: git(_REPO, "show", "HEAD:" + path) + "\n" for path in RESTORE_SOURCES}
    method = files[NOTES]
    good = '            resolved = "missing"'
    broken = '            resolved = "open"'
    before = '        else:\n' + good
    faulty = '        else:\n' + broken
    files[NOTES] = method.replace(before, faulty, 1)
    assert files[NOTES] != method
    repo = stand.root / "synthetic-repo"
    base = repository(repo, files)
    stand.repo = repo
    stand.delivery = SimpleNamespace(modules=dict)
    with stand.journal.db:
        stand.journal.db.execute("UPDATE active SET bundle = ?", (base,))
    calls = []

    async def ask(route, role, payload, *, max_output_tokens):
        calls.append((role, payload))
        if role == "challenge":
            return json.dumps({"status": "pass", "assessment": "Checked", "objections": []})
        # Only missing queue rows are handled on the first attempt.
        partial = ('        elif row is None:\n' + good + '\n' + faulty)
        first = sum(role == "solve" for role, _ in calls) == 1
        return json.dumps({"edits": [{"path": NOTES, "old": faulty,
                                      "new": partial if first or repeat_patch else before}]})

    job = claim(stand)
    result = asyncio.run(investigate(stand, job, ask=ask))
    demands = [payload for role, payload in calls if role == "solve"]
    assert len(demands) == 2 and demands[0]["source"] == demands[1]["source"], result["reason"]
    assert demands[1]["observed_failures"] == ["record_integrity_mismatch"]
    assert not {"case", "expected", "actual", "comparison", "patch"} & demands[1].keys()
    if repeat_patch:
        assert result["reason"] == "repeated_failed_patch" and result["proposal"] is None
        assert [role for role, _ in calls] == ["solve", "solve"]
    else:
        assert result["reason"] == "repair_verified" and result["proposal"]["applied"] is False
        assert verify_bundle(result["proposal"]["bundle"])
        assert git(repo, "diff", "--name-only", base, result["proposal"]["commit"]) == NOTES
        assert [role for role, _ in calls] == ["solve", "solve", "challenge", "challenge"]
        assert result["comparison"]["counts"] == {"fixed": 4, "broken": 0, "still_ok": 3, "still_bad": 0}
        candidate, = result["archive"]
        assert candidate["copy_only"] and candidate["resilience"] == 1
        assert candidate["provenance"]["control_cases"] == 3
        assert candidate["provenance"]["comparison"] == fingerprint(result["comparison"])
    assert git(repo, "rev-parse", "HEAD") == base


def test_wire_instructions_state_the_validated_schema():
    challenge = request_messages("challenge", {})[0]["content"]
    assert all(f'"{kind}"' in challenge for kind in _BLOCKING | {"authority", "regression", "other"})
    for role in ("research", "cross_review"):
        instructions = request_messages(role, {})[0]["content"]
        assert all(f'"{field}"' in instructions for field in _FACT_FIELDS)
        assert all(f'"{kind}"' in instructions for kind in _BLOCKING | {"transfer", "direction"})
    solve = request_messages("solve", {})[0]["content"]
    assert '"prioritized"' in solve and '"deferred"' in solve and "_verified" in solve


def test_healthy_receipt_recovery_skips_all_model_calls(stand):
    async def forbidden(*args, **kwargs):
        pytest.fail("A healthy baseline spent a model call")

    job = claim(stand)
    result = asyncio.run(investigate(stand, job, ask=forbidden))
    assert (result["status"], result["reason"], result["proposal"]) == ("done", "baseline_healthy", None)
    assert len(result["observations"]) == 14
    assert stand.initiatives.status()["calls"] == 0


def test_external_sqlite_observer_detects_missing_receipt_and_tampering(stand):
    async def evaluate():
        job = claim(stand)
        trial = Trial(stand, job)
        models = Models(stand, job, trial.current, None)
        base = stand.journal.current()["bundle"]
        plan = cycle._plan(trial, models, base)
        lab = Lab(stand.repo, stand.root / "lab", stand.initiatives)
        assert await cycle._activate_lab(trial, lab, base, plan, cycle._RESTORE_GOAL, RESTORE_SOURCES, [NOTES]) is None
        baseline, blocked = await cycle._observe(trial, lab, plan, "baseline", base, restore_harness, observe_restore)
        assert blocked is None
        source = lab.step(job, {"op": "read", "path": NOTES})["text"]
        fault, _ = restore_edits({"edits": [{"path": NOTES, "old": 'resolved = "missing"',
                                           "new": 'resolved = "open"'}]}, source)
        changed = await trial.lab(lab.step, fault[0])
        assert changed["status"] == "ok"
        faulty, blocked = await cycle._observe(trial, lab, plan, "simple", changed["revision"],
                                               restore_harness, observe_restore)
        assert blocked is None
        verdict = compare(plan, [*baseline, *faulty])
        assert verdict["proposal"] is None and verdict["counts"]["broken"] == 4
        assert cycle._baseline_status(plan, faulty) == "reproduced"
        assert [row["actual"]["receipts"][2][1] for row in faulty if row["case"] == "vanished"] == ["open", "open"]
        assert [row["actual"]["receipts"][0][1] for row in faulty if row["case"] == "tampered"] == ["open", "open"]
        for case in ("priority_lost", "deferred_lost"):
            assert [row["actual"]["receipts"][0][1] for row in baseline if row["case"] == case] == ["missing"] * 2
        restored, _ = restore_edits({"edits": [{"path": NOTES, "old": '            resolved = "open"',
                                              "new": '            resolved = "missing"'}]},
                                    lab.step(job, {"op": "read", "path": NOTES})["text"])
        assert (await trial.lab(lab.step, restored[0]))["revision"] == base
        hidden, _ = restore_edits({"edits": [{"path": NOTES, "old": "return resolved",
                                            "new": 'return "missing"'}]}, source)
        altered = await trial.lab(lab.step, hidden[0])
        rows, blocked = await cycle._observe(trial, lab, plan, "simple", altered["revision"],
                                             restore_harness, observe_restore)
        assert blocked is None
        assert compare(plan, [*baseline, *rows])["proposal"] is None
        recover = next(row["actual"] for row in rows if row["case"] == "vanished")
        assert [1, "open", 1] in recover["receipts"]
        assert [2, "cancelled", 2] in recover["receipts"]
        assert recover["recovered"][:2] == [[1, "missing"], [2, "cancelled"]]
        good = next(row["actual"] for row in baseline if row["case"] == "vanished")
        assert good["recovered"][:2] == [[1, "open"], [2, "cancelled"]]
        assert good["visible"][0] == [[1, "open"], [2, "cancelled"]]
        control = next(row["actual"] for row in baseline if row["case"] == "completed")
        assert [[_offsets(0)["completed"] + number, state] for number, state in control["recovered"][:2]] == [
            [17, "open"], [18, "cancelled"],
        ]
        assert control["visible"][0][:2] == [[1, "open"], [2, "cancelled"]]
        assert _offsets(0, 1)["completed"] != _offsets(1)["completed"] != 16

        lab = Lab(stand.repo, stand.root / "counterfactual", stand.initiatives)
        assert await cycle._activate_lab(trial, lab, base, plan, cycle._RESTORE_GOAL, RESTORE_SOURCES, [NOTES]) is None
        scoped = "        elif self._verified(db, row)"
        partial = '        elif row is None and state in ("prioritized", "deferred"):\n            resolved = state\n'
        edits, _ = restore_edits({"edits": [{"path": NOTES, "old": scoped, "new": partial + scoped}]}, source)
        changed = await trial.lab(lab.step, edits[0])
        subset, blocked = await cycle._observe(trial, lab, plan, "simple", changed["revision"],
                                               restore_harness, observe_restore)
        assert blocked is None
        rejection = compare(plan, [*baseline, *subset])
        assert rejection["choice"] is None and rejection["counts"]["broken"] == 2
        for case in ("priority_lost", "deferred_lost"):
            assert rejection["variants"]["simple"]["outcomes"][case] == ["broken", "broken"]

    asyncio.run(evaluate())


def test_outside_scope_code_and_side_effect_edits_are_rejected():
    source = git(_REPO, "show", "HEAD:" + NOTES)
    cases = [
        ("tests/test_fork_initiative_cycle.py", "return resolved", "return state"),
        (NOTES, "def recover(", "def replaced("),
        (NOTES, "return resolved", 'return __import__("pathlib").Path("fixture/observer.json").unlink()'),
        (NOTES, "return resolved", "db.execute('DELETE FROM receipts')\n        return resolved"),
        (NOTES, "self._seal(db, row)", "pass"),
        (NOTES, "return resolved", "return resolved\n\n    injected = True"),
    ]
    for path, old, new in cases:
        with pytest.raises((ValueError, SyntaxError)):
            restore_edits({"edits": [{"path": path, "old": old, "new": new}]}, source)


@pytest.mark.parametrize("invalidate", ["stop", "route", "basis"])
def test_cancelled_answer_is_discarded_even_with_manual_adapter(stand, invalidate):
    queue = stand.initiatives
    original = queue.status()
    queue.submit("defect", "restore", ["note:902:1"])
    job = claim(stand)
    trial = Trial(stand, job)
    calls = []

    async def ask(route, role, payload, *, max_output_tokens):
        calls.append((route.model, role, max_output_tokens))
        if invalidate == "stop":
            queue.stop()
        elif invalidate == "route":
            queue.configure("auto", original["directions"], original["routes"][1:], profile_revision(stand), 301)
        else:
            queue.revoke("note:902:1")
        return '{"edits":[]}'

    models = Models(stand, job, trial.current, ask)
    with pytest.raises(Hold, match="stale_job"):
        asyncio.run(models.ask(models.author_route(), "solve", {"task": "synthetic"}))
    assert len(calls) == 1 and calls[0][2] > 0
    spent = queue.status()["tokens"]
    assert queue.status()["calls"] == 1 and spent > calls[0][2]
    assert not queue.valid(job)

    # Inspect a new lease from disk and check that Stop or route reconfiguration
    # cannot revive the rejected response or refund the original reservation.
    reopened = Queue(stand.root, "local")
    reopened.configure("auto", original["directions"], original["routes"], profile_revision(stand), 301)
    reopened.stop()
    reopened.resume()
    recovered = reopened.claim(301, stand.generation)
    assert recovered["id"] == job["id"] and recovered["lease"] != job["lease"]
    assert not recovered["progress"].get("model_intent") and "repair_edits" not in recovered["progress"]
    assert (reopened.status()["calls"], reopened.status()["tokens"]) == (1, spent)


def test_normal_mode_does_not_dispatch_unbounded_codex(stand):
    stand.profiles.save_codex(dict(id="managed", models=["test-codex"]), "synthetic-account", {"test-codex": []})
    stand.profiles.select("background", "managed", "test-codex")
    stand.initiatives.configure("auto", ["defect"], ["managed / test-codex"], profile_revision(stand), 0)
    job = claim(stand)
    models = Models(stand, job, Trial(stand, job).current, None)
    with pytest.raises(Hold, match="route_has_no_enforced_output_bound"):
        models.author_route()
    assert stand.initiatives.status()["calls"] == 0


def test_reservation_and_ambiguous_dispatch_are_not_replayed(stand):
    job = claim(stand)
    calls = []

    async def lost_reply(route, role, payload, *, max_output_tokens):
        calls.append((route.model, role))
        assert stand.initiatives.status()["calls"] == 1
        assert stand.initiatives.status()["tokens"] > max_output_tokens
        raise TimeoutError

    trial = Trial(stand, job)
    models = Models(stand, job, trial.current, lost_reply)
    assert {route.model for route in models.reviewers(2)} == {"reviewer-a", "reviewer-b"}
    with pytest.raises(Hold, match="model_delivery_unknown"):
        asyncio.run(models.ask(models.author_route(), "solve", {"task": "synthetic"}))
    with pytest.raises(Hold, match="model_dispatch_unreconciled"):
        asyncio.run(models.ask(models.author_route(), "solve", {"task": "synthetic"}))
    # An additional local evidence source resets the trial, but does not
    # resolve whether the previous dispatch reached a provider.
    queue = Queue(stand.root, "local")
    assert queue.submit("defect", "restore", ["note:903:1"]) == job["id"]
    queue.stop()
    queue.resume()
    recovered = queue.claim(301, stand.generation)
    assert recovered["sources"] != job["sources"]
    retried = Models(stand, recovered, Trial(stand, recovered).current, lost_reply)
    with pytest.raises(Hold, match="model_dispatch_unreconciled"):
        asyncio.run(retried.ask(retried.author_route(), "solve", {"task": "synthetic"}))
    assert queue.status()["calls"] == 1
    assert calls == [("author", "solve")]


@pytest.mark.parametrize("kind,topic,kind_in_trial", [
    ("improvement", "freshness", "optimization"),
    ("capability", "dependency", "ability"),
])
def test_research_observes_real_baseline_but_requires_primary_evidence(stand, monkeypatch, kind, topic, kind_in_trial):
    from emrg.fork import initiative_research

    monkeypatch.setattr(initiative_research, "_PRECEDENTS", {})
    async def forbidden(*args, **kwargs):
        pytest.fail("Missing evidence admitted a model call")

    result = asyncio.run(investigate(stand, claim(stand, kind, topic), ask=forbidden))
    assert (result["reason"], result["wait"], result["proposal"]) == ("verified_source_basis_missing", "review", None)
    assert result["plan"]["kind"] == kind_in_trial and result["evidence"]["records"] == []
    if kind == "improvement":
        assert [row["measurement"] for row in result["observations"]] == [8, 6, 8, 6]
    else:
        assert all(row["actual"] == {"manifests_read": 2, "edges": []} for row in result["observations"])
