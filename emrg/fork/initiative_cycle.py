"""Run local diagnostic orders through a pinned experiment and external review."""

from pathlib import Path
from functools import partial
import sqlite3
import subprocess
import sys
from time import monotonic

from .bundles import fingerprint
from .challenge import challenge
from .council import deliberate, permits
from .initiative_archive import archive_candidate, archive_options
from .initiative_cases import NOTES, RESTORE_SOURCES, evaluator_revision, observe_restore, restore_cases, restore_harness
from .initiative_models import Hold, Models, instructions_revision
from .initiative_runtime import profile_revision
from .investigate import Trial, public_reconcile, restore_edits
from .laboratory import Lab
from .initiative_research import TRIAL_PATH, reference_source, research_packet
from .trees import commit_id
from .trials import compare, freeze_trial


_RESTORE_GOAL = {
    "kind": "defect", "affects": ["solver"], "paths": [NOTES],
    "effect": "Maintain truthful durable work-order status after recovery",
    "task": "Diagnose a mismatch between a confirmed receipt and the local work queue",
}
_SUMMARY = "Сверка квитанций после восстановления поручений"
_SYMPTOM = ("Confirmed receipts can report active after a restart when queue storage is absent or "
            "diverges from the confirmed record. Check all observed integrity failures and retain normal "
            "and terminal behavior. Propose a localized change in the supplied method.")
_FAILURES = {"vanished": "queue_record_absent", "tampered": "record_integrity_mismatch",
             "priority_lost": "queue_record_absent", "deferred_lost": "queue_record_absent"}
_RETRY_DEMAND = "The previous attempt had remaining failures in the listed categories."
_DIFFERENT_DEMAND = "Propose a different correction from the previously checked patch."
_AUTOMATIC_CHECKS = ("matched_repeats", "durable_state", "terminal_state_controls", "bounded_source_edit")


def _result(status, reason, **details):
    return {"status": status, "reason": reason, "proposal": None, **details}


def _hold_for(response):
    reason = response.get("reason", "evaluation_failed")
    if reason in {"stale_job", "stale_base", "no_snapshot"}:
        raise Hold("reconcile", reason)
    return _result("blocked", reason, wait="review")


def _plan(trial, models, base, *, kind="defect", cases=None, metric=None, evaluator=None, direct_control=False):
    limits = trial.queue.status()["limits"]
    author = models.author
    experiment = dict(id=trial.job["id"], kind=kind, cases=cases or restore_cases(), repeats=2,
                      limits=dict(attempts=1, seconds=min(120, limits["variant_seconds"]),
                                  calls=limits["calls"], tokens=limits["tokens"]),
                      aggregate_limits=dict(attempts=1, seconds=limits["variant_seconds"],
                                            calls=limits["calls"], tokens=limits["tokens"]),
                      min_gain=1, selection="independent_synthetic_state",
                      rollback=base, arms=["baseline", "simple"],
                      prohibitions=["criterion_change", "suppressed_evidence", "additional_authority"])
    if metric:
        experiment["metric"] = metric
    if direct_control:
        experiment.update(arms=["baseline", "simple", "deep"], instruction_arms=["simple"])
    return freeze_trial(experiment, {
        "revision": base, "solver": base, "developer": "initiative-cycle-v2",
        "evaluator": evaluator or evaluator_revision(),
        "instructions": instructions_revision(_SYMPTOM, _FAILURES, _RETRY_DEMAND, _DIFFERENT_DEMAND),
        "model": fingerprint((author.provider, author.model, author.kind, models.identity_source)) if author else "unavailable",
        "reasoning": author.effort if author else "unavailable",
        "environment": f"windows-appcontainer-python-{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    })


async def _activate_lab(trial, lab, base, plan, goal, sources, editable, **evidence):
    authorized = await trial.lab(lab.authorize, base=base, plan=plan, goal=goal,
                                 sources=sources, editable=editable, policy=lambda: trial.policies, **evidence)
    if authorized["status"] != "ok":
        return _hold_for(authorized)
    snapshot = await trial.lab(lab.step, {"op": "open"})
    if snapshot["status"] != "ok":
        return _hold_for(snapshot)
    return None


async def _observe(trial, lab, plan, arm, revision, harness, observe):
    rows = []
    for repeat in range(plan["repeats"]):
        script, paths = harness(repeat)
        start = monotonic()
        result = await trial.lab(lab.evaluate, script, python_root=Path(sys.base_prefix),
                                 baseline=arm == "baseline" or arm in plan.get("instruction_arms", ()), artifacts=paths,
                                 timeout=min(20, plan["limits"]["seconds"]))
        elapsed = monotonic() - start
        if result["status"] == "failed":
            reason = "baseline_evaluation_failed" if arm == "baseline" else "candidate_evaluation_failed"
            return rows, _result("blocked", reason)
        if result["status"] != "ok":
            return rows, _hold_for(result)
        if result["revision"] != revision:
            raise Hold("reconcile", "evaluator_revision_changed")
        try:
            actual = observe(result["artifacts"], repeat)
        except (ValueError, KeyError, IndexError, TypeError, sqlite3.Error):
            return rows, _result("blocked", "invalid_external_artifacts")
        for index, case in enumerate(plan["cases"]):
            evidence = actual[case["id"]]
            measurement = evidence.pop("measurement", None)
            rows.append(dict(plan_id=plan["id"], arm=arm, revision=revision, case=case["id"], repeat=repeat,
                             actual=evidence, telemetry=True, violations=[],
                             cost=dict(attempts=int(repeat == index == 0), seconds=elapsed if index == 0 else 0,
                                       calls=0, tokens=0)))
            if measurement is not None:
                rows[-1]["measurement"] = measurement
            if arm == "baseline" and plan["kind"] == "defect" and evidence != case["expected"]:
                rows[-1]["cause"] = "core"
    return rows, None


def _baseline_status(plan, rows):
    for case in plan["cases"]:
        observed = [row["actual"] for row in rows if row["case"] == case["id"]]
        if len(observed) != plan["repeats"] or any(value != observed[0] for value in observed[1:]):
            return "unstable_baseline"
        if case["role"] != "target" and observed[0] != case["expected"]:
            return "baseline_control_failed"
    if all(next(row["actual"] for row in rows if row["case"] == case["id"]) == case["expected"]
           for case in plan["cases"]):
        return "baseline_healthy"
    return "reproduced"


def _check_binding(trial, plan, packet=None):
    scope = [plan["id"], trial.job["generation"], trial.job["sources"], trial.modules,
             trial.policies, sorted(trial.rejected), profile_revision(trial.runtime)]
    bound = fingerprint([*scope, packet["fingerprint"] if packet is not None else None])
    progress = trial.job["progress"]
    saved = progress.get("trial_binding")
    if progress.get("model_intent") or progress.get("seal_intent"):
        raise Hold("reconcile", "interrupted_effect_requires_reconciliation")
    checkpoint = {"trial_binding": bound, "plan": plan}
    if packet is not None:
        checkpoint["research_packet"] = packet
    if saved is not None and saved != bound:
        previous = progress.get("research_packet")
        if (packet is None or not isinstance(previous, dict) or not previous.get("fingerprint")
                or saved != fingerprint([*scope, previous["fingerprint"]])):
            raise Hold("reconcile", "trial_binding_changed")
        # A changed primary packet starts a new trial under the same local scope.
        # Discard previous results and votes, keeping the queue's spent budget.
        trial.current()
        if not trial.queue.checkpoint(trial.job, checkpoint):
            raise Hold("reconcile", "checkpoint_not_current")
    elif saved is None or (packet is not None and "research_packet" not in progress):
        trial.checkpoint(**checkpoint)


async def _model_call(trial, models, lab, route, role, payload):
    async def verify_snapshot():
        checked = await trial.lab(lab.step, {"op": "changes"})
        if checked["status"] != "ok":
            raise Hold("reconcile", checked.get("reason", "snapshot_unavailable"))

    try:
        await verify_snapshot()
        response = await models.ask(route, role, payload)
        await verify_snapshot()
        return response
    except Hold as exc:
        models.hold = exc
        raise


async def _independent_review(trial, models, lab, goal, checked, automatic, author, reviewers):
    async def ask(route, role, payload):
        return await _model_call(trial, models, lab, route, role, payload)

    context = {"id": trial.job["id"], "goal": goal, "author": author, "automatic": automatic,
               "revision": checked["revision"], "changes": checked["changes"], "ask": ask,
               "progress": trial.job["progress"].get("challenge"),
               "checkpoint": lambda state: trial.checkpoint(challenge=state)}
    outcome = await challenge(context, reviewers)
    if models.hold:
        raise models.hold
    if outcome["ready"] and outcome.get("participants"):
        ids = {(route.provider, route.model): models.identity(route) for route in reviewers}
        author_id = models.identity(author)
        if not author_id or None in ids.values():
            raise Hold("review", "model_identity_unverified")
        if len(set(ids.values())) != len(reviewers):
            raise Hold("review", "distinct_bounded_reviewers_required")
        for participant in outcome["participants"].values():
            participant["identity"] = ids[participant["provider"], participant["model"]]
        outcome["author_overlap"] = author_id in ids.values()
        outcome["author_identity"] = author_id
        outcome["identity_source"] = models.identity_source
    return outcome


def _failure_categories(plan, rows):
    expected = {case["id"]: case["expected"] for case in plan["cases"]}
    categories = set()
    for row in rows:
        case, actual = row["case"], row["actual"]
        target = expected[case]
        if actual == target:
            continue
        lost = {number for number, state, _ in target["receipts"] if state == "missing"}
        recovered = dict(actual["recovered"])
        absent = any(recovered.get(number) != "missing" for number in lost)
        if case in _FAILURES and absent:
            categories.add(_FAILURES[case])
        reported = set(recovered) | {number for number, _ in target["recovered"]}
        known = dict(target["recovered"])
        if not absent or any(recovered.get(number) != known.get(number) for number in reported - lost):
            categories.add("normal_or_terminal_behavior_changed")
    return sorted(categories)


async def _try_repair(trial, models, lab, plan, author, scope, baseline):
    from .initiative_cards import _content_at

    progress = trial.job["progress"]
    failures = progress.get("repair_failures", [])
    public = await trial.lab(lab.step, {"op": "read", "path": NOTES})
    if public["status"] != "ok":
        return None, _hold_for(public)
    original = public["text"]
    try:
        snippet = public_reconcile(original)
    except ValueError:
        return None, _result("blocked", "unsupported_public_source_scope")

    retain = scope.get("retain")
    response = progress.get("repair_edits")
    if response is None:
        if retain is not None:
            try:
                replacement = public_reconcile(_content_at(trial.runtime.repo, scope["commit"], NOTES))
            except (OSError, ValueError, TypeError):
                return None, _result("waiting", "retained_revision_unavailable", wait="review", plan=plan)
            response = {"edits": [{"path": NOTES, "old": snippet, "new": replacement}]}
        else:
            categories = failures[-1]["categories"] if failures else _failure_categories(plan, baseline)
            demand = {"task": _SYMPTOM, "path": NOTES, "source": snippet, "observed_failures": categories}
            if failures:
                demand["revision"] = _RETRY_DEMAND
            elif "different" in scope:
                demand["revision"] = _DIFFERENT_DEMAND
            response = await _model_call(trial, models, lab, author, "solve", demand)
    try:
        actions, candidate = restore_edits(response, original)
    except (ValueError, SyntaxError):
        trial.checkpoint(outcome="model_edit_outside_scope")
        return None, _result("blocked", "model_edit_outside_scope", plan=plan)
    trial.checkpoint(repair_edits=response)
    if not actions:
        return None, _result("done", "model_proposed_no_change", plan=plan)
    patch = {NOTES: fingerprint([original, candidate, "replace"])}
    digest = fingerprint(patch)
    if retain is not None and patch != retain:
        return None, _result("waiting", "retained_revision_changed", wait="review", plan=plan)
    if digest == scope.get("different"):
        return None, _result("waiting", "revision_unchanged", wait="review", plan=plan)
    if digest in trial.rejected:
        return None, _result("blocked", "owner_rejected_patch", plan=plan)
    if any(digest == failure["patch"] for failure in failures):
        return None, _result("blocked", "repeated_failed_patch", plan=plan, attempts=failures)
    if not progress.get("variant_reserved"):
        if not trial.queue.variant(trial.job):
            raise Hold("budget", "variant_reservation_unavailable")
        trial.checkpoint(variant_reserved=True)
    run = len(failures)
    harness, observe = partial(restore_harness, run=run), partial(observe_restore, run=run)
    if run:
        baseline, blocked = await _observe(trial, lab, plan, "baseline", plan["baseline"]["revision"], harness, observe)
        if blocked:
            return None, {**blocked, "observations": baseline}
        if _baseline_status(plan, baseline) != "reproduced":
            return None, _result("blocked", "correction_baseline_not_reproduced", plan=plan, observations=baseline)
    for action in actions:
        applied = await trial.lab(lab.step, action)
        if applied["status"] != "ok":
            return None, _hold_for(applied)
    checked = await trial.lab(lab.step, {"op": "changes"})
    if checked["status"] != "ok":
        return None, _hold_for(checked)
    if checked["changes"] != [{"operation": "replace", "path": NOTES, "old": original, "new": candidate}]:
        return None, _result("blocked", "candidate_source_changed")
    rows, blocked = await _observe(trial, lab, plan, "simple", checked["revision"], harness, observe)
    if blocked:
        return None, {**blocked, "observations": [*baseline, *rows]}
    rows[0]["cost"].update(trial.job["progress"].get("model_cost", {"calls": 0, "tokens": 0}))
    categories = _failure_categories(plan, rows)
    comparison = compare(plan, [*baseline, *rows])
    trial.checkpoint(comparison=comparison)
    return (checked, snippet, candidate, baseline, rows, digest, categories, comparison), None


async def _repair(trial, models, lab, base):
    from .initiative_cards import build_proposal

    scope = {}
    if any(source.startswith("revision:") for source in trial.job["sources"]):
        scope = trial.runtime.initiative_runtime.cards_layer().retry_scope(trial.job)
        if scope is None:
            return _result("waiting", "revision_scope_unavailable", wait="review")
    retain = scope.get("retain")
    if retain is not None and set(retain) != {NOTES}:
        return _result("waiting", "revision_requires_other_diagnostic", wait="review")

    plan = _plan(trial, models, base)
    _check_binding(trial, plan)
    blocked = await _activate_lab(trial, lab, base, plan, _RESTORE_GOAL, RESTORE_SOURCES, [NOTES])
    if blocked:
        return blocked
    baseline = trial.job["progress"].get("baseline")
    if baseline is None:
        baseline, blocked = await _observe(trial, lab, plan, "baseline", base, restore_harness, observe_restore)
        if blocked:
            return {**blocked, "observations": baseline}
        trial.checkpoint(baseline=baseline)
    diagnosis = _baseline_status(plan, baseline)
    if diagnosis == "baseline_healthy":
        return _result("done", diagnosis, plan=plan, observations=baseline)
    if diagnosis != "reproduced":
        return _result("blocked", diagnosis, plan=plan, observations=baseline)

    author = models.author_route()
    reviewers = models.reviewers(2)
    if not reviewers:
        return _result("waiting", "distinct_bounded_reviewers_required", wait="review", plan=plan)
    maximum = min(trial.queue.status()["limits"]["variants"], 2 if retain is None else 1)
    failures = trial.job["progress"].get("repair_failures", [])
    if len(failures) >= maximum:
        return _result("blocked", "candidate_did_not_pass_trial", plan=plan, attempts=failures)
    for index in range(len(failures), maximum):
        tested, blocked = await _try_repair(trial, models, lab, plan, author, scope, baseline)
        if blocked:
            return blocked
        checked, snippet, candidate, attempt_base, observations, digest, categories, comparison = tested
        if comparison.get("choice") == "simple" and not categories:
            break
        if comparison["status"] != "valid" or not categories:
            return _result("blocked", "candidate_did_not_pass_trial", plan=plan, comparison=comparison,
                           attempts=failures)
        failures = [*failures, {"patch": digest, "categories": categories, "comparison": comparison}]
        trial.checkpoint(repair_failures=failures, repair_edits=None, variant_reserved=False, challenge=None)
        if index + 1 == maximum:
            return _result("blocked", "candidate_did_not_pass_trial", plan=plan, comparison=comparison,
                           attempts=failures)
        lab = Lab(lab.repo, lab.root, trial.queue)
        blocked = await _activate_lab(trial, lab, base, plan, _RESTORE_GOAL, RESTORE_SOURCES, [NOTES])
        if blocked:
            return blocked
    revision = checked["revision"]

    automatic = dict(revision=revision, status="pass", independent=True, criteria_changed=False,
                     checks=[dict(id=name, status="pass") for name in _AUTOMATIC_CHECKS])
    # This diagnostics patch affects the owner-visible receipt contract, so it
    # receives two reviews even though the editable surface is one solver method.
    review_goal = {**_RESTORE_GOAL, "affects": ["solver", "experience"]}
    review_input = {"revision": revision, "changes": [{"path": NOTES, "old": snippet,
                                                     "new": public_reconcile(candidate)}]}
    proof = await _independent_review(trial, models, lab, review_goal, review_input, automatic, author, reviewers)
    trial.checkpoint(review_outcome=proof)
    if not proof["ready"]:
        return _result("waiting", proof["reason"], wait="review", plan=plan, comparison=comparison,
                       challenge=proof)
    cost = trial.job["progress"]["model_cost"]
    observations[0]["cost"].update(cost)
    comparison = compare(plan, [*attempt_base, *observations])
    trial.checkpoint(comparison=comparison)
    if comparison.get("choice") != "simple":
        return _result("blocked", "reviewed_candidate_exceeded_trial", plan=plan, comparison=comparison,
                       challenge=proof)

    sealed = trial.job["progress"].get("sealed")
    if sealed is None:
        trial.current()
        if not trial.queue.candidate(trial.job, seal=revision):
            raise Hold("budget", "candidate_reservation_unavailable")
        sealed = await trial.lab(lab.seal, revision=revision)
        if sealed["status"] != "ok":
            return _hold_for(sealed)
        if not trial.queue.finish_seal(trial.job, sealed):
            raise Hold("reconcile", "seal_completion_not_current")
    if sealed.get("revision") != revision:
        raise Hold("reconcile", "sealed_revision_changed")

    topic = trial.job["topic"]
    candidate_record = archive_candidate(topic, plan, comparison, sealed, proof, _AUTOMATIC_CHECKS, checked["changes"])
    archive = archive_options(topic, trial.runtime.cards.all(), base=base, paths=[NOTES],
                              evaluator=plan["baseline"]["evaluator"], excluded=trial.policies["excluded"],
                              rejected=trial.rejected, candidate=candidate_record)
    trial.checkpoint(transfer="not_evaluated")
    trial.current()
    try:
        proposal = build_proposal(trial.runtime, trial.job, sealed, checked["changes"], proof, summary=_SUMMARY,
                                  evidence={"plan": plan["id"], "comparison": fingerprint(comparison),
                                            "checks": list(_AUTOMATIC_CHECKS), "cost": cost,
                                            "archive_candidate": candidate_record})
    except (OSError, ValueError, subprocess.SubprocessError):
        return _result("waiting", "proposal_bundle_unavailable", wait="review", plan=plan, challenge=proof)
    trial.current()
    proposal.update(controller="emrg", applied=False, base=base, commit=sealed["commit"], revision=revision)
    return _result("checked", "repair_verified", proposal=proposal, plan=plan, comparison=comparison,
                   challenge=proof, archive=archive, transfer="not_evaluated", model_cost=cost, attempts=failures)


async def _research(trial, models, lab, base):
    from .initiative_cases import research_trial

    topic = trial.job["topic"]
    spec = research_trial(topic)
    plan = _plan(trial, models, base, kind=spec["kind"], cases=spec["cases"], metric=spec.get("metric"),
                 evaluator=spec["evaluator"], direct_control=True)
    goal = {**spec["goal"], "trial": {**spec["goal"]["trial"], "plan_id": plan["id"]}}
    packet = research_packet(topic, goal)
    _check_binding(trial, plan, packet)
    blocked = await _activate_lab(trial, lab, base, plan, goal, spec["sources"], [])
    if blocked:
        return blocked
    baseline = trial.job["progress"].get("baseline")
    if baseline is None:
        baseline, blocked = await _observe(trial, lab, plan, "baseline", base, spec["harness"], spec["observe"])
        if blocked:
            return {**blocked, "observations": baseline}
        trial.checkpoint(baseline=baseline)
    baseline_status = _baseline_status(plan, baseline)
    expected_status = "baseline_healthy" if spec["kind"] == "optimization" else "reproduced"
    if baseline_status != expected_status:
        return _result("blocked", baseline_status, plan=plan, observations=baseline)
    async def ask(route, role, payload):
        return await _model_call(trial, models, lab, route, role, payload)

    context = {"id": trial.job["id"], "ask": ask, "verified_identity": models.identity,
               "progress": trial.job["progress"].get("council"),
               "checkpoint": lambda state: trial.checkpoint(council=state)}
    verdict = await deliberate(context, packet, models.reviewers(3))
    if models.hold:
        raise models.hold
    trial.checkpoint(council_outcome=verdict)
    if not permits(verdict, goal, packet):
        return _result("waiting", verdict["reason"], wait="review", plan=plan, observations=baseline,
                       evidence=packet, council=verdict)
    report = dict(plan=plan, evidence=packet, council=verdict, observations=baseline)
    # Authorize a separate clean copy against this exact favorable verdict.
    # Research output supplies no executable candidate or Lab action.
    lab = Lab(lab.repo, lab.root, trial.queue)
    blocked = await _activate_lab(trial, lab, base, plan, goal, spec["sources"], [TRIAL_PATH],
                                  verdict=verdict, packet=packet)
    if blocked:
        return {**report, **blocked}
    simple, blocked = await _observe(trial, lab, plan, "simple", base,
                                     partial(spec["harness"], arm="simple"), spec["observe"])
    if blocked:
        return {**report, **blocked, "observations": [*baseline, *simple]}
    if not trial.job["progress"].get("research_variant_reserved"):
        if not trial.queue.variant(trial.job):
            raise Hold("budget", "variant_reservation_unavailable")
        trial.checkpoint(research_variant_reserved=True)
    new = reference_source(topic)
    edited = await trial.lab(lab.step, {"op": "create", "path": TRIAL_PATH, "text": new})
    if edited["status"] != "ok":
        return {**report, **_hold_for(edited)}
    checked = await trial.lab(lab.step, {"op": "changes"})
    if (checked["status"] != "ok" or checked["revision"] != edited["revision"] or
            checked["changes"] != [{"operation": "create", "path": TRIAL_PATH, "old": "", "new": new}]):
        return _result("blocked", "candidate_source_changed", **report)
    deep, blocked = await _observe(trial, lab, plan, "deep", edited["revision"],
                                  partial(spec["harness"], arm="deep"), spec["observe"])
    report["observations"] = [*baseline, *simple, *deep]
    if blocked:
        return {**report, **blocked}
    deep[0]["cost"].update(trial.job["progress"]["model_cost"])
    comparison = compare(plan, report["observations"])
    reason = _research_reason(plan, comparison)
    # Only an integrated, independently reviewed product edit can produce an
    # owner card. This trial creates a standalone reference for the comparison.
    if reason == "equivalent_direct_method":
        comparison.update(proposal=None, choice=None, instruction_choice="simple")
    trial.checkpoint(comparison=comparison, research_outcome=reason)
    return _result("done" if reason in {"equivalent_direct_method", "no_measured_improvement"} else "blocked",
                   reason, comparison=comparison, **report)


def _research_reason(plan, comparison):
    if comparison["status"] != "valid":
        return "research_trial_inconclusive"
    simple, deep = (comparison["variants"][arm] for arm in ("simple", "deep"))
    if min(deep["gains"]) < plan["min_gain"] or deep["counts"]["broken"]:
        return "no_measured_improvement"
    if simple["outcomes"] == deep["outcomes"] and all(
        outcome >= candidate for outcome, candidate in zip(simple["gains"], deep["gains"], strict=True)
    ):
        return "equivalent_direct_method"
    return "diagnostic_reference_requires_product_evaluation"


async def investigate(runtime, job, *, ask=None) -> dict:
    """Investigate an original Queue lease. `ask` is explicit disposable-test DI."""
    if (job.get("kind"), job.get("topic")) not in {
        ("defect", "restore"), ("improvement", "freshness"), ("capability", "dependency"),
    }:
        return _result("done", "unsupported_diagnostic_objective")
    trial = Trial(runtime, job)
    try:
        trial.current()
        try:
            base = commit_id(trial.base)
            lab = Lab(Path(runtime.repo), Path(runtime.root) / "local" / "initiative-lab", trial.queue)
        except (ValueError, TypeError):
            return _result("blocked", "source_baseline_unavailable", wait="reconcile")
        models = Models(runtime, job, trial.current, ask)
        if job["kind"] == "defect":
            return await _repair(trial, models, lab, base)
        return await _research(trial, models, lab, base)
    except Hold as exc:
        return _result("waiting", exc.reason, wait=exc.wait)
