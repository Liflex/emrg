from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from emrg.fork.initiative import Queue


def active(tmp_path):
    q = Queue(tmp_path, "id")
    q.configure("auto", ["defect", "improvement", "capability"], ["p / a"], "v", 0)
    return q


def test_two_ticks_and_revoked_response(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["n1"])
    assert not q.claim(299, 1)
    with ThreadPoolExecutor(2) as pool:
        jobs = list(filter(None, pool.map(lambda _: q.claim(300, 1), range(2))))
    job, = jobs
    assert not q.reserve(job, 100001)
    assert sum(q.reserve(job, 5000) for _ in range(21)) == 20
    assert q.variant(job) and q.variant(job) and not q.variant(job)
    assert q.candidate(job) and not q.candidate(job)
    q.sync(301, 1, "changed", busy=False)
    other = Queue(tmp_path, "id")
    other.sync(1, 1, "v", busy=False)
    assert not other.valid(job) and not other.reserve(job, None)
    assert other.status()["tokens"] == 100000


def test_priority_and_stop(tmp_path):
    q = Queue(tmp_path, "id")
    assert not q.claim(600, 1)
    q = active(tmp_path)
    q.submit("capability", "link", ["a"])
    for i in range(5):
        q.submit("defect", "restore", [str(i)])
        job = q.claim(300 + 21600*i, 1)
        assert job["kind"] == ("capability" if i == 4 else "defect")
        assert q.finish(job, "done")
    job = q.claim(110000, 1)
    q.stop()
    assert not q.valid(job) and not q.finish(job, "done")
    q.resume()
    q.sync(111000, 1, "v", busy=True)
    assert not q.claim(111001, 1)
    assert q.claim(111300, 1)


def test_expiry_and_crash_limit(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a"])
    first = q.claim(300, 1)
    assert q.reserve(first, 20)
    assert not q.claim(30000, 1)
    assert not q.valid(first)
    second = q.claim(60000, 1)
    assert second and second["attempt"] == 2
    assert not q.claim(90000, 1)
    assert q.status()["paused"] and not q.claim(120000, 2)


def test_revocation_removes_one_basis(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a", "b"])
    job = q.claim(300, 1)
    q.revoke("a")
    assert not q.valid(job)
    assert q.claim(22222, 1)["sources"] == ["b"]


def test_wait_restores_checkpoint_and_invalidates_old_attempt(tmp_path):
    q = active(tmp_path)
    number = q.submit("defect", "restore", ["a"])
    job = q.claim(300, 1)
    assert q.checkpoint(job, {"step": "reviewed", "record": "local-record-9"})
    assert not q.checkpoint(job, {"unserializable": object()})
    assert q.wait(job, "review")
    assert q.status()["reason"] == "review"

    other = Queue(tmp_path, "id")
    attempt = other.claim(21_900, 1)
    assert attempt["id"] == number and attempt["attempt"] == 2
    assert attempt["progress"] == job["progress"] == {"step": "reviewed", "record": "local-record-9"}
    assert not q.checkpoint(job, {"step": "late"})
    assert not q.renew(job) and not q.wait(job, "reconcile") and not q.finish(job, "done")
    assert not q.reserve(job, 1) and not q.variant(job) and not q.candidate(job)
    assert q.finish(attempt, "done")
    assert q.submit("defect", "restore", ["a"]) == number
    assert not q.claim(43_500, 1)


def test_v1_unknown_dispatch_survives_migration_and_late_receipt_is_exact(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a"])
    job = q.claim(300, 1)
    assert q.reserve(job, 120, dispatch="old-send")
    assert q.wait(job, "reconcile")
    with sqlite3.connect(q.path) as db:
        db.execute("ALTER TABLE jobs DROP COLUMN model_dispatch")
        db.execute("ALTER TABLE jobs DROP COLUMN seal_dispatch")
        db.execute("PRAGMA user_version=1")

    migrated = Queue(tmp_path, "id")
    assert migrated.submit("defect", "restore", ["b"]) == job["id"]
    first = migrated.claim(21_900, 1)
    assert first["sources"] == ["a", "b"] and first["progress"] == {"model_intent": "old-send"}
    assert not migrated.reserve(first, 120, dispatch="unconfirmed-replay")
    assert not migrated.checkpoint(first, {})
    assert migrated.wait(first, "reconcile")

    migrated.discard_model_dispatch(job, "old-send")
    second = migrated.claim(43_500, 1)
    assert second["progress"] == {} and migrated.reserve(second, 150, dispatch="new-send")
    migrated.discard_model_dispatch(job, "old-send")
    assert migrated.wait(second, "reconcile")
    third = migrated.claim(65_100, 1)
    assert third["progress"]["model_intent"] == "new-send"
    assert (migrated.status()["calls"], migrated.status()["tokens"]) == (2, 270)


def test_wait_yields_to_fresh_work_of_same_priority(tmp_path):
    q = active(tmp_path)
    stalled = q.submit("defect", "stalled", ["a"])
    fresh = q.submit("defect", "fresh", ["b"])
    q.submit("improvement", "lower-priority", ["c"])
    urgent = q.submit("defect", "urgent", ["d"], urgent=True)
    job = q.claim(300, 1)
    assert job["id"] == urgent and q.wait(job, "review")
    job = q.claim(21_900, 1)
    assert job["id"] == urgent and q.finish(job, "done")
    job = q.claim(43_500, 1)
    assert job["id"] == stalled and q.wait(job, "review")
    job = Queue(tmp_path, "id").claim(65_100, 1)
    assert job["id"] == fresh and q.wait(job, "review")
    job = q.claim(86_700, 1)
    assert job["id"] == stalled and q.wait(job, "review")
    assert q.claim(108_300, 1)["id"] == fresh


@pytest.mark.parametrize("stopped", [False, True])
def test_unchanged_blocked_poll_does_not_rewrite_settings(tmp_path, stopped):
    q = active(tmp_path)
    if stopped:
        q.stop()
    assert not q.sync(300, 1, "v", busy=not stopped)
    with sqlite3.connect(q.path) as observer:
        version = observer.execute("PRAGMA data_version").fetchone()[0]
        assert not q.sync(301, 1, "v", busy=not stopped)
        assert not q.claim(302, 1)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == version


def test_busy_coalescing_preserves_idle_window_after_clock_rollback_and_restart(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "first", ["a"])
    assert not q.sync(500, 1, "v", busy=True)
    assert not q.sync(750, 1, "v", busy=True)
    assert not q.sync(700, 1, "v", busy=False)
    assert not q.claim(1049, 1)

    reopened = Queue(tmp_path, "id")
    assert not reopened.claim(1100, 1)
    assert reopened.sync(1100, 1, "v", busy=False)
    assert not reopened.claim(1399, 1)
    assert reopened.claim(1400, 1)


def test_checkpoint_rejects_an_older_snapshot_of_the_current_attempt(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a"])
    job = q.claim(300, 1)
    previous = json.loads(json.dumps(job))
    assert q.checkpoint(job, {"step": "intent"})
    assert not q.checkpoint(previous, {"step": "stale"})
    assert previous["progress"] == {}
    assert job["progress"] == {"step": "intent"}


def test_changed_job_basis_cannot_authorize_an_effect(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a"])
    job = q.claim(300, 1)
    assert not q.valid({**job, "sources": ["b"]})
    assert not q.reserve({**job, "kind": "capability"}, 1)
    assert q.valid(job)


def test_busy_stop_and_new_generation_invalidate_old_work(tmp_path):
    q = Queue(tmp_path, "id")
    q.configure("auto", ["defect"], ["p / a"], "v", 0,
                limits={"idle_seconds": 2, "interval_seconds": 2})
    q.submit("defect", "restore", ["a"])
    first = q.claim(2, 1)
    assert q.reserve(first, 9)
    assert not q.sync(3, 1, "v", busy=True)
    assert not q.reserve(first, 1)
    assert not q.claim(4, 1)
    assert q.sync(5, 1, "v", busy=False)
    second = q.claim(5, 1)
    assert second["attempt"] == 2

    other = Queue(tmp_path, "id")
    assert other.sync(6, 2, "v", busy=False)
    assert not q.valid(second)
    third = other.claim(7, 2)
    assert third["generation"] == 2
    assert not q.sync(8, 1, "old", busy=True)
    assert other.valid(third)
    other.stop()
    reopened = Queue(tmp_path, "id")
    assert reopened.status()["reason"] == "stopped"
    assert reopened.status()["tokens"] == 9 and not reopened.claim(10, 2)
    reopened.resume()
    assert reopened.claim(10, 2)["attempt"] == 4
    assert not q.finish(third, "done")


def test_utc_budget_is_shared_across_routes_and_kept_after_rollback(tmp_path):
    q = Queue(tmp_path, "id")
    q.configure("auto", ["defect"], ["p / a", "q / reviewer"], "v", 0,
                limits={"calls": 2, "tokens": 30})
    q.submit("defect", "restore", ["a"])
    job = q.claim(86_390, 1)
    assert not q.reserve(job, 10)
    assert not q.reserve(job, 10, route="q / foreign")
    assert not q.reserve(job, None, route="q / reviewer")
    assert q.reserve(job, 10, route="p / a")
    assert q.reserve(job, 15, route="q / reviewer")
    assert not q.reserve(job, 1, route="p / a")
    assert q.candidate(job) and not q.candidate(job)

    other = Queue(tmp_path, "id")
    assert other.sync(86_400, 1, "v", busy=False)
    assert other.status()["calls"] == other.status()["tokens"] == 0
    assert other.candidate(job)
    assert other.reserve(job, 24, route="q / reviewer")
    assert not q.sync(86_399, 1, "v", busy=False)
    assert not q.reserve(job, 7, route="p / a")
    assert q.status()["tokens"] == 24
    assert not q.sync(86_401, 1, "revoked", busy=False)
    assert not other.sync(86_402, 1, "v", busy=False)
    assert not other.valid(job) and other.status()["reason"] == "profile"
    assert other.status()["tokens"] == 24


def test_coalescing_and_partial_revocation_clear_progress_and_keep_privacy(tmp_path):
    q = active(tmp_path)
    number = q.submit("defect", "local-topic", ["observation-1"])
    assert q.submit("defect", "local-topic", ["observation-1", "observation-2"]) == number
    job = q.claim(300, 1)
    assert job["sources"] == ["observation-1", "observation-2"]
    assert q.checkpoint(job, {"record": "local-record"})
    q.revoke("observation-1")
    assert not q.valid(job)
    assert not q.checkpoint(job, {"step": "late"})
    with pytest.raises(ValueError):
        q.submit("defect", "local-topic", ["observation-1"])
    rerun = q.claim(21_900, 1)
    assert rerun["id"] == number and rerun["sources"] == ["observation-2"]
    assert rerun["progress"] == {}
    assert q.wait(rerun, "local-wait-reason")
    status = q.status()
    assert status["jobs"] == {"queued": 0, "running": 0, "waiting": 1, "finished": 0, "revoked": 0}
    assert all(value not in json.dumps(status) for value in (
        number, "local-topic", "observation-1", "observation-2", "local-record", "local-wait-reason",
    ))


def test_variant_deadline_caps_lease_renewal_and_survives_reopen(tmp_path):
    q = Queue(tmp_path, "id")
    q.configure("auto", ["defect"], ["p / a"], "v", 0,
                limits={"idle_seconds": 1, "interval_seconds": 1, "lease_seconds": 2, "variant_seconds": 3})
    q.submit("defect", "restore", ["a"])
    job = q.claim(1, 1)
    assert q.variant(job) and job["deadline"] == 3
    other = Queue(tmp_path, "id")
    assert other.sync(2, 1, "v", busy=False)
    assert other.renew(job) and job["deadline"] == 4
    assert other.sync(3, 1, "v", busy=False)
    assert other.renew(job) and job["deadline"] == 4
    assert not other.sync(4, 1, "v", busy=False)
    assert not q.renew(job)
    second = other.claim(5, 1)
    assert second["attempt"] == 2
    assert other.variant(second) and not other.variant(second)


def test_reported_crashes_pause_until_explicit_resume(tmp_path):
    q = active(tmp_path)
    q.submit("defect", "restore", ["a"])
    assert q.wait(q.claim(300, 1), "crash")
    assert not q.status()["paused"]
    assert q.wait(q.claim(21_900, 1), "crash")
    reopened = Queue(tmp_path, "id")
    assert reopened.status()["paused"] and reopened.status()["reason"] == "crashes"
    assert not reopened.claim(50_000, 1)
    reopened.resume()
    assert reopened.claim(50_000, 1)["attempt"] == 3


def test_only_explicitly_configured_directions_can_start(tmp_path):
    q = Queue(tmp_path, "id")
    q.submit("risk", "potential-loss", ["risk-1"])
    q.submit("improvement", "repeat-work", ["improvement-1"], owner=True)
    q.submit("improvement", "urgent-work", ["improvement-2"], urgent=True)
    q.submit("improvement", "other-work", ["improvement-3"])
    state = q.status()
    assert state["mode"] == "off" and state["directions"] == state["routes"] == []
    assert not q.claim(300, 1)
    q.configure("local", [], [], "", 300)
    assert not q.claim(600, 1)
    with pytest.raises(ValueError):
        q.configure("auto", ["improvement"], [], "v", 600)
    assert q.status()["mode"] == "local"

    q.configure("auto", ["improvement"], ["p / a"], "v", 600)
    first = q.claim(900, 1)
    assert first["topic"] == "urgent-work" and q.finish(first, "done")
    second = q.claim(22_500, 1)
    assert second["topic"] == "repeat-work" and q.finish(second, "done")
    q.configure("auto", ["defect", "improvement"], ["p / a"], "v", 22_500)
    assert q.claim(44_100, 1)["kind"] == "risk"
