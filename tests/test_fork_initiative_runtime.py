import asyncio
from contextlib import closing
from importlib.util import find_spec
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from emrg.fork import observations
from emrg.fork.instance import Runtime


@pytest.fixture
def runtime(tmp_path):
    (tmp_path / "install.json").write_text(json.dumps({
        "format": 1, "repo": str(tmp_path), "initial": "1" * 40, "source": False,
    }))
    controller = Runtime(tmp_path, 1)
    controller.profiles.save(dict(id="example", url="https://example.invalid", models=["model"]), None)
    controller.profiles.select("background", "example", "model")
    yield controller
    controller.db.close()


def configure(runtime, mode="auto", **fields):
    if mode == "auto" and "route_snapshot" not in fields:
        fields["route_snapshot"] = runtime.snapshot()["initiative"].get("route_snapshot")
    return runtime.handle(dict(op="initiative", action="configure", mode=mode,
                               directions=["defect", "improvement", "capability"],
                               routes=["example / model"], **fields))


def test_initiative_controls_and_route_revision(runtime):
    from emrg.fork.initiative_runtime import profile_revision

    assert runtime.snapshot()["initiative"]["mode"] == "off"
    assert configure(runtime, desktop=True, window_generation=0)["status"] == "stale"
    state = configure(runtime, desktop=True, window_generation=1)["initiative"]
    assert state["available"] == ["example / model"]
    assert state["background"] == "example / model"
    assert runtime.snapshot()["initiative"] == state
    assert configure(runtime, limits={"calls": 21})["status"] == "invalid"
    revision = profile_revision(runtime)
    reopened = Runtime(runtime.root, 1)
    try:
        assert profile_revision(reopened) == revision
        assert reopened.snapshot()["initiative"]["mode"] == "auto"
        assert configure(reopened, route_snapshot=state["route_snapshot"])["status"] == "stale"
    finally:
        reopened.db.close()
    runtime.handle(dict(op="select", scope="background", clear=True))
    assert profile_revision(runtime) != revision
    assert runtime.snapshot()["initiative"]["reason"] == "profile"
    assert configure(runtime)["status"] == "needs_model"


def test_self_checks_flow_through_collector_to_status_without_creating_work(runtime, monkeypatch):
    from emrg.fork import self_checks
    from emrg.fork.native import DesktopServer
    from emrg.server.daemon import EmrgServer

    called = []

    def unavailable():
        called.append(True)
        raise OSError("synthetic failure")

    original = self_checks._persona_revert

    async def regression():
        from emrg.fork.persona_context import PersonaTurn

        project = PersonaTurn.request_messages

        def faulty_projection(self, messages):
            result = project(self, messages)
            self.complete_documents.add("SOUL")
            return result

        with monkeypatch.context() as fault:
            fault.setattr(PersonaTurn, "request_messages", faulty_projection)
            return await original()

    monkeypatch.setattr(self_checks, "_persona_revert", regression)
    monkeypatch.setattr(self_checks, "_usage_24h", unavailable)
    monkeypatch.setattr(self_checks, "_session_settings", lambda: self_checks._SessionSettingsCase.STALE_COUNT)
    monkeypatch.setattr(DesktopServer, "_maybe_reflect_memory", EmrgServer._maybe_reflect_memory)
    expected = {
        ("self_check", "persona_revert", "regression"),
        ("self_check", "usage_24h", "unavailable"),
        ("self_check", "reflection_off", "regression"),
        ("self_check", "session_settings", "regression"),
    }
    if find_spec("emrg.fork.turn_checks") is None:
        expected.update(("self_check", code, "unavailable") for code in ("cancel_scope", "task_replay"))

    async def verify():
        layer = runtime.initiative_runtime
        await runtime.tick()
        assert layer.collector is None and not called
        assert configure(runtime)["status"] == "ok"
        await runtime.tick()
        await layer.collector
        state = runtime.snapshot()["initiative"]
        rows = state["observations"]
        assert {(r["component"], r["operation"], r["outcome"]) for r in rows} == expected
        assert all("case" not in r and "stale_count" not in r.values() for r in rows)
        assert not any(state["jobs"].values())
        layer.collect_after = 0
        await runtime.tick()
        await layer.collector
        assert called == [True]
        assert runtime.snapshot()["initiative"]["observations"] == rows
        assert configure(runtime, mode="off")["status"] == "ok"
        await runtime.tick()
        assert runtime.snapshot()["initiative"]["observations"] == []

    asyncio.run(verify())


def test_self_check_result_is_discarded_after_disable_and_reenable(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    # Use the same timestamp for both decisions so that the local mode epoch matters.
    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    layer = runtime.initiative_runtime

    async def verify():
        entered, finish = asyncio.Event(), asyncio.Event()

        async def run():
            entered.set()
            await finish.wait()
            return {"usage_24h": "regression"}

        monkeypatch.setattr(layer.self_checks, "run", run)
        assert configure(runtime, mode="local")["status"] == "ok"
        collection = asyncio.create_task(layer._collect_self_checks())
        await entered.wait()
        assert configure(runtime, mode="off")["status"] == "ok"
        assert configure(runtime, mode="local")["status"] == "ok"
        finish.set()
        await collection
        assert runtime.snapshot()["initiative"]["observations"] == []

    asyncio.run(verify())


def test_reflection_check_runs_again_after_reopening_the_controller(runtime, monkeypatch):
    from emrg.fork.native import DesktopServer
    from emrg.server.daemon import EmrgServer

    async def collect(controller):
        await controller.tick()
        await controller.initiative_runtime.collector
        assert controller.initiative_runtime.self_checks_generation == controller.generation

    assert configure(runtime, mode="local")["status"] == "ok"
    with monkeypatch.context() as fault:
        fault.setattr(DesktopServer, "_maybe_reflect_memory", EmrgServer._maybe_reflect_memory)
        asyncio.run(collect(runtime))
    original, = [
        row for row in observations.recent(runtime.root) if row["operation"] == "reflection_off"
    ]
    assert original["outcome"] == "regression"
    runtime.db.close()

    reopened = Runtime(runtime.root, runtime.generation)
    try:
        results = []
        run = reopened.initiative_runtime.self_checks.run

        async def record():
            result = await run()
            results.append(result)
            return result

        monkeypatch.setattr(reopened.initiative_runtime.self_checks, "run", record)
        asyncio.run(collect(reopened))
        assert len(results) == 1 and "reflection_off" not in results[0]
        assert [row for row in observations.recent(reopened.root) if row["operation"] == "reflection_off"] == [
            original
        ]
    finally:
        reopened.db.close()


@pytest.mark.parametrize("change", ["url", "credential"])
def test_stale_route_snapshot_cannot_enable_automatic_mode(runtime, change):
    desktop = dict(desktop=True, window_generation=1)
    shown = runtime.handle(dict(op="initiative", action="status", **desktop))["initiative"]
    url = "https://replacement.invalid" if change == "url" else "https://example.invalid"
    runtime.profiles.save(dict(id="example", url=url, models=["model"]),
                          "synthetic-rotated-key" if change == "credential" else None)
    assert configure(runtime, route_snapshot=shown.get("route_snapshot"), **desktop)["status"] == "stale"
    fresh = runtime.handle(dict(op="initiative", action="status", **desktop))["initiative"]
    assert fresh["available"] == shown["available"]
    assert fresh["mode"] == "off" and fresh["route_snapshot"] != shown["route_snapshot"]
    assert configure(runtime, route_snapshot=fresh["route_snapshot"], **desktop)["status"] == "ok"


def test_collector_detects_confirmed_loss_with_broken_recovery(runtime, monkeypatch):
    from emrg.fork import initiative_cycle, initiative_runtime
    from emrg.fork.notes import Notes

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    assert configure(runtime)["status"] == "ok"
    lost = runtime.notes.put("fixture", "lost", "owner", "Synthetic loss")
    cancelled = runtime.notes.put("fixture", "cancelled", "owner", "Synthetic cancellation")
    assert runtime.notes.act("fixture", dict(action="cancel", id=cancelled, version=1, rid="cancel"))["status"] == "ok"
    with sqlite3.connect(runtime.notes.queue_path) as db:
        db.execute("DELETE FROM notes WHERE id=?", (lost,))
    reconcile = Notes._reconcile
    monkeypatch.setattr(Notes, "_reconcile", lambda self, db, receipt:
                        "open" if receipt["note_id"] == lost else reconcile(self, db, receipt))
    investigated = []

    async def investigate(_runtime, job):
        investigated.append((job["sources"], job["kind"], job["topic"]))
        return {"reason": "synthetic_observation"}

    monkeypatch.setattr(initiative_cycle, "investigate", investigate)

    async def verify():
        nonlocal now
        await runtime.tick()
        await asyncio.gather(*runtime.running)
        assert runtime.initiatives.status()["jobs"]["queued"] == 1
        now += 301
        await runtime.tick()
        await asyncio.gather(*runtime.running)
        assert investigated == [([f"missing:{lost}"], "defect", "restore")]
        assert runtime.note_states[cancelled] == "cancelled"

    asyncio.run(verify())


@pytest.mark.parametrize("interrupt", ["stop", "profile", "generation", "chat", "delete"])
def test_cancelled_investigation_discards_late_proposal(runtime, monkeypatch, interrupt):
    from emrg.fork import initiative_runtime

    async def verify():
        now = 100
        monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
        configure(runtime)
        added = runtime.handle(dict(op="notes", action="add", rid="note", text="Разобрать потерю поручения"))
        note = added["note"]
        assert runtime.initiatives.status()["jobs"]["queued"] == 0
        runtime.handle(dict(op="notes", action="now", rid="now", id=note["id"], version=note["version"]))
        started = asyncio.Event()
        observed = []
        staged = []

        async def investigate(controller, job):
            route = "example / model"
            assert job["topic"] == "restore"
            assert controller.initiative_current(job, route=route)
            assert controller.initiatives.reserve(job, 4000, route=route)
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                observed.append(controller.initiative_current(job, route=route))
                return {"proposal": {"synthetic": True}}

        class Cards:
            def __init__(self, _controller):
                pass

            def stage(self, job, result):
                staged.append((job, result))

            def goal_allowed(self, job):
                return True

            def invalidate(self, _reason):
                pass

            def revoke_basis(self, _note):
                pass

        monkeypatch.setitem(sys.modules, "emrg.fork.initiative_cycle", SimpleNamespace(investigate=investigate))
        monkeypatch.setattr(runtime.initiative_runtime, "cards_layer", lambda: Cards(runtime))
        now += 299
        await runtime.tick()
        assert not started.is_set()
        now += 1
        await runtime.tick()
        await runtime.tick()
        await asyncio.wait_for(started.wait(), 2)
        if interrupt == "stop":
            runtime.handle(dict(op="initiative", action="stop"))
        elif interrupt == "profile":
            runtime.handle(dict(op="select", scope="background", clear=True))
        elif interrupt == "generation":
            runtime.journal.switch(1, "2" * 40)
            await runtime.tick()
        elif interrupt == "chat":
            runtime.handle(dict(op="send", sid="main", rid="chat", body="synthetic"))
        else:
            runtime.handle(dict(op="notes", action="delete", rid="delete", id=note["id"],
                                version=note["version"] + 1))
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running, return_exceptions=True), 2)
        assert observed == [False]
        assert not staged
        assert runtime.initiatives.status()["tokens"] == 4000
        if interrupt == "stop":
            assert runtime.snapshot()["initiative"]["reason"] == "stopped"
            runtime.handle(dict(op="initiative", action="resume"))
            assert runtime.snapshot()["initiative"]["tokens"] == 4000

    asyncio.run(verify())


def test_silent_loss_and_repeated_reads_create_synthetic_objectives(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    secret = "SYNTHETIC_TEXT_NOT_FOR_MODEL"
    configure(runtime, "local")
    note = runtime.notes.put("main", "test", "owner", secret)
    with sqlite3.connect(runtime.notes.queue_path) as db:
        db.execute("DELETE FROM notes WHERE id=?", (note,))
    event = dict(component="app", operation="read", outcome="success", now=now,
                 episode_id="a" * 32, operation_id="b" * 32, text=secret)
    assert observations.emit(runtime.root, event)
    assert observations.emit(runtime.root, event)
    configure(runtime)

    async def verify():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 5)

    asyncio.run(verify())
    snapshot = runtime.snapshot()["initiative"]
    assert snapshot["jobs"]["queued"] == 2
    read, = [row for row in snapshot["observations"] if row["component"] == "app" and row["operation"] == "read"]
    assert read["repeats"] == 1
    assert runtime.note_states[note] == "missing"
    assert secret not in repr(snapshot)
    assert secret.encode() not in runtime.initiatives.path.read_bytes()


def test_stale_note_replay_does_not_remove_new_basis(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    configure(runtime)
    runtime.handle(dict(op="notes", action="add", rid="note", text="Investigate a lost note"))
    runtime.handle(dict(op="notes", action="now", rid="now", id=1, version=1))
    defer = dict(op="notes", action="defer", rid="defer", id=1, version=2)
    runtime.handle(defer)
    runtime.handle(dict(op="notes", action="now", rid="new-now", id=1, version=3))
    assert runtime.initiatives.status()["jobs"]["queued"] == 1
    assert runtime.handle(defer)["status"] == "ok"
    assert runtime.initiatives.status()["jobs"]["queued"] == 1


@pytest.mark.parametrize("action", ["defer", "cancel"])
def test_restart_revokes_note_before_first_claim(runtime, monkeypatch, action):
    from emrg.fork import initiative_cycle, initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    assert configure(runtime, limits={"idle_seconds": 0})["status"] == "ok"
    for number, topic in enumerate(("restore", "freshness"), 1):
        assert runtime.handle(dict(op="notes", action="add", rid=topic, text=topic))["status"] == "ok"
        assert runtime.handle(dict(op="notes", action="now", rid=f"now-{topic}", id=number,
                                   version=1))["status"] == "ok"
    # Persist the note edit, then reopen without delivering it to the scheduler.
    assert runtime.notes.act("main", dict(action=action, id=1, version=2, rid=action))["status"] == "ok"

    investigated = []

    async def investigate(_runtime, job):
        investigated.append((job["topic"], job["sources"]))
        return {"reason": "synthetic_done"}

    monkeypatch.setattr(initiative_cycle, "investigate", investigate)
    now += 1
    reopened = Runtime(runtime.root, 1)
    monkeypatch.setattr(reopened.initiative_runtime, "_start_collector", lambda: None)

    async def verify():
        await reopened.tick()
        await asyncio.gather(*reopened.running)
        assert investigated == [("freshness", ["note:2:2"])]

    try:
        asyncio.run(verify())
        with closing(sqlite3.connect(reopened.initiatives.path)) as db:
            assert db.execute("SELECT state, attempt FROM jobs ORDER BY sequence").fetchall() == [
                ("revoked", 0), ("finished", 1),
            ]
    finally:
        reopened.db.close()


@pytest.mark.parametrize("cut", ["note_action", "_submit_note"])
def test_auto_priority_recovers_without_client_retry(runtime, monkeypatch, cut):
    from emrg.fork import initiative_runtime

    class Interrupted(BaseException):
        pass

    def interrupt(*args):
        raise Interrupted

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime)["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text="restore"))["status"] == "ok"
    request = dict(op="notes", action="now", rid="now", id=1, version=1)
    monkeypatch.setattr(runtime.initiative_runtime, cut, interrupt)
    with pytest.raises(Interrupted):
        runtime.handle(request)
    assert runtime.initiatives.status()["jobs"]["queued"] == 0

    reopened = Runtime(runtime.root, 1)
    monkeypatch.setattr(reopened.initiative_runtime, "_start_collector", lambda: None)
    try:
        if cut == "note_action":
            assert configure(reopened, "off")["status"] == "ok"
            asyncio.run(reopened.tick())
            assert not any(reopened.initiatives.status()["jobs"].values())
            assert reopened.initiatives.status()["calls"] == 0
            assert configure(reopened)["status"] == "ok"
        asyncio.run(reopened.tick())
        assert reopened.initiatives.status()["jobs"]["queued"] == 1
        assert reopened.handle(request)["note"]["version"] == 2
        assert reopened.initiatives.status()["jobs"]["queued"] == 1
        job = reopened.initiatives.claim(401, 1)
        assert job["sources"] == ["note:1:2"]
        assert reopened.initiatives.finish(job, "synthetic_done")
        assert reopened.handle(dict(op="notes", action="add", rid="second", text="restore"))["status"] == "ok"
        assert reopened.handle(dict(request, rid="next", id=2))["status"] == "ok"
        assert reopened.handle(request)["note"]["version"] == 2
        job = reopened.initiatives.claim(401 + 21_600, 1)
        assert job["sources"] == ["note:2:2"]
    finally:
        reopened.db.close()


@pytest.mark.parametrize("mode", ["off", "local", "consent-lost", "unrecognized"])
def test_replay_does_not_upgrade_local_priority_to_auto(runtime, monkeypatch, mode):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    initial_mode = mode if mode in ("off", "local") else "auto"
    assert configure(runtime, initial_mode)["status"] == "ok"
    if mode == "consent-lost":
        runtime.handle(dict(op="select", scope="background", clear=True))
    text = "synthetic objective" if mode == "unrecognized" else "restore"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text=text))["status"] == "ok"
    request = dict(op="notes", action="now", rid="now", id=1, version=1)
    first = runtime.handle(request)
    assert first["note"]["version"] == 2
    assert runtime.initiatives.status()["jobs"]["queued"] == 0
    if mode == "consent-lost":
        runtime.profiles.select("background", "example", "model")
    if mode == "unrecognized":
        monkeypatch.setattr(runtime.initiative_runtime, "_objective", lambda _: ("defect", "restore"))
    assert configure(runtime)["status"] == "ok"
    assert runtime.handle(request) == first
    before_new_priority = runtime.initiatives.status()
    assert not any(before_new_priority["jobs"].values())
    assert before_new_priority["calls"] == before_new_priority["tokens"] == 0
    assert runtime.handle(dict(request, rid="fresh", version=2))["note"]["version"] == 3
    assert runtime.initiatives.claim(401, 1)["sources"] == ["note:1:3"]


def _tick_note_queue(controller, monkeypatch, inspect_job):
    from emrg.fork import initiative_cycle

    async def investigate(_runtime, job):
        inspect_job(job)
        return {"reason": "synthetic_done"}

    async def tick():
        await controller.tick()
        await asyncio.gather(*controller.running)

    monkeypatch.setattr(initiative_cycle, "investigate", investigate)
    monkeypatch.setattr(controller.initiative_runtime, "_start_collector", lambda: None)
    asyncio.run(tick())
    assert not controller.errors


@pytest.mark.parametrize("action", ["forbid", "cancel", "defer", "delete", "append"])
def test_upgrade_prunes_orphaned_source_from_mixed_job(runtime, monkeypatch, action):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0, "calls": 1})["status"] == "ok"
    for rid in ("old", "valid"):
        assert runtime.handle(dict(op="notes", action="add", rid=rid, text="restore"))["status"] == "ok"
    # The old controller enqueued before an unavailable queue prevented the revoke.
    assert runtime.notes.act("main", dict(action="now", id=1, version=1, rid="old-now"))["status"] == "ok"
    queue = runtime.initiatives
    old_job = queue.submit("defect", "restore", ["note:1:2"], urgent=True, owner=True)
    assert runtime.notes.act("main", dict(action=action, id=1, version=2, rid="edit", text="added"))[
        "status"] == "ok"
    assert runtime.db.execute("SELECT 1 FROM initiative_note_sources").fetchone() is None
    # The only surviving basis is signed. Simulate its intent and queue write before restart.
    assert runtime.initiative_runtime.owner_priority("main", dict(action="now", id=2, version=1, rid="valid-now"))[
        "status"] == "ok"
    assert queue.submit("defect", "restore", ["note:2:2"], urgent=True, owner=True) == old_job
    reopened = Runtime(runtime.root, 1)
    try:
        seen = []

        def reserve(job):
            seen.append((job["id"], job["sources"], job["attempt"]))
            assert queue.reserve(job, 7, route="example / model", dispatch="synthetic-only")
            assert not queue.reserve(job, 7, route="example / model", dispatch="duplicate")

        _tick_note_queue(reopened, monkeypatch, reserve)
        assert seen == [(old_job, ["note:2:2"], 1)]
        assert (queue.status()["calls"], queue.status()["tokens"]) == (1, 7)
        assert reopened.handle(dict(op="notes", action="now", id=2, version=1, rid="valid-now"))[
            "note"]["version"] == 2
        assert queue.status()["jobs"]["finished"] == 1
        assert queue.status()["jobs"]["queued"] == 0
    finally:
        reopened.db.close()


@pytest.mark.parametrize("proof_kind", ["absent", "legacy", "zeroed", "wrong-type", "wrong-version"])
def test_upgrade_or_corruption_requires_fresh_priority(runtime, monkeypatch, proof_kind):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0})["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text="restore"))["status"] == "ok"
    request = dict(op="notes", action="now", rid="old-now", id=1, version=1)
    if proof_kind in ("absent", "legacy"):
        first = runtime.notes.act("main", request)
        with runtime.db:
            runtime.db.execute("INSERT INTO initiative_note_sources VALUES(1,2,'main')")
    else:
        first = runtime.initiative_runtime.owner_priority("main", request)
        # Cut after persisting the mapping but before submission.
        with runtime.db:
            runtime.db.execute("INSERT INTO initiative_note_sources VALUES(1,2,'main')")
    with closing(sqlite3.connect(runtime.notes.receipts_path)) as db, db:
        if proof_kind == "legacy":
            db.execute("INSERT INTO priority_intents VALUES (1,2,?)", (runtime.notes._sign("priority", "main", 1, 2),))
        elif proof_kind == "zeroed":
            db.execute("UPDATE priority_intents SET proof=zeroblob(length(proof))")
        elif proof_kind == "wrong-type":
            db.execute("UPDATE priority_intents SET proof='corrupt proof'")
        elif proof_kind == "wrong-version":
            db.execute("UPDATE priority_intents SET version=3")
    queue = runtime.initiatives
    if proof_kind in ("absent", "legacy", "wrong-version"):
        queue.submit("defect", "restore", ["note:1:2"], urgent=True, owner=True)
    reopened = Runtime(runtime.root, 1)
    try:
        seen = []
        _tick_note_queue(reopened, monkeypatch, seen.append)
        assert reopened.handle(request) == first
        _tick_note_queue(reopened, monkeypatch, seen.append)
        assert seen == [] and queue.status()["calls"] == queue.status()["tokens"] == 0
        with closing(sqlite3.connect(queue.path)) as db:
            assert all(row == ("revoked", 0) for row in db.execute("SELECT state, attempt FROM jobs"))
        assert reopened.handle(dict(request, rid="fresh", version=2))["note"]["version"] == 3
        _tick_note_queue(reopened, monkeypatch, seen.append)
        assert [(job["sources"], job["attempt"]) for job in seen] == [(["note:1:3"], 1)]
    finally:
        reopened.db.close()


def test_claim_rechecks_proof_after_reconciliation(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0})["status"] == "ok"
    for number in (1, 2):
        assert runtime.handle(dict(op="notes", action="add", rid=str(number), text="restore"))["status"] == "ok"
        assert runtime.handle(dict(op="notes", action="now", rid=f"now-{number}", id=number, version=1))[
            "status"] == "ok"
    assert runtime.initiative_runtime.note_sources_ready
    with closing(sqlite3.connect(runtime.notes.receipts_path)) as db, db:
        db.execute("UPDATE priority_intents SET proof=(SELECT proof FROM priority_intents WHERE note_id=2) "
                   "WHERE note_id=1")
    seen = []
    _tick_note_queue(runtime, monkeypatch, seen.append)
    assert [job["sources"] for job in seen] == [["note:2:2"]]


def test_wrong_queued_objective_cannot_use_valid_priority_proof(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0})["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text="restore"))["status"] == "ok"
    request = dict(op="notes", action="now", rid="now", id=1, version=1)
    first = runtime.handle(request)
    assert first["status"] == "ok"
    queue = runtime.initiatives
    with closing(sqlite3.connect(queue.path)) as db, db:
        db.execute("UPDATE jobs SET kind='capability', topic='dependency'")
    seen = []
    _tick_note_queue(runtime, monkeypatch, seen.append)
    assert runtime.handle(request) == first
    _tick_note_queue(runtime, monkeypatch, seen.append)
    assert seen == [] and queue.status()["calls"] == queue.status()["tokens"] == 0
    with closing(sqlite3.connect(queue.path)) as db:
        assert db.execute("SELECT state, attempt FROM jobs").fetchall() == [("revoked", 0)]


def test_upgrade_prunes_orphan_without_repeating_unknown_dispatch(runtime, monkeypatch):
    from emrg.fork import initiative_runtime
    from emrg.fork.initiative import Queue

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0, "interval_seconds": 0})["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text="restore"))["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="now", rid="now", id=1, version=1))["status"] == "ok"
    legacy_queue = Queue(runtime.root, "local")
    legacy_queue.submit("defect", "restore", ["note:99:2", "note:malformed"])
    first = legacy_queue.claim(100, 1)
    assert first["sources"] == ["note:1:2", "note:99:2", "note:malformed"]
    assert legacy_queue.reserve(first, 7, route="example / model", dispatch="unknown-send")

    reopened = Runtime(runtime.root, 1)
    try:
        reopened.initiative_runtime.refresh()
        assert reopened.initiative_runtime.review_allowed()
        queue = reopened.initiatives
        second = queue.claim(101, 1)
        assert (second["id"], second["attempt"], second["sources"], second["progress"]) == (
            first["id"], 2, ["note:1:2"], {"model_intent": "unknown-send"},
        )
        assert not queue.valid(first)
        assert not queue.reserve(second, 7, route="example / model", dispatch="repeat-send")
        assert (queue.status()["calls"], queue.status()["tokens"]) == (1, 7)
    finally:
        reopened.db.close()


@pytest.mark.parametrize("submitted", [False, True])
def test_restart_uses_objective_signed_at_priority(runtime, monkeypatch, submitted):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime, limits={"idle_seconds": 0})["status"] == "ok"
    assert runtime.handle(dict(op="notes", action="add", rid="add", text="restore"))["status"] == "ok"
    request = dict(op="notes", action="now", rid="now", id=1, version=1)
    # Interrupt either side of insertion into the initiative queue.
    prioritize = runtime.handle if submitted else lambda req: runtime.initiative_runtime.owner_priority("main", req)
    assert prioritize(request)["status"] == "ok"
    reopened = Runtime(runtime.root, 1)
    monkeypatch.setattr(reopened.initiative_runtime, "_objective", lambda _: ("capability", "dependency"))
    try:
        seen = []
        _tick_note_queue(reopened, monkeypatch, seen.append)
        assert [(job["kind"], job["topic"], job["sources"]) for job in seen] == [
            ("defect", "restore", ["note:1:2"]),
        ]
    finally:
        reopened.db.close()


def test_recover_unacknowledged_deletion_of_basis(runtime, monkeypatch):
    from emrg.fork import initiative_runtime
    from emrg.fork.initiative_cards import InitiativeCards

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    configure(runtime)
    runtime.handle(dict(op="notes", action="add", rid="note", text="Investigate a lost note"))
    with sqlite3.connect(runtime.notes.queue_path) as db:
        db.execute("DELETE FROM notes WHERE id=1")
    # Keep a card on a receipt that was discovered as missing, not from explicit
    # work-order priority. A terminal receipt after restart must still revoke it.
    runtime.initiatives.submit("defect", "restore", ["missing:1"])
    runtime.cards.create("initiative", "1" * 40, "Synthetic")
    revoked = []

    monkeypatch.setattr(InitiativeCards, "revoke_basis", lambda self, note: revoked.append(note))
    # Recreate an intact second note and delete it directly, bypassing the
    # controller hook as if it crashed after the local Notes transaction.
    runtime.handle(dict(op="notes", action="add", rid="note-2", text="Synthetic"))
    runtime.initiatives.submit("defect", "restore", ["missing:2"])
    assert runtime.notes.act("main", dict(action="delete", id=2, version=1, rid="remove")) == {"status": "ok"}
    reopened = Runtime(runtime.root, 1)

    async def verify():
        await reopened.tick()
        if reopened.running:
            await asyncio.wait_for(asyncio.gather(*reopened.running), 5)

    try:
        asyncio.run(verify())
        assert revoked == [2]
        assert reopened.initiatives.status()["jobs"]["queued"] == 1
        job = reopened.initiatives.claim(400, 1)
        assert job["sources"] == ["missing:1"]
    finally:
        reopened.db.close()


@pytest.mark.parametrize("with_hook", [False, True])
def test_restart_after_cancellation_with_queue_loss(runtime, monkeypatch, with_hook):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime)["status"] == "ok"
    cancelled = runtime.notes.put("main", "terminal", "owner", "Synthetic cancellation")
    lost = runtime.notes.put("main", "lost", "owner", "Synthetic loss")
    request = dict(op="notes", action="cancel", id=cancelled, version=1, rid="cancel")
    if with_hook:
        reply = runtime.handle(request)
    else:
        reply = runtime.notes.act("main", request)
    assert reply["status"] == "ok"
    with closing(sqlite3.connect(runtime.notes.queue_path)) as db, db:
        db.execute("DELETE FROM notes WHERE id IN (?, ?)", (cancelled, lost))
    reopened = Runtime(runtime.root, 1)
    try:
        for _ in range(2):
            asyncio.run(reopened.initiative_runtime._collect())
            assert reopened.note_states == {cancelled: "cancelled", lost: "missing"}
        with pytest.raises(ValueError, match="needs a current source"):
            reopened.initiatives.submit("defect", "restore", [f"missing:{cancelled}"])
        job = reopened.initiatives.claim(401, 1)
        assert job["sources"] == [f"missing:{lost}"]
    finally:
        reopened.db.close()


def test_revoked_missing_source_does_not_block_collection_after_restart(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    assert configure(runtime)["status"] == "ok"
    cancelled = runtime.notes.put("main", "terminal", "owner", "Synthetic cancellation")
    lost = runtime.notes.put("main", "lost", "owner", "Synthetic loss")
    assert runtime.handle(dict(op="notes", action="cancel", id=cancelled, version=1, rid="cancel"))["status"] == "ok"
    with closing(sqlite3.connect(runtime.notes.queue_path)) as db, db:
        db.execute("DELETE FROM notes WHERE id IN (?, ?)", (cancelled, lost))
    # Simulate the former startup recovery running before the controller was upgraded.
    with closing(sqlite3.connect(runtime.notes.receipts_path)) as db, db:
        db.execute("UPDATE receipts SET state = 'missing' WHERE note_id = ? AND creation = 1", (cancelled,))
    reopened = Runtime(runtime.root, 1)
    try:
        asyncio.run(reopened.initiative_runtime._collect())
        job = reopened.initiatives.claim(401, 1)
        assert job["sources"] == [f"missing:{lost}"]
    finally:
        reopened.db.close()


def test_corrupt_initiative_queue_does_not_stop_controller(runtime):
    runtime.initiatives.path.write_bytes(b"synthetic damaged database")
    assert runtime.handle(dict(op="snapshot"))["initiative"]["reason"] == "unavailable"
    asyncio.run(runtime.tick())
    assert runtime.handle(dict(op="ping"))["status"] == "ok"


def test_dispatch_stages_exact_checked_result_and_routes_condition(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    configure(runtime)
    runtime.handle(dict(op="notes", action="add", rid="note", text="Разобрать связи и зависимости"))
    runtime.handle(dict(op="notes", action="now", rid="now", id=1, version=1))
    result = {"status": "checked", "proposal": {"summary": "Synthetic dependency"}}
    staged = []
    decided = []

    async def investigate(controller, job):
        assert job["topic"] == "dependency"
        assert controller.initiative_current(job, route="example / model")
        return result

    class Cards:
        def stage(self, job, answer):
            staged.append(answer)
            assert answer is result and runtime.initiative_current(job)
            return runtime.cards.create("initiative", "1" * 40, "Synthetic", state="review")

        def goal_allowed(self, job):
            return True

        def decide(self, *args):
            decided.append(args)
            return "checking"

    cards = Cards()
    monkeypatch.setitem(sys.modules, "emrg.fork.initiative_cycle", SimpleNamespace(investigate=investigate))
    monkeypatch.setattr(runtime.initiative_runtime, "cards_layer", lambda: cards)
    runtime.control.initiative = cards
    now += 300

    async def verify():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 5)
        card, = runtime.cards.all()
        condition = dict(omit=["example.py"])
        reply = runtime.handle(dict(op="decide", action="condition", id=card["id"],
                                    rev=card["rev"], version=card["version"], rid="condition",
                                    comment="Убрать пример", scope=condition))
        assert reply["status"] == "checking"
        assert decided == [(card["id"], card["rev"], card["version"], "condition",
                            "condition", "Убрать пример", condition)]
        assert not runtime.running

    asyncio.run(verify())
    assert staged == [result]
    assert runtime.initiatives.status()["jobs"]["finished"] == 1


def test_independent_authority_stop_survives_local_resume(runtime, monkeypatch):
    from bootstrap.authority import Authority
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    configure(runtime)
    assert runtime.initiatives.submit("defect", "restore", ["synthetic-receipt"])
    Authority(runtime.root).stop()

    async def verify():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 5)

    now += 301
    asyncio.run(verify())
    assert runtime.snapshot()["initiative"]["reason"] == "authority_stopped"
    assert runtime.handle(dict(op="initiative", action="resume"))["status"] == "unavailable"
    assert runtime.initiatives.status()["jobs"]["running"] == 0


def test_unsampled_independent_stop_revokes_lease_and_saved_votes(runtime, monkeypatch):
    from bootstrap.authority import Authority
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    configure(runtime, limits={"idle_seconds": 1, "interval_seconds": 1})
    queue = runtime.initiatives
    queue.submit("defect", "restore", ["synthetic-receipt"])
    now += 2
    job = queue.claim(now, runtime.generation)
    assert runtime.initiative_current(job)
    assert queue.reserve(job, 100)
    assert queue.checkpoint(job, {"challenge": {"synthetic": "vote"}})

    Authority(runtime.root).stop()
    Authority(runtime.root).resume()

    assert not runtime.initiative_current(job)
    assert not queue.valid(job)
    assert queue.status()["calls"] == 1
    now += 2
    reopened = Runtime(runtime.root, 1)
    try:
        reopened.initiative_runtime.refresh()
        retry = reopened.initiatives.claim(now, reopened.generation)
        assert retry is not None and retry["lease"] != job["lease"]
        assert retry["progress"] == {}
        assert reopened.initiatives.status()["calls"] == 1
    finally:
        reopened.db.close()


@pytest.mark.parametrize("effect", ["send", "seal", "legacy_seal"])
def test_unknown_effect_survives_independent_stop_and_restart(runtime, monkeypatch, effect):
    from bootstrap.authority import Authority
    from emrg.fork import initiative_runtime
    from emrg.fork.initiative_models import Hold, Models

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    assert configure(runtime, limits={"idle_seconds": 0, "interval_seconds": 1})["status"] == "ok"
    queue = runtime.initiatives
    queue.submit("defect", "restore", ["fixture"])
    job = queue.claim(now, runtime.generation)
    attempts = []

    async def timeout(route, *_args, **_kwargs):
        attempts.append(route.model)
        raise TimeoutError

    if effect == "send":
        models = Models(runtime, job, lambda: None, timeout)
        with pytest.raises(Hold, match="model_delivery_unknown"):
            asyncio.run(models.ask(models.author_route(), "solve", {}))
    else:
        assert queue.candidate(job, seal="tested-revision")
    if effect == "legacy_seal":
        with sqlite3.connect(queue.path) as db:
            db.execute("ALTER TABLE jobs DROP COLUMN seal_dispatch")
            db.execute("PRAGMA user_version=2")
    charged = queue.status()["tokens"]
    Authority(runtime.root).stop()
    Authority(runtime.root).resume()
    now += 1
    reopened = Runtime(runtime.root, 1)
    try:
        reopened.initiative_runtime.refresh()
        resumed = reopened.initiatives.claim(now, reopened.generation)
        assert resumed["id"] == job["id"] and resumed["lease"] != job["lease"]
        if effect == "send":
            retried = Models(reopened, resumed, lambda: None, timeout)
            with pytest.raises(Hold, match="model_dispatch_unreconciled"):
                asyncio.run(retried.ask(retried.author_route(), "solve", {}))
            assert attempts == ["model"]
        else:
            assert resumed["progress"] == {"seal_intent": "tested-revision"}
            assert not reopened.initiatives.finish_seal(job, dict(status="ok", revision="tested-revision"))
            assert not reopened.initiatives.candidate(resumed, seal="tested-revision")
            assert not attempts
        assert reopened.initiatives.status()["tokens"] == charged
    finally:
        reopened.db.close()


def test_native_read_emits_only_diagnostic_fields(runtime, tmp_path, monkeypatch):
    from emrg.fork import initiative_runtime, native
    from emrg.fork.owner import Chat, OwnerTool, turn
    from emrg.server.tool_types import ToolResult

    monkeypatch.setattr(initiative_runtime, "clock", lambda: 100)
    configure(runtime, "local")
    workspace = tmp_path / "synthetic-project"
    workspace.mkdir()
    sample = workspace / "private-name.txt"
    sample.write_text("synthetic-content")
    chat = Chat("synthetic", workspace, "synthetic-chat", {}, request_id="synthetic")

    class Tool:
        def definition(self):
            return SimpleNamespace(name="read")

        async def execute(self, _args):
            return ToolResult(name="read", content=sample.read_text())

    async def verify():
        episode = native._read_episode.set(native._ReadEpisode("a" * 32, runtime.initiative_runtime.observation_epoch))
        selected = native._workspace.set((workspace, workspace / ".local-profile", workspace))
        owner = turn.set(chat)
        try:
            tool = native.ProjectTool(Tool(), runtime)
            for _ in range(2):
                result = await tool.execute({"file_path": sample.name})
                assert result.content == "synthetic-content"
            assert not (await tool.execute({"file_path": sample.name, "start_line": 2})).error
            assert await OwnerTool(runtime, runtime.rules).run(
                chat, {"action": "observe", "text": "synthetic-chat"}
            ) == {"status": "disabled"}
        finally:
            turn.reset(owner)
            native._workspace.reset(selected)
            native._read_episode.reset(episode)

    asyncio.run(verify())
    row, = runtime.snapshot()["initiative"]["observations"]
    assert row["component"] == "app" and row["operation"] == "read"
    assert (row["episodes"], row["operations"], row["repeats"]) == (1, 2, 2)
    assert row["version"] == "1" * 40
    stored = (runtime.root / "local" / "observations.sqlite3").read_bytes()
    for private in (b"private-name", b"synthetic-content", b"synthetic-chat"):
        assert private not in stored


def test_delete_revokes_basis_while_cutover_drains(runtime, monkeypatch):
    runtime.handle(dict(op="notes", action="add", rid="note", text="Synthetic basis"))
    runtime.cards.create("initiative", "1" * 40, "Synthetic", state="waiting")
    revoked = []
    layer = runtime.initiative_runtime.cards_layer()
    monkeypatch.setattr(layer, "revoke_basis", revoked.append)
    runtime.activity.drain()
    reply = runtime.handle(dict(op="notes", action="delete", id=1, version=1, rid="remove",
                                desktop=True, window_generation=1))
    assert reply["status"] == "ok"
    assert revoked == [1]


def test_real_investigator_waits_without_separate_source(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    configure(runtime)
    runtime.initiatives.submit("defect", "restore", ["synthetic-receipt"])
    now += 300

    async def verify():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 5)

    asyncio.run(verify())
    state = runtime.snapshot()["initiative"]
    assert state["jobs"]["waiting"] == 1
    assert state["reason"] == "reconcile"
    assert runtime.snapshot()["errors"][-1] == "initiative / source_baseline_unavailable"
    assert state["tokens"] == state["calls"] == 0
    assert runtime.cards.all() == []


def test_off_mode_polls_leave_queue_untouched(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    before = runtime.initiatives.path.stat().st_mtime_ns
    for now in range(1000, 1004):
        assert runtime.snapshot()["initiative"]["mode"] == "off"
        asyncio.run(runtime.tick())
    assert runtime.initiatives.path.stat().st_mtime_ns == before
    assert runtime.initiative_runtime.collector is None


def test_forbidden_goal_is_finished_before_investigation(runtime, monkeypatch):
    from emrg.fork import initiative_cycle, initiative_runtime
    from emrg.fork.initiative_cards import _goal

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    configure(runtime)
    runtime.initiatives.submit("defect", "restore", ["observation:1"])
    goal = _goal({"kind": "defect", "topic": "restore"})
    with runtime.db:
        runtime.db.execute("INSERT INTO initiative_goals VALUES (?)", (goal,))

    async def forbidden(*args):
        pytest.fail("Rejected canonical goal reached the investigator")

    monkeypatch.setattr(initiative_cycle, "investigate", forbidden)
    now += 301

    async def verify():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 10)

    asyncio.run(verify())
    assert runtime.initiatives.status()["jobs"]["finished"] == 1


def test_successful_independent_reads_submit_dependency_without_owner_work(runtime, monkeypatch):
    from emrg.fork import initiative_runtime

    now = 100
    monkeypatch.setattr(initiative_runtime, "clock", lambda: now)
    assert configure(runtime)["status"] == "ok"
    version = runtime.journal.current()["bundle"]

    def read_episode(episode):
        for operation in (1, 2):
            assert observations.emit(runtime.root, dict(component="app", operation="read", outcome="success",
                now=now, version=version, episode_id=f"{episode:032x}", operation_id=f"{episode * 10 + operation:032x}"))

    async def collect():
        await runtime.tick()
        if runtime.running:
            await asyncio.wait_for(asyncio.gather(*runtime.running), 15)

    read_episode(1)
    asyncio.run(collect())
    assert runtime.initiatives.status()["jobs"]["queued"] <= 1
    read_episode(2)
    read_episode(3)
    runtime.initiative_runtime.collect_after = 0
    asyncio.run(collect())
    with sqlite3.connect(runtime.initiatives.path) as db:
        job = db.execute("SELECT kind, topic, owner, state FROM jobs WHERE topic='dependency'").fetchone()
    assert job == ("capability", "dependency", 0, "queued")
    assert runtime.note_states == {}


def test_closed_window_collector_failure_is_visible_and_retryable(runtime, tmp_path, monkeypatch):
    from bootstrap.launch import record_launch_failure

    record_launch_failure(runtime.root)
    assert not runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='launcher_failures'").fetchone()
    assert configure(runtime, "local")["status"] == "ok"
    record_launch_failure(runtime.root)
    failed = tmp_path / "failed-collector.py"
    failed.write_text("raise SystemExit(4)\n", encoding="utf-8")

    async def verify():
        with monkeypatch.context() as patch:
            patch.setattr(observations, "__file__", str(failed))
            await runtime.tick()
            await asyncio.wait_for(runtime.initiative_runtime.collector, 10)
        assert runtime.errors == ["observations / unavailable"]
        runtime.initiative_runtime.collect_after = 0
        await runtime.tick()
        await asyncio.wait_for(runtime.initiative_runtime.collector, 10)
        assert runtime.errors == ["observations / unavailable"]
        launch, = [row for row in observations.recent(runtime.root) if row["component"] == "launcher"]
        assert (launch["component"], launch["outcome"], launch["episodes"]) == ("launcher", "error", 1)
        assert not runtime.db.execute("SELECT 1 FROM launcher_failures").fetchone()
        assert runtime.handle(dict(op="ping"))["status"] == "ok"

    asyncio.run(verify())
