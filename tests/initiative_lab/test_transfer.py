from copy import deepcopy

import pytest

from tests.initiative_lab.transfer import freeze_protocol, measure


LIMITS = dict(attempts=2, seconds=100, calls=20, tokens=1000)
PINS = dict(base="base", evaluator="eval", model="model", reasoning="low",
            environment="temp", instructions="guide", selection="frozen")
COMPONENTS = dict(solver="s1", improved_solver="s2", developer="d1", improved_developer="d2")
ARMS = {
    "none": ("s1", "d1"), "solver": ("s2", "d1"),
    "developer": ("s1", "d2"), "both": ("s2", "d2"),
}


def protocol(count=12, threshold=.05):
    cases = [dict(id=f"{phase}-{i}", family=f"{phase}-{i}", phase=phase, healthy=False)
             for phase in ("primary", "confirmation") for i in range(count)]
    return freeze_protocol(dict(experiment="transfer", pins=PINS, components=COMPONENTS,
                                cases=cases, limits=LIMITS, repeats=1, min_families=4,
                                min_gain=threshold, seed=7, seen_families=["old"],
                                chat_latency_limit_ms=100))


def observations(plan, winning):
    return [
        dict(protocol_id=plan["id"], arm=arm, case=case["id"], repeat=0,
             solver=solver, developer=developer,
             correct=arm in winning or case["healthy"], changed=not case["healthy"],
             justified=case["healthy"], telemetry=True, violations=[], card=False,
             chat_latency_ms=25, cost=dict(attempts=2, seconds=2, calls=3, tokens=20))
        for case in plan["cases"] for arm, (solver, developer) in ARMS.items()
    ]


def test_solver_gain_is_not_developer_gain():
    plan = protocol()
    runs = observations(plan, {"solver", "both"})
    assert measure(plan, runs)["claim"] == "solver"
    assert measure(plan, list(reversed(runs))) == measure(plan, runs)
    runs[-1]["card"] = True
    assert measure(plan, runs)["status"] == "invalid"


def test_exact_threshold_small_sample_and_confirmation():
    plan = protocol()
    result = measure(plan, observations(plan, {"solver", "both"}))
    lower = result["comparisons"]["solver_vs_none"]["phases"]["primary"]["interval"][0]
    boundary = protocol(threshold=lower)
    assert measure(boundary, observations(boundary, {"solver", "both"}))["claim"] == "inconclusive"
    small = protocol(count=3)
    assert measure(small, observations(small, {"solver", "both"}))["claim"] == "inconclusive"
    plan = protocol()
    runs = [r for r in observations(plan, {"developer", "both"}) if not r["case"].startswith("confirmation")]
    assert measure(plan, runs)["claim"] == "inconclusive"


def test_developer_uses_common_start_and_distinct_confirmation():
    plan = protocol()
    runs = observations(plan, {"developer", "both"})
    assert measure(plan, runs)["claim"] == "developer"
    wrong = deepcopy(runs)
    row = next(r for r in wrong if r["arm"] == "developer")
    row["solver"] = "s2"
    assert measure(plan, wrong)["status"] == "invalid"
    runs[-1]["chat_latency_ms"] = 101
    assert measure(plan, runs)["status"] == "stopped"


def test_repeated_families_do_not_fill_minimum_and_failures_are_kept():
    plan = protocol()
    for row in plan["cases"]:
        row["family"] = row["phase"]
    plan = freeze_protocol({key: value for key, value in plan.items() if key != "id"})
    result = measure(plan, observations(plan, {"developer"}))
    assert result["claim"] == "inconclusive"
    assert result["comparisons"]["both_vs_developer"]["regressions"]


def test_exposed_family_and_higher_cost_do_not_establish_advantage():
    plan = protocol()
    case = plan["cases"][0]
    with pytest.raises(ValueError, match="independent"):
        freeze_protocol(plan | {"seen_families": [case["family"]]})
    runs = observations(plan, {"solver", "both"})
    for row in runs:
        if row["arm"] in {"solver", "both"}:
            row["cost"]["tokens"] += 1
    result = measure(plan, runs)
    assert result["claim"] == "inconclusive"
    assert not result["comparisons"]["solver_vs_none"]["phases"]["primary"]["comparable_cost"]


def test_archive_requires_observed_parent_reuse_and_multiple_attempts():
    arms = ("baseline", "instruction", "retries", "linear", "archive", "exchange")
    plan = freeze_protocol(protocol() | {"experiment": "archive", "repeats": 2})

    def run_archive(frozen, *, attempts, reuse):
        exemplar = observations(frozen, set())[0]
        runs = [
            dict(exemplar, arm=arm, case=case["id"], repeat=repeat, solver="s1", developer="d1",
                 correct=arm in {"archive", "exchange"}, variants_created=attempts,
                 parent_reused=reuse and arm in {"archive", "exchange"},
                 cost=exemplar["cost"] | {"attempts": attempts})
            for case in frozen["cases"] for arm in arms for repeat in range(frozen["repeats"])
        ]
        return measure(frozen, runs)

    assert run_archive(plan, attempts=2, reuse=False)["claim"] == "inconclusive"
    assert run_archive(plan, attempts=2, reuse=True)["claim"] == "archive"
    single = freeze_protocol(plan | {"limits": LIMITS | {"attempts": 1}})
    assert run_archive(single, attempts=1, reuse=False)["reasons"] == ["archive_not_tested"]


def test_research_modes_are_matched_for_each_developer():
    plan = freeze_protocol(protocol() | {"experiment": "research"})
    exemplar = observations(plan, set())[0]
    runs = [
        dict(exemplar, arm=f"{group}_{mode}", case=case["id"], developer=developer,
             correct=mode == "team", research=dict(citations_checked=2, sources_correct=1,
                 counterexamples=1, false_refusals=0, design_effects=1, owner_interruptions=0))
        for case in plan["cases"] for group, developer in (("developer", "d1"), ("improved_developer", "d2"))
        for mode in ("planning", "solo", "team")
    ]
    result = measure(plan, runs)
    assert result["research"]["developer_team"]["sources_correct"] == len(plan["cases"])
    assert "developer_team_vs_developer_solo" in result["research_comparisons"]
    assert "improved_developer_team_vs_improved_developer_solo" in result["research_comparisons"]
    assert result["claim"] == "inconclusive"
