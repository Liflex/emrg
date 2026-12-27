from emrg.fork.variants import parents


def variant(name, quality, cost, resilience, **fields):
    return dict(id=name, topic="restore", revision=f"commit-{name}", base="current",
                check_suite="suite-1", checks={"restore": True, "cancel": True},
                isolated=True, allowed=True, quality=quality, cost=cost,
                resilience=resilience, **fields)


def test_diverse_parents_are_copy_only():
    candidates = [
        variant("quality", .95, 10, .8, permissions=["write"], history=["secret"]),
        variant("cheap", .8, 2, .8), variant("robust", .8, 10, 1),
        variant("dominated", .7, 11, .7), variant("rejected", 1, 0, 1, owner_decision="rejected"),
        variant("blocked", 1, 0, 1, excluded=True),
    ]
    choices = parents("restore", candidates)
    assert choices == parents("restore", list(reversed(candidates)))
    assert {choice["id"] for choice in choices} == {"quality", "cheap", "robust"}
    assert all(choice["copy_only"] and choice["recheck_required"] for choice in choices)
    assert all("permissions" not in choice and "history" not in choice for choice in choices)


def test_failed_checks_and_ambiguous_identity_exclude_parents():
    candidate = variant("a", .9, 1, .9)
    assert parents("restore", [candidate, candidate | {"owner_decision": "rejected"}]) == []
    assert parents("restore", [candidate | {"checks": {"required": 1}}]) == []
    assert parents("restore", [candidate | {"checks": {"required": False}}]) == []
    assert parents("restore", [candidate | {"allowed": False}]) == []


def test_active_base_and_foreign_topic_are_separate():
    candidate = variant("a", .9, 1, .9)
    assert parents("restore", [candidate | {"topic": "other"}, candidate | {"active": True}]) == []
