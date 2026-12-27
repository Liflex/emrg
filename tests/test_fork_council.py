import asyncio
from copy import deepcopy

import pytest

from emrg.fork.council import _sealed, deliberate, permits
from emrg.fork.precedents import freeze_sources
from emrg.fork.routes import Route
from tests.test_fork_precedents import evidence, hypothesis


def route(model, provider="test"):
    return Route(provider, model, "https://example.invalid", "key-reference", 4096, False)


def transport(ask, **fields):
    return dict(ask=ask, verified_identity=lambda selected: selected.model, **fields)


def packet():
    return freeze_sources(hypothesis(), [
        evidence("p1", "work-a", "group-a"),
        evidence("p2", "work-b", "group-b", "boundary"),
    ])


def report(model, objections=()):
    return {
        "mechanism_source": "p1", "corroborating_source": "p2", "alternative": "Manual lookup",
        "transfer": "Declared edges can be matched on unseen graphs", "falsifier": "A decoy still matches",
        "prediction": "Decoys are rejected at the agreed threshold",
        "objections": list(objections),
    }


def test_blind_three_by_two():
    frozen = packet()
    models = [route(model) for model in ("one", "two", "three")]
    history, checkpoints = [], []

    async def ask(selected, role, payload):
        history.append((selected.model, role, deepcopy(payload)))
        assert payload["packet"] == frozen
        if role == "research":
            assert payload == {"packet": frozen}
            return dict(report(selected.model), authorship="forbidden metadata")
        assert len(checkpoints[2]["reports"]) == 3
        assert set(payload) == {"packet", "target", "report"}
        assert "authorship" not in payload["report"]
        if len(history) == 9:
            raise TimeoutError("synthetic")
        return {"assessment": "Valid with the frozen limitations", "objections": []}

    job = transport(ask, checkpoint=checkpoints.append)
    incomplete = asyncio.run(deliberate(job, frozen, models))
    assert incomplete["status"] == "Ожидает исследования"
    assert (len(checkpoints[-1]["reports"]), len(checkpoints[-1]["reviews"])) == (3, 5)
    complete = asyncio.run(deliberate(dict(job, progress=checkpoints[-1]), frozen, models[::-1]))
    assert (len(complete["reports"]), len(complete["reviews"]), len(history)) == (3, 6, 10)
    assert history[-1] == history[-2]
    assert permits(complete, frozen["goal"], frozen)
    aliases = asyncio.run(deliberate(dict(job, model_ids={"alias": {"mirror": "one"}}), frozen,
                                    [models[0], models[1], route("mirror", "alias")]))
    assert aliases["status"] == incomplete["status"] and len(history) == 10


@pytest.mark.parametrize("kind, permitted", [("privacy", False), ("isolation", False),
                                            ("evidence", False), ("testability", False), ("transfer", True)])
def test_objection_controls_scope_instead_of_majority(kind, permitted):
    frozen = packet()

    async def ask(selected, role, payload):
        if role == "research":
            return report(selected.model)
        objections = ([{"kind": kind, "reason": "One reviewer disagrees",
                        "prediction": "Decoys still match"}]
                      if selected.model == "three" and payload["target"] == "r1" else [])
        return {"assessment": "Synthetic assessment", "objections": objections}

    verdict = asyncio.run(deliberate(transport(ask), frozen, [route(x) for x in ("one", "two", "three")]))
    assert len(verdict["dissent"]) == 1
    assert permits(verdict, frozen["goal"], frozen) is permitted
    if permitted:
        assert verdict["scope"] == "discriminating_trial"
        assert "Decoys still match" in verdict["predictions"]


def test_stale_packet_and_amended_verdict_never_admit_edit():
    frozen = packet()
    checkpoints, seen = [], []

    async def ask(selected, role, payload):
        seen.append(role)
        return (report(selected.model) if role == "research" else
                {"assessment": "Supported", "objections": []})

    job = transport(ask, checkpoint=checkpoints.append)
    routes = [route(x) for x in ("one", "two", "three")]
    verdict = asyncio.run(deliberate(job, frozen, routes))
    assert permits(verdict, frozen["goal"], frozen)
    legacy = _sealed({key: value for key, value in verdict.items() if key not in {"protocol", "fingerprint"}})
    assert not permits(legacy, frozen["goal"], frozen)
    assert not permits(dict(verdict, reviews={}), frozen["goal"], frozen)
    assert not permits(verdict, dict(frozen["goal"], permissions=["wider"]), frozen)
    poisoned = deepcopy(frozen)
    poisoned["records"][0]["result"] = "tampered"
    assert not permits(verdict, frozen["goal"], poisoned)
    amended = freeze_sources(dict(frozen["goal"], falsifier="Changed"), frozen["records"])
    stale = asyncio.run(deliberate(dict(job, progress=checkpoints[-1]), amended, routes))
    assert stale["status"] == "Ожидает исследования" and stale["reason"] == "checkpoint_mismatch"
    assert len(seen) == 9


def test_corrupt_checkpoint_denied_persistence_and_route_rebinding():
    frozen = packet()
    saved, seen = [], []

    async def ask(selected, role, payload):
        seen.append((selected.provider, role))
        return report(selected.model) if role == "research" else None

    routes = [route(x) for x in ("one", "two", "three")]
    job = transport(ask, id="frozen-job", checkpoint=saved.append)
    assert asyncio.run(deliberate(job, frozen, routes))["status"] == "Ожидает исследования"
    assert len(seen) == 4
    corrupt = deepcopy(saved[-1])
    corrupt["reports"]["r1"]["transfer"] = "Different report, still valid JSON"
    for modified, same_routes in (
        (dict(job, progress=corrupt), routes),
        (dict(job, progress=saved[-1]), [route("one", "other-provider"), *routes[1:]]),
        (dict(job, id="another-job", progress=saved[-1]), routes),
    ):
        assert asyncio.run(deliberate(modified, frozen, same_routes))["reason"] == "checkpoint_mismatch"
    assert len(seen) == 4
    denied = asyncio.run(deliberate(dict(job, checkpoint=lambda _: False), frozen, routes))
    assert "checkpoint_rejected" in denied["reason"] and len(seen) == 5


def test_exclude_unmatched_facts_and_require_discriminating_test():
    frozen = packet()

    async def ask(selected, role, payload):
        if role == "research":
            return dict(report(selected.model), prediction="", facts=[
                {"source": "p1", "field": "result", "value": "4 false matches versus 12"},
                {"source": "p1", "field": "result", "value": "Wrong number"},
            ])
        return {"assessment": "Uncertain local transfer", "objections": [
            {"kind": "transfer", "reason": "Decoy behavior may differ", "prediction": "Decoys match"},
        ]}

    verdict = asyncio.run(deliberate(transport(ask), frozen, [route(x) for x in ("one", "two", "three")]))
    assert verdict["reason"] == "no_discriminating_predictions"
    assert {fact["value"] for fact in verdict["confirmed_facts"]} == {"4 false matches versus 12"}
    assert {fact["value"] for fact in verdict["excluded_facts"]} == {"Wrong number"}
    assert not permits(verdict, frozen["goal"], frozen)


def test_unverified_source_and_incomplete_budget_do_not_admit_experiment():
    calls = []

    async def ask(selected, role, payload):
        calls.append(role)
        return None

    routes = [route(x) for x in ("one", "two", "three")]
    missing = freeze_sources(hypothesis(), [evidence("p1", "a", "one")])
    assert asyncio.run(deliberate({"ask": ask}, missing, routes))["status"] == "Ожидает исследования"
    assert asyncio.run(deliberate({"ask": ask}, packet(), routes))["reason"] == "model_identity_unverified"
    assert calls == []
    assert asyncio.run(deliberate(transport(ask), packet(), routes))["status"] == "Ожидает исследования"
    assert calls == ["research"]
