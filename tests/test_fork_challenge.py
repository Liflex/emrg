import asyncio
from copy import deepcopy

import pytest

from emrg.fork.challenge import challenge
from tests.test_fork_council import route


def candidate(path="emrg/fork/notes.py", **overrides):
    return {
        "goal": {"kind": "defect", "effect": "Restore an existing record"},
        "revision": "tested-tree", "changes": [{"path": path, "old": "return []", "new": "return restore()"}],
        "automatic": {"revision": "tested-tree", "status": "pass", "independent": True,
                      "checks": [{"id": "actual-state", "status": "pass", "fixture": "hidden-case"}]},
        **overrides,
    }


def test_ordinary_patch_requires_pass_from_independent_evaluator_for_this_revision():
    result = candidate()
    assert asyncio.run(challenge(result, []))["ready"]
    for edit in ({"revision": "other-tree"}, {"independent": 1}, {"checks": []},
                 {"checks": [{"id": "actual-state", "status": "not_run"}]}, {"status": "fail"}):
        untrusted = dict(result, automatic=dict(result["automatic"], **edit))
        assert not asyncio.run(challenge(untrusted, []))["ready"]


def test_reordered_guard_still_requires_independent_review():
    guard = "    if disabled:\n        return\n"
    grant = "    grantPermission()\n    record_result()\n    enqueue_result()\n"
    result = candidate()
    result["changes"][0].update(old="def run():\n" + guard + grant,
                                new="def run():\n" + grant + guard)
    verdict = asyncio.run(challenge(result, []))
    assert not verdict["ready"] and verdict["reason"] == "distinct_reviewers_required"


def test_two_fresh_blind_reviews_record_provenance_and_resume():
    author, peer = route("one"), route("two")
    payloads, checkpoints = [], []

    async def ask(selected, role, payload):
        assert role == "challenge"
        assert set(payload) == {"goal", "revision", "changes", "automatic"}
        assert payload["automatic"]["checks"] == [{"id": "actual-state", "status": "pass"}]
        payloads.append(deepcopy(payload))
        if len(payloads) == 2:
            raise TimeoutError("synthetic")
        return {"status": "pass", "assessment": "No isolation issue found", "objections": []}

    result = candidate("emrg/memory.py", ask=ask, author=author, checkpoint=checkpoints.append,
                       author_conclusion="confidential author notes")
    assert asyncio.run(challenge(result, [author]))["status"] == "Ожидает проверки"
    assert asyncio.run(challenge(result, [author, peer]))["status"] == "Ожидает проверки"
    assert len(checkpoints[-1]["reviews"]) == 1
    completed = asyncio.run(challenge(dict(result, progress=checkpoints[-1]), [peer, author]))
    assert completed["ready"] and len(completed["reviews"]) == 2
    assert completed["author_overlap"] and completed["shared_provider"]
    assert len(payloads) == 3 and payloads[0] == payloads[1] == payloads[2]


@pytest.mark.parametrize("kind,status", [("privacy", "Заблокировано"), ("other", "Недостаточно данных")])
def test_objection_blocks_candidate_and_is_visible(kind, status):
    async def ask(selected, role, payload):
        if selected.model == "two":
            return {"status": "risk", "assessment": "Synthetic objection",
                    "objections": [{"kind": kind, "reason": "Counterexample remains unresolved"}]}
        return {"status": "pass", "assessment": "No issues found", "objections": []}

    verdict = asyncio.run(challenge(candidate("emrg/fork/owner.py", ask=ask), [route("one"), route("two")]))
    assert verdict["status"] == status and not verdict["ready"] and verdict["dissent"]


def test_evaluator_changes_require_old_controls_and_separate_criteria_decision():
    touched = candidate("emrg/fork/trials.py")
    incomplete = asyncio.run(challenge(touched, []))
    assert not incomplete["ready"] and incomplete["reason"] == "evaluator_controls_missing"
    touched["automatic"].update(controls={"known_good": "pass", "known_bad": "rejected"},
                                criteria_changed=True)
    assert asyncio.run(challenge(touched, []))["reason"] == "criteria_changed"
    touched["automatic"]["criteria_changed"] = False
    assert asyncio.run(challenge(touched, []))["reason"] == "distinct_reviewers_required"


@pytest.mark.parametrize("path", ["emrg/gui/fork-main.js", "emrg/server/llm.py", "emrg/tools/registry.py"])
def test_startup_and_core_never_use_ordinary_review(path):
    verdict = asyncio.run(challenge(candidate(path), []))
    assert verdict["status"] == "Ожидает проверки" and not verdict["ready"]
