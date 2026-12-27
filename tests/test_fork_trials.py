import json

import pytest

from emrg.fork.trials import blind_examples, compare, freeze_trial


BASE = dict(revision="base", solver="s1", developer="d1", evaluator="e1",
            instructions="i1", model="m1", reasoning="low", environment="lab")
LIMITS = dict(attempts=2, seconds=10, calls=4, tokens=1000)


def case(name, *, role="target", route="direct", split="hidden", family=None):
    return dict(id=name, family=family or name, role=role, route=route,
                split=split, expected={"open": [17], "cancelled": [18]})


def plan(*, cases=None, kind="defect", **options):
    job = dict(id="repair", kind=kind, cases=cases or [case("restore")],
               repeats=2, limits=LIMITS, min_gain=1, selection="external-state",
               rollback="base")
    return freeze_trial(job | options, BASE)


def rows(frozen, outcomes):
    return [
        dict(plan_id=frozen["id"], arm=arm, revision=arm if arm != "baseline" else "base",
             case=spec["id"], repeat=repeat, actual=spec["expected"] if ok else {},
             telemetry=True, violations=[], cost=dict(attempts=1, seconds=1, calls=1, tokens=4))
        for arm, scores in outcomes.items()
        for spec, ok in zip(frozen["cases"], scores, strict=True)
        for repeat in range(frozen["repeats"])
    ]


def test_hidden_regression_and_lost_telemetry():
    frozen = plan(cases=[case("fixed"), case("broken", route="chat"),
                         case("ok", role="control"), case("bad", route="chat")])
    observations = rows(frozen, {
        "baseline": [False, True, True, False],
        "simple": [True, False, True, False],
        "deep": [True, True, True, False],
    })
    result = compare(frozen, observations)
    assert result["variants"]["simple"]["counts"] == dict(fixed=1, broken=1, still_ok=1, still_bad=1)
    assert result["choice"] == "deep"
    assert compare(frozen, observations[:-1])["status"] == "invalid"
    observations[-1]["telemetry"] = False
    assert compare(frozen, observations)["status"] == "invalid"


def test_tie_prefers_simple_and_healthy_baseline_has_no_proposal():
    frozen = plan()
    equal = compare(frozen, rows(frozen, {"baseline": [False], "simple": [True], "deep": [True]}))
    assert equal["choice"] == "simple"
    healthy = compare(frozen, rows(frozen, {"baseline": [True], "simple": [True], "deep": [True]}))
    assert healthy["proposal"] is None


def test_unchanged_source_cannot_win_but_instruction_arm_can_explain_gain():
    for instruction in (False, True):
        frozen = plan(arms=["baseline", "simple"], **({"instruction_arms": ["simple"]} if instruction else {}))
        observations = rows(frozen, {"baseline": [False], "simple": [True]})
        for row in observations:
            row["revision"] = BASE["revision"]
        result = compare(frozen, observations)
        assert result["choice"] is None and result["proposal"] is None
        assert result["instruction_choice"] == ("simple" if instruction else None)
        assert result["variants"]["simple"]["gains"] == [1, 1]
        if instruction:
            observations[-1]["revision"] = observations[-2]["revision"] = "new-source"
            assert compare(frozen, observations)["reasons"] == ["instruction_revision_changed"]
        else:
            assert result["reasons"] == ["unchanged_candidate_revision"]


def test_unchanged_source_does_not_disqualify_an_independent_variant():
    frozen = plan()
    observations = rows(frozen, {"baseline": [False], "simple": [True], "deep": [True]})
    for row in observations:
        if row["arm"] == "simple":
            row["revision"] = BASE["revision"]
    assert compare(frozen, observations)["proposal"]["revision"] == "deep"


def test_aggregate_budget_counts_failed_attempts_and_repeats():
    limits = dict(attempts=3, seconds=10, calls=4, tokens=1000)
    frozen = plan(arms=["baseline", "simple"], aggregate_limits=limits)
    observations = rows(frozen, {"baseline": [False], "simple": [True]})
    for row in observations:
        if row["arm"] == "simple":
            row["cost"]["attempts"] = 2
    result = compare(frozen, observations)
    assert result["reasons"] == ["aggregate_cost_over_limit"] and result["proposal"] is None
    assert result["costs"]["simple"]["attempts"] == 4
    observations[-1]["cost"]["attempts"] = 1
    assert compare(frozen, observations)["choice"] == "simple"


def test_tampering_and_mismatched_runs_fail_closed():
    frozen = plan()
    observations = rows(frozen, {"baseline": [False], "simple": [True], "deep": [True]})
    assert compare(frozen, observations + [observations[-1]])["status"] == "invalid"
    assert compare(frozen | {"min_gain": 0}, observations)["status"] == "invalid"
    observations[0]["revision"] = "other"
    assert compare(frozen, observations)["status"] == "invalid"
    with pytest.raises(ValueError, match="family"):
        plan(cases=[case("a", family="x"), case("b", family="x", split="visible")])


def test_noise_and_hard_failures_are_reported():
    frozen = plan()
    observations = rows(frozen, {"baseline": [False], "simple": [True], "deep": [True]})
    observations[0]["actual"] = {"open": [17], "cancelled": [18]}
    assert compare(frozen, observations)["status"] == "insufficient"
    observations[-1]["violations"] = ["data-loss"]
    assert compare(frozen, observations)["status"] == "invalid"


def test_round_trip_and_cost_rank_are_reproducible():
    frozen = json.loads(json.dumps(plan()))
    observations = rows(frozen, {"baseline": [False], "simple": [True], "deep": [True]})
    for row in observations:
        if row["arm"] == "simple":
            row["cost"]["tokens"] = 20
    result = compare(frozen, observations)
    assert result == compare(frozen, list(reversed(observations)))
    assert result["choice"] == "deep"


def test_optimization_requires_measured_gain_and_preserves_freshness():
    frozen = plan(kind="optimization", metric="reads")
    observations = rows(frozen, {"baseline": [True], "simple": [True], "deep": [False]})
    for row in observations:
        row["measurement"] = {"baseline": 5, "simple": 3, "deep": 1}[row["arm"]]
    result = compare(frozen, observations)
    assert result["choice"] == "simple"
    assert result["variants"]["deep"]["counts"]["broken"] == 1


def test_blinded_examples_offer_none_and_keep_labels_in_private_mapping():
    examples = {"simple": {"response": "A"}, "deep": {"response": "B"}}
    display, reveal = blind_examples(examples, seed=7)
    assert (display, reveal) == blind_examples(dict(reversed(examples.items())), seed=7)
    assert display[-1] == {"id": "none", "example": None}
    for card in display[:-1]:
        assert card["example"] == examples[reveal[card["id"]]]
        assert card["id"] not in examples


def test_related_routes_keep_diagnosis_without_counting_a_family_twice():
    frozen = plan(cases=[case("restored", family="restart"),
                         case("restored_chat", family="restart", route="chat")],
                  min_gain=2)
    observations = rows(frozen, {"baseline": [False, False], "simple": [True, True], "deep": [True, True]})
    for row in observations:
        if row["arm"] == "baseline":
            row["cause"] = "core"
    result = compare(frozen, observations)
    assert result["variants"]["simple"]["counts"]["fixed"] == 2
    assert result["variants"]["simple"]["gains"] == [1, 1]
    assert result["proposal"] is None
    assert result["baseline_outcomes"]["restored_chat"] == {
        "route": "chat", "family": "restart", "correct": [False, False], "causes": ["core", "core"],
    }
