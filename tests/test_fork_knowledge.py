import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import itertools
import os
import random
import shutil
import sqlite3
import threading

import pytest

from emrg.fork.knowledge import Candidate, KnowledgeProxy, Ranking


def allow():
    return True


def enable(proxy, retriever="terms"):
    return proxy.configure(
        enabled=True, retriever=retriever,
        expected_generation=proxy.settings()["generation"], request_id="enable",
    )


def put(proxy, operation="put", *, project="project-1", subject="launch date",
        value="Amber January", source="owner", **kwargs):
    return proxy.put(project, subject=subject, value=value, source=source,
                     reason="Synthetic fixture", request_id=operation, **kwargs)


def search(proxy, query="launch", project="project-1", **kwargs):
    return asyncio.run(proxy.search(project, query, allowed=allow, **kwargs))


def transfer(proxy, store, operation="transfer"):
    return proxy.transfer(store, expected_generation=proxy.settings()["generation"],
                          request_id=operation)


def test_starts_disabled_and_requires_caller_authority(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    assert proxy.settings()["enabled"] is False
    entry = put(proxy)
    assert entry["status"] == "ok"
    assert search(proxy) == {"status": "disabled"}
    assert proxy.get("project-1", entry["id"], allowed=allow) == {"status": "disabled"}
    assert enable(proxy)["status"] == "ok"
    assert asyncio.run(proxy.search("project-1", "launch", allowed=lambda: False)) == {
        "status": "denied",
    }
    assert proxy.get("project-2", entry["id"], allowed=allow) == {"status": "missing"}
    assert proxy.get(None, entry["id"], allowed=allow) == {"status": "missing"}
    assert search(proxy, project="project-2")["records"] == []
    assert put(proxy, "global", project=None, value="Synthetic global")["status"] == "ok"
    assert search(proxy)["records"][0]["value"] == "Amber January"
    assert search(proxy, project=None)["records"][0]["value"] == "Synthetic global"


def test_model_grant_does_not_read_another_scope_or_survive_generation_change(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    first = put(proxy, "project-one")
    other = put(proxy, "project-two", project="project-2")
    assert enable(proxy)["status"] == "ok"
    grant = "a" * 64
    setting = proxy.settings()
    assert proxy.settings(project="project-1", grant=grant)["enabled"] is False
    response = proxy.configure(project="project-1", enabled=True, grant=grant,
                               expected_generation=setting["generation"], request_id="scoped-model-grant")
    assert response["status"] == "ok"
    access = response["generation"], grant
    assert proxy.settings(project="project-1", grant=grant)["enabled"] is True
    assert proxy.settings(project="project-2", grant=grant)["enabled"] is False
    assert proxy.get("project-1", first["id"], allowed=allow, access=access)["status"] == "ok"
    assert proxy.get("project-2", other["id"], allowed=allow, access=access) == {"status": "stale"}
    assert search(proxy, project="project-2", access=access) == {"status": "stale"}
    view = search(proxy, access=access)
    assert proxy.valid(view["snapshot"], allowed=allow, project="project-1", access=access)
    assert not proxy.valid(view["snapshot"], allowed=allow, project="project-2", access=access)
    assert transfer(proxy, "sqlite")["status"] == "ok"
    assert search(proxy, access=access) == {"status": "stale"}
    assert proxy.settings(project="project-1", grant=grant)["enabled"] is True


@pytest.mark.parametrize("store,retriever", list(itertools.product(("json", "sqlite"), ("terms", "cosine"))))
def test_exact_revisions_idempotency_scope_and_conflict(tmp_path, store, retriever):
    proxy = KnowledgeProxy(tmp_path, "local")
    if store != "json":
        assert transfer(proxy, store)["status"] == "ok"
    assert enable(proxy, retriever)["status"] == "ok"
    initial = put(proxy, value={"date": "January", "city": "Amber"})
    assert search(proxy)["records"][0]["value"] == {"date": "January", "city": "Amber"}
    proxy = KnowledgeProxy(tmp_path, "local")
    assert put(proxy, value={"city": "Amber", "date": "January"}) == initial
    assert put(proxy, value="Other spelling") == {"status": "conflict"}
    assert put(proxy, "foreign", project="project-2", record_id=initial["id"],
               expected_revision=initial["revision"]) == {"status": "missing"}
    assert put(proxy, "guess", source="agent", value="July")["status"] == "ok"
    assert [r["id"] for r in search(proxy)["records"]] == [initial["id"]]
    duplicate = put(proxy, "duplicate", value={"date": "January", "city": "Amber"})
    assert duplicate["status"] == "ok"
    assert len(search(proxy)["records"]) == 1
    disagreement = put(proxy, "different", value={"date": "February"})
    found = search(proxy)
    assert found["records"] == [] and found["conflicts"] == ["launch date"]
    assert proxy.get("project-1", initial["id"], allowed=allow) == {"status": "conflict"}
    for operation, record in (("remove-different", disagreement), ("remove-duplicate", duplicate)):
        proxy.delete("project-1", record["id"], expected_revision=record["revision"],
                     request_id=operation)
    assert put(proxy, "unconfirmed", source="agent", record_id=initial["id"],
               expected_revision=initial["revision"]) == {"status": "denied"}
    original_snapshot = search(proxy)["snapshot"]
    update = put(proxy, "corrected", record_id=initial["id"],
                 expected_revision=initial["revision"], value="March")
    assert update == {"status": "ok", "id": initial["id"], "revision": 2}
    assert put(proxy, "stale", record_id=initial["id"],
               expected_revision=initial["revision"]) == {"status": "stale"}
    assert not proxy.valid(original_snapshot, allowed=allow)
    assert proxy.get("project-1", initial["id"], allowed=allow)["record"]["value"] == "March"


def test_effective_expiry_and_successor_do_not_restore_previous_value(tmp_path):
    now = [100]
    proxy = KnowledgeProxy(tmp_path, "local", clock=lambda: now[0])
    enable(proxy)
    old = put(proxy, subject="launch date", value="Old")
    future = put(proxy, "future", subject="launch budget", value={"units": 12},
                 effective_at=110, expires_at=120)
    pinned = search(proxy)["snapshot"]
    assert [r["id"] for r in search(proxy)["records"]] == [old["id"]]
    now[0] = 110
    assert not proxy.valid(pinned, allowed=allow)
    assert {r["id"] for r in search(proxy)["records"]} == {old["id"], future["id"]}
    replacement = put(proxy, "successor", value="Replacement",
                      supersedes=old["id"], supersedes_revision=old["revision"],
                      expires_at=120)
    assert proxy.get("project-1", old["id"], allowed=allow) == {"status": "missing"}
    assert proxy.get("project-1", replacement["id"], allowed=allow)["record"]["supersedes"] == old["id"]
    now[0] = 120
    assert search(proxy)["records"] == []
    assert not proxy.view("project-1")["records"][0]["effective"]


def test_round_trip_transfer_restarts_and_does_not_resurrect(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    gone = put(proxy, "first", subject="launch old", value="erased synthetic content")
    live = put(proxy, "second", subject="launch new", value="safe content")
    initial_generation = proxy.settings()["generation"]
    moved = proxy.transfer("sqlite", expected_generation=initial_generation, request_id="move")
    assert moved["status"] == "ok"
    proxy = KnowledgeProxy(tmp_path, "local")
    assert proxy.transfer("sqlite", expected_generation=initial_generation, request_id="move") == moved
    db = tmp_path / "local" / "knowledge" / "records.sqlite3"
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    removed = proxy.delete("project-1", gone["id"], expected_revision=gone["revision"],
                           request_id="remove")
    assert removed["status"] == "ok"
    assert b"erased synthetic content" not in db.read_bytes()
    assert transfer(proxy, "json", "return")["status"] == "ok"
    proxy = KnowledgeProxy(tmp_path, "local")
    assert proxy.delete("project-1", gone["id"], expected_revision=gone["revision"],
                        request_id="remove") == removed
    assert proxy.get("project-1", gone["id"], allowed=allow) == {"status": "missing"}
    assert [r["id"] for r in search(proxy)["records"]] == [live["id"]]
    assert put(proxy, "revive", record_id=gone["id"], expected_revision=2) == {"status": "missing"}
    assert not db.exists()
    assert all(b"erased synthetic content" not in p.read_bytes()
               for p in (db.parent).iterdir() if p.is_file())


def test_stale_primary_file_cannot_restore_an_erased_record(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    record = put(proxy)
    data = proxy.folder / "records.json"
    prior = data.read_bytes()
    proxy.delete("project-1", record["id"], expected_revision=record["revision"],
                 request_id="erase")
    data.write_bytes(prior)
    restarted = KnowledgeProxy(tmp_path, "local")
    assert restarted.get("project-1", record["id"], allowed=allow) == {"status": "blocked"}


def test_copying_knowledge_files_into_a_different_installation_is_blocked(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    put(proxy)
    copied = KnowledgeProxy(tmp_path, "other")
    shutil.copytree(proxy.folder, copied.folder)
    assert search(copied) == {"status": "blocked"}


def test_linked_primary_and_replayed_enabled_settings_are_blocked(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    record = put(proxy)
    data = proxy.folder / "records.json"
    external = tmp_path / "synthetic-copy.json"
    original = data.read_bytes()
    data.rename(external)
    os.link(external, data)
    assert proxy.get("project-1", record["id"], allowed=allow) == {"status": "blocked"}
    assert external.read_bytes() == original
    data.unlink()
    external.rename(data)
    settings = proxy.manifest_path.read_bytes()
    proxy.configure(enabled=False, expected_generation=proxy.settings()["generation"],
                    request_id="disable")
    proxy.manifest_path.write_bytes(settings)
    assert search(KnowledgeProxy(tmp_path, "local")) == {"status": "blocked"}


@pytest.mark.parametrize("stage", ["before_promotion", "after_promotion"])
def test_transfer_recovers_an_interrupted_copy(tmp_path, monkeypatch, stage):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    record = put(proxy)
    generation = proxy.settings()["generation"]

    def interrupt(operation):
        def interrupted(*args):
            operation(*args)
            raise OSError("Synthetic interruption")
        return interrupted

    if stage == "before_promotion":
        target = proxy.stores["sqlite"]
        monkeypatch.setattr(target, "write", interrupt(target.write))
    else:
        origin = proxy.stores["json"]
        monkeypatch.setattr(origin, "clear", interrupt(origin.clear))
    assert proxy.transfer("sqlite", expected_generation=generation,
                          request_id="move") == {"status": "blocked"}
    restarted = KnowledgeProxy(tmp_path, "local")
    outcome = restarted.transfer("sqlite", expected_generation=generation, request_id="move")
    assert outcome["status"] == "ok"
    assert restarted.settings()["store"] == "sqlite"
    assert restarted.get("project-1", record["id"], allowed=allow)["record"]["value"] == "Amber January"
    assert not (proxy.folder / "records.json").exists()


@pytest.mark.parametrize("adapter", ["json", "sqlite"])
def test_receipt_survives_lost_ack_and_stale_scope_snapshot_cannot_write(tmp_path, monkeypatch, adapter):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    if adapter == "sqlite":
        assert transfer(proxy, adapter)["status"] == "ok"
    sentinel = "PRIVATE_SYNTHETIC_KNOWLEDGE_ERASURE"
    original = put(proxy, value=sentinel)
    snapshot = proxy.view("project-2")["snapshot"]
    store = proxy.stores[adapter]
    save = store.write

    def lose_ack(image):
        save(image)
        raise OSError("Synthetic interruption after commit")

    monkeypatch.setattr(store, "write", lose_ack)
    assert proxy.delete("project-1", original["id"], expected_revision=original["revision"],
                        request_id="erase") == {"status": "blocked"}
    restarted = KnowledgeProxy(tmp_path, "local")
    assert restarted.delete("project-1", original["id"], expected_revision=original["revision"],
                            request_id="erase")["status"] == "ok"
    assert put(restarted, "dependent", project="project-2",
               expected_snapshot=snapshot) == {"status": "stale"}
    assert put(restarted, value=sentinel) == {"status": "stale"}
    assert all(sentinel.encode("ascii") not in path.read_bytes()
               for path in restarted.folder.iterdir() if path.is_file())


def test_concurrent_native_edit_checks_the_current_revision(tmp_path):
    proxy = KnowledgeProxy(tmp_path, "local")
    original = put(proxy)
    start = threading.Barrier(2)

    def edit(worker):
        local = KnowledgeProxy(tmp_path, "local")
        start.wait(timeout=2)
        return put(local, worker, value=worker, record_id=original["id"],
                   expected_revision=original["revision"])["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit, ("worker-one", "worker-two"))) == ["ok", "stale"]
    assert proxy.view("project-1")["records"][0]["revision"] == 2


def test_no_fallback_to_a_different_retriever_and_disable_remains_available(tmp_path):
    class AbsentAfterRestart:
        api_version = 1

        def rank(self, query, records, cancel, *, snapshot):
            raise OSError("Synthetic adapter failure")

    proxy = KnowledgeProxy(tmp_path, "local", retrievers={"transient": AbsentAfterRestart()})
    assert enable(proxy, "transient")["status"] == "ok"
    put(proxy)
    assert search(proxy) == {"status": "unavailable"}
    restarted = KnowledgeProxy(tmp_path, "local")
    assert search(restarted) == {"status": "incompatible"}
    state = restarted.settings()
    assert "transient" not in state["retrievers"]
    assert restarted.configure(enabled=False, expected_generation=state["generation"],
                               request_id="disable")["status"] == "ok"
    assert search(restarted) == {"status": "disabled"}


def test_search_deadline_includes_slow_storage(tmp_path, monkeypatch):
    proxy = KnowledgeProxy(tmp_path, "local")
    enable(proxy)
    put(proxy)
    store = proxy.stores["json"]
    read = store.read
    started, release, completed = threading.Event(), threading.Event(), threading.Event()

    def pause():
        started.set()
        try:
            release.wait(1)
            return read()
        finally:
            completed.set()

    monkeypatch.setattr(store, "read", pause)

    async def run():
        pending = asyncio.create_task(proxy.search("project-1", "launch", allowed=allow, timeout=0.1))
        try:
            assert await pending == {"status": "timeout"}
            assert started.is_set() and not completed.is_set()
        finally:
            release.set()
            assert await asyncio.to_thread(completed.wait, 1)

    asyncio.run(run())


def test_stale_index_is_rejected_and_never_uses_candidate_content(tmp_path):
    class StaleIndex:
        api_version = 1

        def rank(self, query, records, cancel, *, snapshot):
            return Ranking(snapshot, (Candidate(records[0].id, records[0].revision - 1, "old"),))

    proxy = KnowledgeProxy(tmp_path, "local", retrievers={"index": StaleIndex()})
    enable(proxy, "index")
    original = put(proxy)
    put(proxy, "corrected", record_id=original["id"], expected_revision=original["revision"])
    assert search(proxy) == {"status": "stale"}


def test_stale_index_cannot_report_a_false_empty_result(tmp_path):
    class StaleIndex:
        api_version = 1
        previous = None

        def rank(self, query, records, cancel, *, snapshot):
            if self.previous is None:
                self.previous = Ranking(snapshot, ())
            return self.previous

    ranker = StaleIndex()
    proxy = KnowledgeProxy(tmp_path, "local", retrievers={"index": ranker})
    enable(proxy, "index")
    # A cached empty result for a scope before a relevant record was added.
    assert search(proxy)["status"] == "ok"
    put(proxy)
    assert search(proxy) == {"status": "stale"}


def test_ranker_only_sees_admitted_scope_and_cannot_change_primary_values(tmp_path):
    class Capture:
        api_version = 1

        def rank(self, query, records, cancel, *, snapshot):
            assert query == "датчик"
            assert len(records) == 1 and records[0].scope == "project-1"
            record, = records
            record.value["код"] = "подмена"
            return Ranking(snapshot, (Candidate(record.id, record.revision, "match"),))

    proxy = KnowledgeProxy(tmp_path, "local", retrievers={"capture": Capture()})
    enable(proxy, "capture")
    put(proxy, subject="датчик", value={"код": "исходный"})
    put(proxy, "other", project="project-2", subject="датчик", value="чужой")
    put(proxy, "global", project=None, subject="датчик", value="общий")
    outcome = search(proxy, "датчик")
    assert outcome["status"] == "ok"
    assert outcome["records"][0]["value"] == {"код": "исходный"}


@pytest.mark.parametrize("change,status", [
    ("timeout", "timeout"), ("cancel", "cancelled"), ("revoke", "denied"),
    ("disable", "stale"), ("delete", "stale"),
])
def test_inflight_result_is_discarded(tmp_path, change, status):
    started, release = threading.Event(), threading.Event()
    allowed = [True]

    class Slow:
        api_version = 1

        def rank(self, query, records, cancel, *, snapshot):
            started.set()
            release.wait(2)
            return Ranking(snapshot, tuple(Candidate(row.id, row.revision, "match") for row in records))

    proxy = KnowledgeProxy(tmp_path, "local", retrievers={"slow": Slow()})
    enable(proxy, "slow")
    inserted = put(proxy)

    async def run():
        event = asyncio.Event()
        pending = asyncio.create_task(proxy.search(
            "project-1", "launch", allowed=lambda: allowed[0],
            timeout=0.1 if change == "timeout" else 1, cancel=event,
        ))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            if change == "timeout":
                assert await pending == {"status": status}
                return
            if change == "cancel":
                event.set()
            elif change == "revoke":
                allowed[0] = False
            elif change == "disable":
                proxy.configure(enabled=False, expected_generation=proxy.settings()["generation"],
                                request_id="disable")
                proxy.configure(enabled=True, expected_generation=proxy.settings()["generation"],
                                request_id="enable-again")
            elif change == "delete":
                proxy.delete("project-1", inserted["id"], expected_revision=inserted["revision"],
                             request_id="delete")
            if change != "cancel":
                release.set()
            assert await pending == {"status": status}
        finally:
            release.set()

    asyncio.run(run())


def test_blinded_four_way_synthetic_comparison(tmp_path):
    # Equal inputs and frozen expectations. The assessor sees arm labels and outputs only.
    cases = [
        ("night launch", {"fixture": "launch"}),
        ("valve design", {"fixture": "valve"}),
        ("unknown", None),
        ("forgotten", None),
    ]
    combinations = list(itertools.product(("json", "sqlite"), ("terms", "cosine")))
    random.Random(27).shuffle(combinations)
    blinded = {}
    for arm, (store, retriever) in enumerate(combinations, 1):
        proxy = KnowledgeProxy(tmp_path / str(arm), "local")
        if store == "sqlite":
            transfer(proxy, store)
        enable(proxy, retriever)
        for subject in ("launch night", "valve design", "forgotten memory"):
            record = put(proxy, subject.replace(" ", "-"), subject=subject,
                         value={"fixture": subject.split()[0]})
        proxy.delete("project-1", record["id"], expected_revision=record["revision"],
                     request_id="forget")
        put(proxy, "other", project="project-2", subject="unknown", value="isolated")
        blinded[f"arm-{arm}"] = [
            [r["value"] for r in search(proxy, query, limit=1)["records"]] for query, _ in cases
        ]
    expected = [[value] if value else [] for _, value in cases]
    assert {label: sum(a == b for a, b in zip(output, expected))
            for label, output in blinded.items()} == dict.fromkeys(blinded, 4)
