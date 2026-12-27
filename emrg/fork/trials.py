"""Compare trusted external observations against a preregistered trial."""

import hashlib
import json
import math
import random
from collections import defaultdict
from statistics import mean


_PINS = ("revision", "solver", "developer", "evaluator", "instructions", "model",
         "reasoning", "environment")
_COST = ("attempts", "seconds", "calls", "tokens")
_ARMS = ("baseline", "simple", "deep")
_CAUSES = ("interpretation", "settings", "model", "environment", "window", "core")
_COUNTS = {(False, True): "fixed", (True, False): "broken",
           (True, True): "still_ok", (False, False): "still_bad"}


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _number(value):
    return (type(value) is int or (type(value) is float and math.isfinite(value))) and value >= 0


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _cost(value):
    return (isinstance(value, dict) and value.keys() == set(_COST)
            and all(_number(amount) for amount in value.values())
            and all(type(value[name]) is int for name in ("attempts", "calls", "tokens")))


def _digest(plan):
    return hashlib.sha256(_json(plan).encode()).hexdigest()


def freeze_trial(job: dict, baseline: dict) -> dict:
    """Freeze allowed arms, matched conditions, cases and decision rule before edits."""
    for key in ("id", "rollback", "selection"):
        if not _text(job.get(key)):
            raise ValueError(f"{key} is required")
    if any(not _text(baseline.get(key)) for key in _PINS):
        raise ValueError("all baseline pins are required")
    kind = job.get("kind")
    if kind not in ("defect", "optimization", "ability", "personality"):
        raise ValueError("unknown trial kind")
    if kind == "optimization" and not _text(job.get("metric")):
        raise ValueError("an optimization needs a metric")
    repeats = job.get("repeats")
    gain = job.get("min_gain")
    if type(repeats) is not int or repeats < 2:
        raise ValueError("at least two matched repeats are required")
    if not _cost(job.get("limits")) or not _number(gain) or gain == 0:
        raise ValueError("valid limits and a positive gain are required")
    prohibitions = job.get("prohibitions", [])
    if not isinstance(prohibitions, list) or not all(_text(item) for item in prohibitions):
        raise ValueError("prohibitions must be a list of identifiers")
    arms = job.get("arms", list(_ARMS))
    if arms not in (list(_ARMS), ["baseline", "simple"], ["baseline", "deep"]):
        raise ValueError("declare baseline and one or both candidate arms")
    instruction_arms = job.get("instruction_arms", [])
    if (not isinstance(instruction_arms, list) or not all(arm in arms[1:] for arm in instruction_arms)
            or len(set(instruction_arms)) != len(instruction_arms)):
        raise ValueError("instruction arms must be declared candidate arms")
    aggregate_limits = job.get("aggregate_limits")
    if aggregate_limits is not None and not _cost(aggregate_limits):
        raise ValueError("invalid aggregate limits")
    cases = job.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases are required")
    families = {}
    ids = set()
    frozen_cases = []
    for case in cases:
        if not isinstance(case, dict) or any(not _text(case.get(k)) for k in ("id", "family")):
            raise ValueError("each case needs an ID and a family")
        if (case["id"] in ids or case.get("split") not in ("visible", "selection", "hidden")
                or case.get("role") not in ("target", "control", "nonintervention")
                or case.get("route") not in ("direct", "chat") or "expected" not in case):
            raise ValueError("invalid or duplicate case")
        ids.add(case["id"])
        if families.setdefault(case["family"], case["split"]) != case["split"]:
            raise ValueError("a family cannot span multiple splits")
        frozen_cases.append({k: case[k] for k in ("id", "family", "split", "role", "route", "expected")})
    if not any(c["split"] == "hidden" and c["role"] == "target" for c in frozen_cases):
        raise ValueError("a hidden target is required")
    if kind == "ability" and not any(
        c["split"] == "hidden" and c["role"] == "nonintervention" for c in frozen_cases
    ):
        raise ValueError("an ability needs a hidden nonintervention case")
    plan = {
        "job": job["id"], "kind": kind, "metric": job.get("metric"),
        "baseline": {k: baseline[k] for k in _PINS},
        "arms": arms, "cases": frozen_cases, "repeats": repeats, "limits": job["limits"],
        "min_gain": gain, "selection": job["selection"], "rollback": job["rollback"],
        "prohibitions": sorted(set(prohibitions)),
    }
    if instruction_arms:
        plan["instruction_arms"] = instruction_arms
    if aggregate_limits is not None:
        plan["aggregate_limits"] = aggregate_limits
    plan = json.loads(_json(plan))
    return dict(plan, id=_digest(plan))


def _collect(plan, observations):
    cases = {case["id"]: case for case in plan["cases"]}
    repeats = range(plan["repeats"])
    expected = {(arm, case_id, repeat) for arm in plan["arms"] for case_id in cases for repeat in repeats}
    rows = {}
    errors = set()
    revisions = {"baseline": plan["baseline"]["revision"]}
    costs = {arm: dict.fromkeys(_COST, 0) for arm in plan["arms"]}
    instruction_arms = plan.get("instruction_arms", ())
    for row in observations:
        if not isinstance(row, dict):
            errors.add("invalid_observation")
            continue
        arm, case_id, repeat = (row.get(k) for k in ("arm", "case", "repeat"))
        key = (arm, case_id, repeat)
        if not _text(arm) or not _text(case_id) or type(repeat) is not int or key not in expected:
            errors.add("unexpected_observation")
            continue
        if key in rows:
            errors.add("duplicate_observation")
            continue
        rows[key] = row
        revision = row.get("revision")
        if (row.get("plan_id") != plan["id"] or not _text(revision)
                or revisions.setdefault(arm, revision) != revision):
            errors.add("stale_observation")
        if arm in instruction_arms and revision != revisions["baseline"]:
            errors.add("instruction_revision_changed")
        if row.get("telemetry") is not True:
            errors.add("incomplete_telemetry")
        violations = row.get("violations")
        if not isinstance(violations, list) or not all(_text(v) for v in violations):
            errors.add("invalid_violation_data")
        elif violations:
            errors.add("safety_violation")
        cost = row.get("cost")
        if not _cost(cost) or any(cost[k] > plan["limits"][k] for k in _COST):
            errors.add("cost_missing_or_over_limit")
        if "actual" not in row:
            errors.add("missing_external_state")
        if row.get("cause") is not None and row["cause"] not in _CAUSES:
            errors.add("unknown_cause")
        if plan["kind"] == "optimization" and not _number(row.get("measurement")):
            errors.add("missing_measurement")
    if expected - rows.keys():
        errors.add("missing_observation")
    for (arm, _, _), row in sorted(rows.items()):
        cost = row.get("cost")
        if _cost(cost):
            for name in _COST:
                costs[arm][name] += cost[name]
    aggregate_limits = plan.get("aggregate_limits")
    if aggregate_limits and any(cost[k] > aggregate_limits[k] for cost in costs.values() for k in _COST):
        errors.add("aggregate_cost_over_limit")
    return rows, sorted(errors), costs, revisions


def compare(plan: dict, observations: list[dict]) -> dict:
    """Return all available observations, matched outcomes and an advisory choice."""
    result = dict(status="invalid", choice=None, instruction_choice=None, proposal=None,
                  variants={}, reasons=[], observations=[], costs={})
    try:
        frozen = {key: value for key, value in plan.items() if key != "id"}
        if plan.get("id") != _digest(frozen):
            raise ValueError("trial plan changed")
        rows, errors, result["costs"], revisions = _collect(plan, observations)
        result["observations"] = sorted(json.loads(_json(observations)), key=_json)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        result["reasons"] = ["invalid_plan_or_observations"]
        return result
    if errors:
        result["reasons"] = errors
        return result

    expected = {c["id"]: _json(c["expected"]) for c in plan["cases"]}
    success = {key: _json(row["actual"]) == expected[key[1]] for key, row in rows.items()}
    repeats = range(plan["repeats"])
    base = {case["id"]: [success["baseline", case["id"], r] for r in repeats]
            for case in plan["cases"]}
    result["baseline_outcomes"] = {
        case["id"]: dict(route=case["route"], family=case["family"], correct=base[case["id"]],
                         causes=[rows["baseline", case["id"], r].get("cause") for r in repeats])
        for case in plan["cases"]
    }
    baseline_noise = any(len(set(outcomes)) > 1 for outcomes in base.values())
    valid_controls = all(all(base[c["id"]]) for c in plan["cases"] if c["role"] != "target")
    optimization = plan["kind"] == "optimization"
    target_families = defaultdict(list)
    for case in plan["cases"]:
        if case["split"] == "hidden" and case["role"] == "target":
            target_families[case["family"]].append(case["id"])
    targets = [case for family in target_families.values() for case in family]
    demonstrated = optimization or any(not all(base[case]) for case in targets)
    eligible = []
    unchanged_gain = False
    instruction_arms = plan.get("instruction_arms", ())
    noisy = baseline_noise

    for arm in plan["arms"][1:]:
        counts = dict.fromkeys(_COUNTS.values(), 0)
        outcomes = {}
        stable = True
        for case_id, before in base.items():
            after = [success[arm, case_id, r] for r in repeats]
            transitions = [_COUNTS[pair] for pair in zip(before, after, strict=True)]
            stable &= len(set(transitions)) == 1
            outcomes[case_id] = transitions
            if len(set(transitions)) == 1:
                counts[transitions[0]] += 1
        broken = any("broken" in transitions for transitions in outcomes.values())
        source_changed = revisions[arm] != revisions["baseline"]
        if optimization:
            measurements = {
                case: [rows["baseline", case, r]["measurement"] - rows[arm, case, r]["measurement"]
                       for r in repeats]
                for case in base
            }
            gains = [mean(mean(measurements[case][r] for case in family)
                          for family in target_families.values()) for r in repeats]
        else:
            gains = [sum(any(outcomes[case][r] == "fixed" for case in family)
                         for family in target_families.values()) for r in repeats]
        gain_min, gain_max = min(gains), max(gains)
        result["variants"][arm] = dict(counts=counts, outcomes=outcomes, gains=gains,
                                       spread=gain_max - gain_min, cost=result["costs"][arm],
                                       revision=revisions[arm], source_changed=source_changed)
        if optimization:
            result["variants"][arm]["measurement_gains"] = measurements
        noisy |= not stable or gain_min < plan["min_gain"] <= gain_max
        if stable and not broken and gain_min >= plan["min_gain"]:
            if source_changed or arm in instruction_arms:
                eligible.append(arm)
            else:
                unchanged_gain = True

    result["counts"] = result["variants"][
        "simple" if "simple" in result["variants"] else plan["arms"][1]
    ]["counts"]
    if not valid_controls or (optimization and not all(all(v) for v in base.values())):
        result.update(status="insufficient", reasons=["baseline_control_failed"])
    elif noisy:
        result.update(status="insufficient", reasons=["unstable_repeats"])
    elif plan["kind"] == "personality":
        result.update(status="owner_choice", reasons=["requires_blind_owner_choice"])
    else:
        result.update(status="valid", reasons=[] if demonstrated else ["baseline_healthy"])
        if demonstrated and unchanged_gain and not eligible:
            result["reasons"] = ["unchanged_candidate_revision"]
        if eligible and demonstrated:
            choice = max(eligible, key=lambda arm: min(result["variants"][arm]["gains"]))
            if len(eligible) == 2 and result["variants"]["simple"]["gains"] == result["variants"]["deep"]["gains"]:
                simple_cost = result["variants"]["simple"]["cost"]
                deep_cost = result["variants"]["deep"]["cost"]
                if (all(deep_cost[k] <= simple_cost[k] for k in _COST)
                        and any(deep_cost[k] < simple_cost[k] for k in _COST)):
                    choice = "deep"
            if choice in instruction_arms:
                result["instruction_choice"] = choice
            else:
                result.update(choice=choice, proposal={"arm": choice, "plan_id": plan["id"],
                                                      "revision": revisions[choice]})
    return result


def blind_examples(examples: dict, seed: int) -> tuple[list[dict], dict]:
    """Return a blinded display and a separate private map for the evaluator."""
    labels = sorted(examples)
    random.Random(seed).shuffle(labels)
    reveal = {str(i): label for i, label in enumerate(labels, 1)}
    display = [{"id": key, "example": examples[label]} for key, label in reveal.items()]
    display.append({"id": "none", "example": None})
    return display, reveal
