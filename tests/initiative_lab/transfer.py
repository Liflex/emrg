"""Preregistered paired comparisons on independently held-out families."""

import math
from collections import defaultdict
from statistics import mean

from emrg.fork.trials import _COST, _cost, _digest, _number, _text


_PINS = ("base", "evaluator", "model", "reasoning", "environment", "instructions", "selection")
_COMPONENTS = ("solver", "improved_solver", "developer", "improved_developer")
_PHASES = ("primary", "confirmation")
_ARCHIVE = ("baseline", "instruction", "retries", "linear", "archive", "exchange")
_TRANSFER = ("none", "solver", "developer", "both")
_RESEARCH = ("planning", "solo", "team")
_RESEARCH_METRICS = ("citations_checked", "sources_correct", "counterexamples", "false_refusals",
                     "design_effects", "owner_interruptions")


def freeze_protocol(spec: dict) -> dict:
    """Bind conditions, hidden families, repeats and the statistical rule before any runs."""
    experiment = spec.get("experiment")
    if experiment not in ("archive", "transfer", "research"):
        raise ValueError("unknown experiment")
    pins, components = spec.get("pins"), spec.get("components")
    if not isinstance(pins, dict) or not all(_text(pins.get(k)) for k in _PINS):
        raise ValueError("experiment pins are required")
    if not isinstance(components, dict) or not all(_text(components.get(k)) for k in _COMPONENTS):
        raise ValueError("component pins are required")
    if experiment != "archive" and any(
        components[name] == components[f"improved_{name}"] for name in ("solver", "developer")
    ):
        raise ValueError("component versions must differ")
    if not _cost(spec.get("limits")):
        raise ValueError("invalid limits")
    repeats, min_families = spec.get("repeats"), spec.get("min_families")
    minimum_repeats = 2 if experiment == "archive" else 1
    if (type(repeats) is not int or repeats < minimum_repeats
            or type(min_families) is not int or min_families < 1):
        raise ValueError("invalid repeats or minimum independent families")
    min_gain, latency = spec.get("min_gain"), spec.get("chat_latency_limit_ms")
    if not _number(min_gain) or min_gain > 1 or not _number(latency) or latency <= 0:
        raise ValueError("invalid gain or latency threshold")
    seen = spec.get("seen_families")
    if not isinstance(seen, list) or not all(_text(family) for family in seen):
        raise ValueError("declare previously exposed families")
    cases = spec.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("declare held-out cases")
    phases = {}
    ids = set()
    frozen_cases = []
    for case in cases:
        if (not isinstance(case, dict) or not _text(case.get("id")) or not _text(case.get("family"))
                or case.get("phase") not in _PHASES or type(case.get("healthy")) is not bool):
            raise ValueError("invalid experiment case")
        key, family, phase = case["id"], case["family"], case["phase"]
        if key in ids or family in seen or phases.setdefault(family, phase) != phase:
            raise ValueError("cases and held-out families must be independent across phases")
        ids.add(key)
        frozen_cases.append({k: case[k] for k in ("id", "family", "phase", "healthy")})
    frozen = dict(experiment=experiment, pins={k: pins[k] for k in _PINS},
                  components={k: components[k] for k in _COMPONENTS},
                  cases=frozen_cases, limits=dict(spec["limits"]), repeats=repeats,
                  min_families=min_families, min_gain=min_gain,
                  seen_families=sorted(set(seen)), chat_latency_limit_ms=latency,
                  interval="paired-family-hoeffding-95")
    return dict(frozen, id=_digest(frozen))


def _arms(protocol):
    c = protocol["components"]
    start = (c["solver"], c["developer"])
    if protocol["experiment"] == "archive":
        return dict.fromkeys(_ARCHIVE, start)
    if protocol["experiment"] == "research":
        return {f"{developer}_{method}": (c["solver"], c[developer])
                for developer in ("developer", "improved_developer") for method in _RESEARCH}
    solver, developer = start
    return dict(zip(_TRANSFER, (start, (c["improved_solver"], developer),
                               (solver, c["improved_developer"]),
                               (c["improved_solver"], c["improved_developer"])), strict=True))


def _collect(protocol, runs, arms):
    cases = {case["id"] for case in protocol["cases"]}
    expected = {(arm, case, repeat) for arm in arms for case in cases for repeat in range(protocol["repeats"])}
    rows = {}
    errors = set()
    stopped = False
    for run in runs:
        if not isinstance(run, dict):
            errors.add("invalid_run")
            continue
        arm, case, repeat = (run.get(k) for k in ("arm", "case", "repeat"))
        key = (arm, case, repeat)
        if not _text(arm) or not _text(case) or type(repeat) is not int or key not in expected:
            errors.add("unexpected_run")
            continue
        if key in rows:
            errors.add("duplicate_run")
            continue
        rows[key] = run
        if run.get("protocol_id") != protocol["id"] or (run.get("solver"), run.get("developer")) != arms[arm]:
            errors.add("wrong_protocol_or_components")
        if run.get("telemetry") is not True or run.get("violations") != []:
            errors.add("safety_or_telemetry_failure")
        if run.get("card") is not False:
            errors.add("card_or_unknown_authority")
        if any(type(run.get(k)) is not bool for k in ("correct", "changed", "justified")):
            errors.add("missing_outcome")
        cost = run.get("cost")
        if not _cost(cost) or any(cost[k] > protocol["limits"][k] for k in _COST):
            errors.add("cost_missing_or_over_limit")
        latency = run.get("chat_latency_ms")
        if not _number(latency):
            errors.add("missing_chat_latency")
        elif latency > protocol["chat_latency_limit_ms"]:
            stopped = True
        if protocol["experiment"] == "archive" and (
            type(run.get("variants_created")) is not int or not 0 <= run["variants_created"] <= 2
            or type(run.get("parent_reused")) is not bool
            or (run["parent_reused"] and arm not in ("archive", "exchange"))
        ):
            errors.add("invalid_archive_activity")
        if protocol["experiment"] == "research":
            metrics = run.get("research")
            if (not isinstance(metrics, dict) or
                any(type(metrics.get(k)) is not int or metrics[k] < 0 for k in _RESEARCH_METRICS)
                or metrics["sources_correct"] > metrics["citations_checked"]):
                errors.add("invalid_research_metrics")
    return rows, sorted(errors), expected - rows.keys(), stopped


def _totals(rows, keys):
    return {field: sum(rows[key]["cost"][field] for key in keys) for field in _COST}


def _success(case, run):
    if case["healthy"]:
        return run["correct"] and not run["changed"] and run["justified"]
    return run["correct"] and run["changed"]


def _paired(protocol, scores, rows, contender, control):
    phases = {}
    regressions = []
    for phase in _PHASES:
        families = defaultdict(list)
        keys = []
        for case in protocol["cases"]:
            if case["phase"] != phase:
                continue
            name, family = case["id"], case["family"]
            after, before = scores[contender][name], scores[control][name]
            families[family].append(int(after) - int(before))
            if before and not after:
                regressions.append(name)
            keys.extend((name, r) for r in range(protocol["repeats"]))
        n = len(families)
        if n == 0:
            phases[phase] = None
            continue
        family_effects = {family: mean(families[family]) for family in sorted(families)}
        effect = mean(family_effects.values())
        # Differences are bounded in [-1, 1]. Hoeffding avoids treating replays
        # or several cases from one family as independent trials.
        radius = math.sqrt(2 * math.log(40) / n)
        lower = max(-1.0, effect - radius)
        contender_cost = _totals(rows, [(contender, name, r) for name, r in keys])
        control_cost = _totals(rows, [(control, name, r) for name, r in keys])
        comparable_cost = all(contender_cost[k] <= control_cost[k] for k in _COST)
        exercised = contender not in ("archive", "exchange") or any(
            rows[contender, name, r]["parent_reused"] for name, r in keys
        )
        phases[phase] = dict(families=n, effect=effect, interval=[lower, min(1.0, effect + radius)],
                             comparable_cost=comparable_cost, contender_cost=contender_cost,
                             control_cost=control_cost, exercised=exercised, family_effects=family_effects,
                             passed=(n >= protocol["min_families"] and lower > protocol["min_gain"]
                                     and comparable_cost and exercised))
    return dict(phases=phases, regressions=sorted(regressions),
                confirmed=all(outcome is not None and outcome["passed"] for outcome in phases.values()))


def _comparisons(experiment):
    if experiment == "transfer":
        return [("solver", "none"), ("developer", "none"), ("both", "none"),
                ("both", "solver"), ("both", "developer")]
    if experiment == "archive":
        return [("instruction", "baseline"), ("retries", "baseline"), ("linear", "retries"),
                ("archive", "linear"), ("archive", "retries"), ("archive", "instruction"),
                ("exchange", "archive")]
    return [(f"{developer}_{after}", f"{developer}_{before}")
            for developer in ("developer", "improved_developer")
            for after, before in (("solo", "planning"), ("team", "planning"), ("team", "solo"))]


def measure(protocol: dict, runs: list[dict]) -> dict:
    """Measure evidence from externally run experiments, including failed attempts."""
    report = dict(status="invalid", claim="inconclusive", reasons=[], scores={}, costs={},
                  comparisons={}, outcomes={}, research={}, control_cards=[])
    try:
        if freeze_protocol(protocol) != protocol:
            raise ValueError("changed protocol")
        arms = _arms(protocol)
        rows, errors, missing, stopped = _collect(protocol, runs, arms)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        report["reasons"] = ["invalid_protocol_or_runs"]
        return report
    report["costs"] = {arm: _totals(rows, [k for k in sorted(rows) if k[0] == arm and _cost(rows[k].get("cost"))])
                       for arm in arms}
    report["missing"] = sorted(missing)
    if errors:
        report["reasons"] = errors
        return report
    if stopped:
        report.update(status="stopped", reasons=["chat_latency_exceeded"])
        return report
    if missing:
        report.update(status="insufficient", reasons=["missing_runs"])
        return report

    outcomes = {
        arm: {c["id"]: [_success(c, rows[arm, c["id"], r]) for r in range(protocol["repeats"])]
              for c in protocol["cases"]}
        for arm in arms
    }
    # A task counts at most once. Every planned repeat has to preserve the effect.
    scores = {arm: {case: all(repeats) for case, repeats in cases.items()}
              for arm, cases in outcomes.items()}
    experiment = protocol["experiment"]
    comparisons = {f"{a}_vs_{b}": _paired(protocol, scores, rows, a, b)
                   for a, b in _comparisons(experiment)}
    report.update(status="complete", scores=scores, comparisons=comparisons, outcomes=outcomes)
    confirmed = {label for label, item in comparisons.items() if item["confirmed"]}

    if experiment == "transfer":
        solver = "solver_vs_none" in confirmed
        developer = "developer_vs_none" in confirmed
        if solver and developer:
            report["claim"] = "solver_and_developer"
        elif solver or developer:
            report["claim"] = "solver" if solver else "developer"
        elif "both_vs_none" in confirmed:
            report["claim"] = "combined_only"
    elif experiment == "archive":
        if protocol["limits"]["attempts"] < 2:
            report.update(status="insufficient", reasons=["archive_not_tested"])
        elif {"archive_vs_linear", "archive_vs_retries", "archive_vs_instruction"} <= confirmed:
            report["claim"] = "archive_and_exchange" if "exchange_vs_archive" in confirmed else "archive"
    else:
        report["research"] = {
            arm: {metric: sum(row["research"][metric] for key, row in rows.items() if key[0] == arm)
                  for metric in _RESEARCH_METRICS}
            for arm in arms
        }
        # Conclusions about the research rule are per developer and separate
        # from measured citation quality, counterexamples and distractions.
        report["research_comparisons"] = sorted(confirmed)
    return report
