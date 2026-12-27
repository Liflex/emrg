"""Select checked, copy-only parents from externally maintained archive records."""

import math
from collections import Counter


_METRICS = ("quality", "cost", "resilience")


def _label(value):
    return isinstance(value, str) and bool(value.strip())


def _eligible(candidate):
    if not all(_label(candidate.get(key)) for key in ("id", "revision", "base", "check_suite")):
        return False
    checks = candidate.get("checks")
    if (candidate.get("isolated") is not True or candidate.get("allowed") is not True
            or candidate.get("active", False) is not False
            or candidate.get("excluded", False) is not False
            or candidate.get("owner_decision") not in (None, "pending", "deferred", "accepted")
            or not isinstance(checks, dict) or not checks
            or not all(_label(key) and passed is True for key, passed in checks.items())):
        return False
    for metric in _METRICS:
        value = candidate.get(metric)
        if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
            return False
        if value < 0 or (metric != "cost" and value > 1):
            return False
    return True


def _scores(candidate):
    return candidate["quality"], -candidate["cost"], candidate["resilience"]


def _dominates(left, right):
    pairs = list(zip(_scores(left), _scores(right), strict=True))
    return all(a >= b for a, b in pairs) and any(a > b for a, b in pairs)


def parents(topic: str, candidates: list[dict]) -> list[dict]:
    """Return distinct Pareto-optimal parents, favoring different strengths."""
    if not _label(topic):
        return []
    records = [row for row in candidates if isinstance(row, dict) and row.get("topic") == topic
               and _label(row.get("id"))]
    ids = Counter(row["id"] for row in records)
    revisions = Counter(row["revision"] for row in records if _label(row.get("revision")))
    eligible = [row for row in records if _eligible(row)
                and ids[row["id"]] == revisions[row["revision"]] == 1]
    frontier = [row for row in eligible if not any(_dominates(other, row) for other in eligible)]
    if not frontier:
        return []
    selection = {}
    for i, advantage in enumerate(_METRICS):
        winner = min(frontier, key=lambda row: (-_scores(row)[i], row["id"]))
        parent = selection.setdefault(winner["id"], {
            **{key: winner[key] for key in ("id", "revision", "base", "check_suite", *_METRICS)},
            "topic": topic, "advantages": [], "copy_only": True, "recheck_required": True,
        })
        parent["advantages"].append(advantage)
    return list(selection.values())
