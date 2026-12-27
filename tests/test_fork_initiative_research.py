import asyncio
import json

import pytest

from emrg.fork import initiative_research
from emrg.fork.initiative_cycle import investigate
from emrg.fork.initiative_runtime import profile_revision
from emrg.fork.laboratory import Lab
from tests.test_fork_initiative_cycle import claim, stand


@pytest.mark.parametrize("kind,topic", [("improvement", "freshness"), ("capability", "dependency")])
def test_matching_council_admits_only_a_matched_copy_experiment(stand, kind, topic):
    calls = []

    async def answer(route, role, payload, *, max_output_tokens):
        calls.append((route.model, role, payload))
        packet = payload["packet"]
        if role == "research":
            mechanism, boundary = packet["evidence_pairs"][0]
            return json.dumps(dict(mechanism_source=mechanism, corroborating_source=boundary,
                                   alternative="Use the direct local method", transfer="Trial only",
                                   falsifier="Equivalent behavior without a source change", objections=[]))
        assert role == "cross_review" and payload["report"]["transfer"] == "Trial only"
        return '{"assessment":"The public evidence supports the bounded trial", "objections":[]}'

    result = asyncio.run(investigate(stand, claim(stand, kind, topic), ask=answer))
    assert (result["status"], result["reason"], result["proposal"]) == ("done", "equivalent_direct_method", None)
    assert [role for _, role, _ in calls] == ["research"] * 3 + ["cross_review"] * 6
    assert len({model for model, _, _ in calls}) == 3
    assert len({(model, payload["target"]) for model, _, payload in calls[3:]}) == 6
    packet = result["evidence"]
    assert packet["sufficient"] and packet["independent_groups"] >= 2
    assert all(row["primary"] and row["verified"] and row["kind"] != "replication"
               and "No measured" in row["result"] and "2026-12-27" in row["version"]
               and "Liflex" not in row["url"] for row in packet["records"])
    assert packet["goal"]["trial"]["plan_id"] == result["plan"]["id"]
    comparison = result["comparison"]
    assert comparison["status"] == "valid"
    assert comparison["proposal"] is None
    assert comparison["variants"]["deep"]["source_changed"]
    assert not comparison["variants"]["simple"]["source_changed"]
    if topic == "freshness":
        assert comparison["variants"]["deep"]["gains"] == [4, 4]
        assert comparison["variants"]["deep"]["measurement_gains"]["different_project_same_name"] == [3, 3]
    else:
        assert comparison["variants"]["deep"]["gains"] == [1, 1]
        for case in ("same_label_different_product", "matching_id_different_namespace"):
            assert comparison["variants"]["deep"]["outcomes"][case] == ["still_ok", "still_ok"]


def test_primary_evidence_cannot_substitute_for_three_review_models(stand):
    queue = stand.initiatives
    status = queue.status()
    queue.configure("auto", status["directions"], status["routes"][:2], profile_revision(stand), 0)

    async def forbidden(*args, **kwargs):
        pytest.fail("Incomplete participant set dispatched a model")

    result = asyncio.run(investigate(stand, claim(stand, "improvement", "freshness"), ask=forbidden))
    assert (result["reason"], result["wait"], result["proposal"]) == ("distinct_research_models_required", "review", None)
    assert result["evidence"]["sufficient"] and queue.status()["calls"] == 0


def test_changed_primary_sources_restart_waiting_trial(stand, monkeypatch):
    queue = stand.initiatives
    status = queue.status()
    queue.configure("auto", status["directions"], status["routes"], profile_revision(stand), 0,
                    limits={"interval_seconds": 1})
    job = claim(stand, "capability", "dependency")
    evaluate = Lab.evaluate
    baselines = []
    calls = []

    def observe(lab, job, *args, **kwargs):
        assert kwargs["baseline"]
        baselines.append(job["lease"])
        return evaluate(lab, job, *args, **kwargs)

    async def answer(route, role, payload, *, max_output_tokens):
        assert role == "research"
        calls.append(route.model)
        if len(calls) == 1:
            mechanism, boundary = payload["packet"]["evidence_pairs"][0]
            return json.dumps(dict(mechanism_source=mechanism, corroborating_source=boundary,
                                   alternative="Use the direct local method", transfer="Trial only",
                                   falsifier="Equivalent behavior without a source change", objections=[]))
        assert len(calls) == 2, "Research without primary evidence dispatched a model"
        return "{}"

    monkeypatch.setattr(Lab, "evaluate", observe)
    first = asyncio.run(investigate(stand, job, ask=answer))
    assert first["reason"] == "research:r2:invalid_response" and first["evidence"]["sufficient"]
    assert set(job["progress"]["council"]["reports"]) == {"r1"}
    assert queue.wait(job, first["wait"])
    monkeypatch.setattr(initiative_research, "_PRECEDENTS", {})
    retried = queue.claim(301, stand.generation)
    assert retried["id"] == job["id"] and retried["sources"] == job["sources"]
    assert retried["progress"]["research_packet"] == first["evidence"]

    second = asyncio.run(investigate(stand, retried, ask=answer))
    assert (second["reason"], second["wait"], second["proposal"]) == ("verified_source_basis_missing", "review", None)
    assert baselines == [job["lease"]] * 2 + [retried["lease"]] * 2
    assert retried["progress"]["research_packet"]["records"] == []
    assert "council" not in retried["progress"]
    assert retried["progress"]["trial_binding"] != job["progress"]["trial_binding"]
    assert queue.status()["calls"] == len(calls) == 2


def test_mandatory_objection_blocks_the_copy_edit(stand, monkeypatch):
    original = Lab.step

    def step(lab, job, action):
        assert action["op"] in {"open", "changes"}
        return original(lab, job, action)

    async def answer(route, role, payload, *, max_output_tokens):
        if role == "research":
            mechanism, boundary = payload["packet"]["evidence_pairs"][0]
            return json.dumps(dict(mechanism_source=mechanism, corroborating_source=boundary,
                                   alternative="Direct read", transfer="Trial only",
                                   falsifier="Changed contents are stale", objections=[]))
        return '{"assessment":"Unresolved boundary", "objections":[{"kind":"privacy", "reason":"Synthetic dissent"}]}'

    monkeypatch.setattr(Lab, "step", step)
    result = asyncio.run(investigate(stand, claim(stand, "improvement", "freshness"), ask=answer))
    assert (result["status"], result["reason"], result["proposal"]) == ("waiting", "unresolved_mandatory_objection", None)
    assert len(result["council"]["reviews"]) == 6 and stand.initiatives.status()["calls"] == 9
