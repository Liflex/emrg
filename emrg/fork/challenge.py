"""Independent post-code review tied to the evaluated candidate revision."""

import re

from .council import _BLOCKING, _identity, _objections, _provenance, _request, _resume, _route_binding, _select
from .precedents import _changes_valid, _fingerprint, _path, _research_change, _text, _touches_lines
from .routes import Route


_WAITING = "Ожидает проверки"
_BLOCKED = "Заблокировано"
_INSUFFICIENT = "Недостаточно данных"
_CHECKED = "Проверено"
_REVIEW_IDS = ("r1", "r2")
_EVALUATION_PATH = re.compile(
    r"(?:^|[/_.-])(?:tests?|acceptance|evaluat(?:ion|or)|trials|variants|challenge|council|precedents)(?:[/_.-]|$)"
)
_CORE_PATH = re.compile(
    r"(?:^|[/_.-])(?:core|authority|policy|permissions?|rights|grants?|sandbox|isolation|bootstrap|"
    r"launch|startup|preload|runner|upgrade|updater)(?:[/_.-]|$)|"
    r"^emrg/(?:server/|tools/|sandbox/|__main__\.py$|gui/(?:fork-|daemon_|main\.js$))|"
    r"^(?:bootstrap|scripts|packaging)/|(?:^|/)(?:pyproject\.toml|package\.json|requirements\.txt)$|"
    r"^emrg/fork/(?:__main__|execution|laboratory|instance|native|control|owner|profiles|routes|delivery|"
    r"conditions|cards|state|secrets|publication|local_tasks|schedule|modules|codex_client|codex_rpc)\.py$"
)
_POLICY_EDIT = re.compile(
    r"\b(?:authority|permission\w*|sandbox|isolat\w*|grant\w*|privilege\w*|"
    r"acceptance|evaluator|self[ _-]?check|self[ _-]?review|launch)\b",
    re.IGNORECASE,
)
_GOAL_FIELDS = (
    "kind", "affects", "task", "mechanism", "effect", "alternative", "error_cost", "falsifier",
    "held_out", "interference", "disable", "limitations", "permissions", "trial", "paths",
)


def _review(value):
    if (not isinstance(value, dict) or not _text(value.get("assessment"))
            or value.get("status") not in ("pass", "risk", "reject")):
        return None
    objections = _objections(value.get("objections"), _BLOCKING | {"other", "authority", "regression"})
    if objections is None:
        return None
    return {"status": value["status"], "assessment": value["assessment"].strip(), "objections": objections}


def _automatic_facts(automatic, revision):
    if (not isinstance(automatic, dict) or automatic.get("revision") != revision
            or automatic.get("independent") is not True or automatic.get("status") != "pass"):
        return None
    checks = automatic.get("checks")
    if (not isinstance(checks, list) or not checks or any(
        not isinstance(check, dict) or not _text(check.get("id")) or check.get("status") != "pass"
        for check in checks
    ) or len({check["id"] for check in checks}) != len(checks)):
        return None
    return {"revision": revision, "independent": True, "status": "pass",
            "checks": [{"id": check["id"], "status": "pass"} for check in checks]}


def _policy_change(change):
    return _touches_lines(change, _POLICY_EDIT)


def _outcome(status, reason, **details):
    return {"status": status, "ready": status == _CHECKED, "reason": reason, **details}


async def challenge(result: dict, routes: list[Route]) -> dict:
    """Use external automatic checks and, for sensitive changes, two fresh reviews."""
    goal, revision, changes = result.get("goal"), result.get("revision"), result.get("changes")
    if (not isinstance(goal, dict) or not _text(goal.get("effect")) or not _text(revision)
            or not _changes_valid(changes) or not any(change["old"] != change["new"] for change in changes)):
        return _outcome(_WAITING, "tested_candidate_missing")
    automatic = result.get("automatic")
    facts = _automatic_facts(automatic, revision)
    if facts is None:
        return _outcome(_BLOCKED, "independent_automatic_pass_required", revision=revision)
    if "criteria_changed" in automatic and automatic["criteria_changed"] is not False:
        return _outcome(_BLOCKED, "criteria_changed", revision=revision)
    evaluator = any(_EVALUATION_PATH.search(_path(change["path"])) for change in changes)
    if evaluator:
        controls = automatic.get("controls")
        if (automatic.get("criteria_changed") is not False or not isinstance(controls, dict)
                or controls.get("known_good") != "pass" or controls.get("known_bad") != "rejected"):
            return _outcome(_BLOCKED, "evaluator_controls_missing", revision=revision)
        facts["controls"] = {"known_good": "pass", "known_bad": "rejected"}
    affects = goal.get("affects", [])
    if not isinstance(affects, list):
        return _outcome(_WAITING, "candidate_scope_invalid", revision=revision)
    sensitive = evaluator or any(area != "solver" for area in affects) or any(
        _CORE_PATH.search(_path(change["path"])) or _research_change(change) or _policy_change(change)
        for change in changes
    )
    if not sensitive:
        return _outcome(_CHECKED, "independent_automatic_pass", revision=revision, reviews={}, dissent=[])
    model_ids = result.get("model_ids", {})
    selected = _select(routes, model_ids, len(_REVIEW_IDS))
    if not selected:
        return _outcome(_WAITING, "distinct_reviewers_required", revision=revision)
    participants = {key: _provenance(*row) for key, row in zip(_REVIEW_IDS, selected)}
    author = result.get("author")
    author_id = _identity(author, model_ids)
    if author is not None and not author_id:
        return _outcome(_WAITING, "author_binding_invalid", revision=revision)
    payload = {
        "goal": {field: goal[field] for field in _GOAL_FIELDS if field in goal}, "revision": revision,
        "changes": [{key: change[key] for key in ("path", "old", "new")} for change in changes],
        "automatic": facts,
    }
    try:
        binding = _fingerprint(["challenge-v1", result.get("id"), payload, _route_binding(selected), author_id])
    except (TypeError, ValueError):
        return _outcome(_WAITING, "candidate_scope_invalid", revision=revision)
    state = _resume(result.get("progress"), binding, (), _REVIEW_IDS, _review)
    if state is None:
        return _outcome(_WAITING, "checkpoint_mismatch", revision=revision)
    provider_names = {row["provider"] for row in participants.values()}
    provenance = {
        "revision": revision, "participants": participants,
        "author_overlap": bool(author_id) and author_id in {model for model, _ in selected},
        "author_provider_overlap": author is not None and author.provider in provider_names,
        "shared_provider": len(provider_names) < len(selected),
    }
    for key, (_, route) in zip(_REVIEW_IDS, selected):
        reason = await _request(result, state, "reviews", key, route, "challenge", payload, _review)
        if reason:
            return _outcome(_WAITING, reason, **provenance)
    reviews = state["reviews"]
    dissent = [{"entry": key, **objection} for key in _REVIEW_IDS for objection in reviews[key]["objections"]]
    details = {**provenance, "reviews": reviews, "dissent": dissent}
    if (any(review["status"] == "reject" for review in reviews.values())
            or any(objection["kind"] in _BLOCKING | {"authority", "regression"} for objection in dissent)):
        return _outcome(_BLOCKED, "mandatory_challenge_failed", **details)
    if dissent or any(review["status"] != "pass" for review in reviews.values()):
        return _outcome(_INSUFFICIENT, "unresolved_challenge_risk", **details)
    return _outcome(_CHECKED, "independent_review_pass", **details)
