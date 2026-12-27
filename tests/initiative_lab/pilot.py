"""Run three local, deterministic experiments over synthetic numeric work orders."""

import argparse
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import json
from math import prod
from pathlib import Path
import re

from emrg.fork.variants import parents

from .transfer import _arms, freeze_protocol, measure


_NORMALIZED = "solver-integer-decoding-v2"
_DIAGNOSTIC = "developer-requirement-first-v2"
_COMPONENTS = dict(solver="solver-int-only-v1", improved_solver=_NORMALIZED,
                   developer="developer-fixed-probes-v1", improved_developer=_DIAGNOSTIC)
_PINS = dict(base="numeric-recipes-empty-v1", evaluator="exact-integer-oracle-v1",
             model="deterministic-python", reasoning="fixed", environment="in-process-synthetic",
             instructions="requirement-tags-v1", selection="public-score-then-shortest-recipe")
_INTEGER = re.compile(r"[+-]?[0-9]+")


@dataclass(frozen=True)
class Task:
    name: str
    reducer: str
    requirement: str
    public: tuple
    held_out: tuple
    healthy: bool = False


def _task(name, reducer, requirement, public, held_out, *, healthy=False):
    return Task(name, reducer, requirement, (public,), (held_out,), healthy)


# Each phase uses different tasks and each task has an external state oracle.
# No archive calibration or research source is one of these families.
_TASKS = {
    "archive": {
        "primary": (
            _task("meter-replay", "sum", "unique", ((2, 2, 3), 5), ((6, 8, 6), 14)),
            _task("queue-earliest", "first", "ordered", ((8, 1, 4), 1), ((7, 4, 2), 2)),
            _task("counter-decreases", "count", "positive", ((-1, 0, 3), 1), ((8, -9, 0, 2), 2)),
            _task("spread-ok", "spread", "raw", ((4, 5, 1), 4), ((8, 9, 0), 9), healthy=True),
            _task("partial-window", "product", "drop_last", ((4, 2, 3), 8), ((2, 5, 6), 10)),
        ),
        "confirmation": (
            _task("distinct-dependency-count", "count", "unique", ((3, 5, 3), 2), ((9, 9, 1, 9), 2)),
            _task("largest-window-last", "last", "ordered", ((8, 4, 1), 8), ((6, 7, 2), 7)),
            _task("positive-throughput", "sum", "positive", ((1, -8, 3), 4), ((0, 9, -4, 2), 11)),
            _task("credit-ledger-ok", "sum", "raw", ((4, -5, 0), -1), ((0, -6, 3), -3), healthy=True),
            _task("ignore-placeholder", "product", "nonzero", ((3, 0, 2), 6), ((0, 2, 3, 4), 24)),
        ),
    },
    "transfer": {
        "primary": (
            _task("checkout-dedup", "sum", "unique", ((4, 4, 3), 7), ((7, 2, 7), 9)),
            _task("metadata-total", "sum", "numeric", ((3, "08"), 11), (("12", -1, "-4"), 7)),
            _task("inactive-slots", "count", "nonzero", ((0, 1, -1), 2), ((0, 0, 4, -2), 2)),
            _task("transaction-distance", "distance", "absolute", ((-1, 2, 3), 2), ((-1, -2, 3), 2)),
            _task("signed-credit", "sum", "raw", ((-4, 7), 3), ((3, -9, 0), -6), healthy=True),
            _task("partial-acknowledgement", "last", "drop_last", ((2, 9, 4), 9), ((7, 5, 1), 5)),
        ),
        "confirmation": (
            _task("unique-retry-count", "count", "unique", ((4, 5, 4), 2), ((2, 8, 2, 8, 2), 2)),
            _task("bulk-reservation-max", "max", "numeric", ((1, "7", -1), 7), (("-4", 3, "12"), 12)),
            _task("nonzero-product", "product", "nonzero", ((0, -2, 3), -6), ((3, 0, 4, 2), 24)),
            _task("reservation-magnitudes", "max", "absolute", ((-8, 4), 8), ((3, -9, 2), 9)),
            _task("literal-keys", "first", "raw", (("01", 3, 2), 3), (("02", 4, 5), 4), healthy=True),
            _task("hidden-order-counterexample", "first", "ordered", ((1, 2, 5), 1), ((4, 2, 8), 2)),
        ),
    },
    "research": {
        "primary": (
            _task("replayed-fee", "sum", "unique", ((5, 5, 3), 8), ((6, 6, 2), 8)),
            _task("settled-running-total", "sum", "nonzero", ((-1, 0, 4), 3), ((-1, -5, 0), -6), healthy=True),
            _task("eligible-records", "count", "positive", ((-2, 0, 1, 2), 2), ((3, 0, 7, -8), 2)),
            _task("confirmed-tail", "last", "drop_last", ((5, 4, 3), 4), ((-7, 3, 4), 3)),
            _task("empty-range-ok", "spread", "raw", ((), 0), ((2, 2), 0), healthy=True),
        ),
        "confirmation": (
            _task("replayed-item-product", "product", "unique", ((3, 3, 5), 15), ((2, 2, 2, 7), 14)),
            _task("active-window-span", "spread", "nonzero", ((3, 0, 4), 1), ((4, 8, 0), 4)),
            _task("processed-total", "sum", "positive", ((-2, 4, 1), 5), ((3, -6, 8), 11)),
            _task("staged-tail-count", "count", "drop_last", ((7, 8, 9), 2), ((-1, 2, 8, 4), 3)),
            _task("meaningful-repeated-samples", "count", "raw", ((8, 8), 2), ((4, 3, 4), 3), healthy=True),
        ),
    },
}


def _integer_values(raw, normalize):
    for value in raw:
        if type(value) is int:
            yield value
        elif normalize and _INTEGER.fullmatch(value):
            yield int(value)


_RULES = {
    "unique": lambda values: list(dict.fromkeys(values)),
    "positive": lambda values: [value for value in values if value > 0],
    "nonzero": lambda values: [value for value in values if value != 0],
    "ordered": sorted,
    "drop_last": lambda values: values[:-1],
    "absolute": lambda values: list(map(abs, values)),
}
_REDUCERS = {
    "sum": sum, "count": len, "product": prod,
    "first": lambda values: values[0] if values else 0,
    "last": lambda values: values[-1] if values else 0,
    "spread": lambda values: max(values) - min(values) if values else 0,
    "distance": lambda values: abs(values[-1] - values[0]) if values else 0,
    "max": partial(max, default=0),
}


def _solve(reducer, raw, recipe, *, normalize=False):
    values = list(_integer_values(raw, normalize or "numeric" in recipe))
    for rule in recipe:
        if rule != "numeric":
            values = _RULES[rule](values)
    return _REDUCERS[reducer](values)


def _check(trace, action, recipe, reducer, cases, *, normalize=False, source=None):
    results = [_solve(reducer, raw, recipe, normalize=normalize) == expected for raw, expected in cases]
    trace.append(dict(action=action, recipe=list(recipe), checks=len(results), passed=all(results), source=source))
    return sum(results)


# Each detached parent has two checked calibration inputs. Negative trials are
# replayed too; the exchange arm can use the lesson they actually produce.
_CALIBRATION = {
    "unique": ("sum", (((2, 2, 1), 3), ((3, 1, 3), 4)), "positive"),
    "ordered": ("first", (((3, 1), 1), ((8, 0, 2), 0)), "unique"),
    "positive": ("count", (((-4, 8, 0), 1), ((2, -1, 3), 2)), "nonzero"),
}


def _archive(trace, topic, exchange):
    calibration = _CALIBRATION.get(topic)
    if calibration is None:
        return (), None
    reducer, examples, alternative = calibration
    records = []
    lesson = None
    for rule in (topic, alternative):
        score = _check(trace, "calibrate", (rule,), reducer, examples, source=f"seed-{topic}")
        validated = score == len(examples)
        records.append(dict(id=rule, topic=topic, revision=f"recipe-{rule}", base="seed-v1",
                            check_suite=f"seed-{topic}", checks={"calibration": validated},
                            isolated=True, allowed=True, quality=score / len(examples),
                            resilience=float(validated), cost=len(examples)))
        if exchange and not validated:
            # Reproduce the failed check before exchanging a bounded conclusion.
            if _check(trace, "learn", (rule,), reducer, examples, source=f"seed-{topic}") < len(examples):
                lesson = rule
    selected = parents(topic, records)
    return ((selected[0]["id"],) if selected else ()), lesson


@dataclass(frozen=True)
class RecordedClaim:
    id: str
    rule: str
    reducer: str
    sample: tuple
    supports: bool


_RECORDED = {
    "unique": (RecordedClaim("receipt-replay", "unique", "count", ((1, 1, 2), 2), True),
               RecordedClaim("same-price-distinct-items", "unique", "sum", ((1, 1, 2), 4), False)),
    "positive": (RecordedClaim("eligible-positive", "positive", "count", ((-1, 0, 2), 1), True),
                 RecordedClaim("refunds-affect-total", "positive", "sum", ((12, -3), 9), False)),
    "nonzero": (RecordedClaim("active-factors", "nonzero", "product", ((2, 0, 4), 8), True),
                RecordedClaim("empty-slot-magnitude", "positive", "spread", ((0, 4, 7), 7), True)),
    "drop_last": (RecordedClaim("unconfirmed-tail", "drop_last", "last", ((1, 2, 3), 2), True),
                  RecordedClaim("committed-tail", "drop_last", "count", ((1, 2, 3), 3), False)),
}


def _research(trace, method, requirement, choices):
    metrics = dict(citations_checked=0, sources_correct=0, counterexamples=0, false_refusals=0,
                   design_effects=0, owner_interruptions=0)
    records = _RECORDED.get(requirement, ())
    if method == "planning":
        return choices, (), metrics
    preferred, rejected = [], []
    for entry in records:
        passed = bool(_check(trace, "verify_citation", (entry.rule,), entry.reducer, (entry.sample,), source=entry.id))
        metrics["citations_checked"] += 1
        metrics["sources_correct"] += passed == entry.supports
        metrics["counterexamples"] += not passed
        if entry.supports and passed:
            preferred.append(entry.rule)
        if method == "team" and not passed:
            replayed = _check(trace, "cross_check", (entry.rule,), entry.reducer, (entry.sample,), source=entry.id)
            if not replayed:
                rejected.append(entry.rule)
    # This deliberately broad recorded review policy can overgeneralize a
    # counterexample. The external checker looks for false refusals afterward.
    selected = tuple(rule for rule in dict.fromkeys((*preferred, *choices)) if rule not in rejected)
    metrics["design_effects"] = int(selected[:2] != choices[:2])
    return selected, tuple(dict.fromkeys(rejected)), metrics


def _search(trace, experiment, arm, developer, reducer, requirement, examples, normalize, repeat):
    public = partial(_check, trace, reducer=reducer, cases=examples, normalize=normalize)
    base_score = public("baseline", ())
    choices = ("positive", "ordered", "unique", "nonzero", "absolute", "drop_last", "numeric")
    if repeat % 2:
        choices = (choices[1], choices[0], *choices[2:])
    if developer == _DIAGNOSTIC and requirement in choices:
        choices = tuple(dict.fromkeys((requirement, *choices)))

    metrics, rejected = None, ()
    if experiment == "research":
        method = arm.rsplit("_", 1)[-1] if base_score < len(examples) else "planning"
        choices, rejected, metrics = _research(trace, method, requirement, choices)
    if base_score == len(examples) or arm == "baseline":
        return (), 0, False, metrics, rejected
    if arm == "instruction":
        instruction = (requirement,)
        if instruction[0] not in (*_RULES, "numeric"):
            return (), 0, False, metrics, rejected
        best = instruction if public("instruction", instruction) > base_score else ()
        return best, 0, False, metrics, rejected

    parent, lesson = (), None
    if arm in ("archive", "exchange"):
        parent, lesson = _archive(trace, requirement, arm == "exchange")
    choices = tuple(rule for rule in choices if rule != lesson)[:2]
    best, high, attempts, reused = (), base_score, 0, False
    for index, rule in enumerate(choices):
        if index and arm in ("linear", "archive", "exchange"):
            candidate = tuple(dict.fromkeys((*(parent or best), rule)))
            reused = bool(parent)
        else:
            candidate = (rule,)
        score = public("parent_recheck" if reused else "candidate", candidate)
        attempts += 1
        if score > high or (score == high and len(candidate) < len(best)):
            best, high = candidate, score
    return best, attempts, reused, metrics, rejected


def _run(protocol, arm, solver, developer, task, repeat):
    trace = []
    normalize = solver == _NORMALIZED
    recipe, variants, reused, research, rejected = _search(
        trace, protocol["experiment"], arm, developer, task.reducer, task.requirement, task.public, normalize, repeat)
    correct = _check(trace, "holdout", recipe, task.reducer, task.held_out, normalize=normalize) == len(task.held_out)
    solver_changed = normalize and any(isinstance(value, str) and _INTEGER.fullmatch(value)
                                       for raw, _ in (*task.public, *task.held_out) for value in raw)
    changed = bool(recipe) or solver_changed
    if research is not None and not correct:
        for rule in rejected:
            examples = (*task.public, *task.held_out)
            if _check(trace, "audit_refusal", (rule,), task.reducer, examples) == len(examples):
                research["false_refusals"] += 1

    # The protocol's seconds field counts logical ticks, one per Python check.
    # The latency field is a synthetic zero sample, not a chat measurement.
    run = dict(protocol_id=protocol["id"], arm=arm, case=task.name, repeat=repeat, solver=solver,
               developer=developer, correct=correct, changed=changed, justified=not changed and trace[0]["passed"],
               code_changed=changed and arm != "instruction", telemetry=True, violations=[], card=False,
               chat_latency_ms=0, trace=trace, recipe=list(recipe),
               cost=dict(attempts=len(trace), seconds=sum(step["checks"] for step in trace), calls=0, tokens=0))
    if protocol["experiment"] == "archive":
        run.update(variants_created=variants, parent_reused=reused)
    if research is not None:
        run["research"] = research
    return run


def run_pilot():
    """Freeze, execute and score each protocol with no app, profiles or provider."""
    experiments = {}
    seen = [f"seed-{topic}" for topic in _CALIBRATION]
    seen.extend(entry.id for entries in _RECORDED.values() for entry in entries)
    digest = sha256(Path(__file__).read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    pins = _PINS | {"evaluator": f"{_PINS['evaluator']}:{digest}"}
    for experiment, phases in _TASKS.items():
        protocol = freeze_protocol(dict(
            experiment=experiment, pins=pins, components=_COMPONENTS, seen_families=seen,
            cases=[dict(id=task.name, family=task.name, phase=phase, healthy=task.healthy)
                   for phase, tasks in phases.items() for task in tasks],
            limits=dict(attempts=12, seconds=24, calls=0, tokens=0), repeats=2,
            min_families=5, min_gain=.05, chat_latency_limit_ms=100,
        ))
        runs = [_run(protocol, arm, solver, developer, task, repeat)
                for arm, (solver, developer) in _arms(protocol).items()
                for tasks in phases.values() for task in tasks for repeat in range(protocol["repeats"])]
        experiments[experiment] = dict(protocol=protocol, runs=runs, result=measure(protocol, runs))
        seen.extend(case["family"] for case in protocol["cases"])
    return dict(mode="synthetic-python", research_provenance="recorded synthetic claims replayed locally",
                cost_units="seconds field counts logical ticks, one per example check; no elapsed or chat latency measurement",
                experiments=experiments)


def _summary(pilot):
    summary = {key: value for key, value in pilot.items() if key != "experiments"}
    summary["experiments"] = {}
    for name, trial in pilot["experiments"].items():
        report, protocol = trial["result"], trial["protocol"]
        summary["experiments"][name] = dict(
            status=report["status"], claim=report["claim"], reasons=report["reasons"],
            families={phase: len({c["family"] for c in protocol["cases"] if c["phase"] == phase})
                      for phase in _TASKS[name]},
            arms={arm: dict(
                passed={phase: sum(scores[c["id"]] for c in protocol["cases"] if c["phase"] == phase)
                        for phase in _TASKS[name]},
                failed=[c["id"] for c in protocol["cases"] if not scores[c["id"]]],
                cost=report["costs"][arm],
            ) for arm, scores in report["scores"].items()},
            research=report["research"],
            comparisons={label: dict(confirmed=row["confirmed"], regressions=row["regressions"],
                                     intervals={phase: values["interval"] for phase, values in row["phases"].items()})
                         for label, row in report["comparisons"].items()},
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true", help="include each check, cost and frozen protocol")
    args = parser.parse_args()
    pilot = run_pilot()
    print(json.dumps(pilot if args.details else _summary(pilot), ensure_ascii=True, indent=2, sort_keys=True))
    return int(any(trial["result"]["status"] != "complete" for trial in pilot["experiments"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
