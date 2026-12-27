from tests.initiative_lab.pilot import run_pilot


def test_pilot_executes_matched_protocols_with_independent_holdout():
    pilot = run_pilot()
    assert pilot["mode"] == "synthetic-python"
    assert set(pilot["experiments"]) == {"archive", "transfer", "research"}
    for experiment, arm_count in (("archive", 6), ("transfer", 4), ("research", 6)):
        trial = pilot["experiments"][experiment]
        assert trial["result"]["status"] == "complete"
        assert len(trial["result"]["scores"]) == arm_count
        assert trial["result"]["claim"] == "inconclusive"
        spec = trial["protocol"]
        primary = {case["family"] for case in spec["cases"] if case["phase"] == "primary"}
        holdout = {case["family"] for case in spec["cases"] if case["phase"] == "confirmation"}
        assert primary and holdout and primary.isdisjoint(holdout)
        assert len(trial["runs"]) == len(spec["cases"]) * arm_count * spec["repeats"]
        for row in trial["runs"]:
            assert row["cost"]["attempts"] == len(row["trace"])
            assert row["cost"]["seconds"] == sum(step["checks"] for step in row["trace"])
            assert row["cost"]["calls"] == row["cost"]["tokens"] == 0
            assert not row["card"]


def test_pilot_records_effects_counterexamples_and_negative_results():
    pilot = run_pilot()["experiments"]
    archive = pilot["archive"]["runs"]
    assert any(row["arm"] == "archive" and row["parent_reused"] for row in archive)
    assert any(row["arm"] == "exchange" and any(step["action"] == "learn" for step in row["trace"]) for row in archive)
    assert any(row["arm"] == "linear" and any(not step["passed"] for step in row["trace"]) for row in archive)
    assert any(row["arm"] == "instruction" and row["changed"] and not row["code_changed"] for row in archive)

    scores = pilot["transfer"]["result"]["scores"]
    assert scores["solver"]["metadata-total"] and not scores["none"]["metadata-total"]
    assert scores["developer"]["checkout-dedup"] and not scores["none"]["checkout-dedup"]
    assert scores["none"]["signed-credit"] and scores["both"]["signed-credit"]
    assert scores["none"]["literal-keys"] and not scores["solver"]["literal-keys"]
    assert not scores["both"]["hidden-order-counterexample"]

    research = pilot["research"]["result"]["research"]
    assert research["developer_team"]["counterexamples"] > 0
    assert research["developer_solo"]["citations_checked"] == research["developer_team"]["citations_checked"] > 0
    assert research["developer_planning"]["citations_checked"] == 0
    assert all(row["owner_interruptions"] == 0 for row in research.values())
