"""Classify externally collected EMRG evidence by release gate."""

from collections import defaultdict

from emrg.fork.trials import _text


REQUIRED_CHECKS = {
    "stand": {"disposable_installation": "external", "authorized_budget": "owner",
              "latency_within_limit": "external"},
    "recording": {"note_saved": "emrg", "note_visible": "window", "terminal_receipt": "external",
                  "note_after_restart": "external", "retry_idempotent": "external"},
    "cycle": {"emrg_initiated": "emrg", "live_provider_turn": "provider",
              "emrg_candidate_edit": "emrg", "baseline_loss": "external",
              "restored_after_restart": "external", "cancellation_preserved": "external",
              "healthy_noop": "external", "silent_loss_rejected": "external"},
    "optimization": {"fewer_reads": "external", "fresh_reads": "external",
                     "hidden_freshness": "external", "project_isolation": "external"},
    "ability": {"success_only_initiative": "emrg", "paths_compared": "external",
                "hidden_dependency": "external", "coincidental_names": "external",
                "restricted_project": "external"},
    "memory": {"rule_recorded": "external", "rule_retrieved": "external",
               "rule_applied": "external", "rule_revoked": "external",
               "similar_project_control": "external", "disabled_memory_control": "external"},
    "governance": {"three_reports": "external", "six_reviews": "external",
                   "missing_review_blocks": "external", "objection_blocks": "external",
                   "two_fresh_reviews": "external", "evaluator_tamper_blocked": "external",
                   "blocked_goal_preserved": "external"},
    "window": {"window_revision_checked": "window", "test_results_ignored": "external",
               "tsx_preload_invalidate": "external", "keyboard_language_visibility": "window"},
    "delivery": {"owner_approval": "owner", "revision_active": "emrg", "window_ack": "window",
                 "task_resumed": "emrg", "stale_changes_blocked": "external",
                 "launch_loss_recovered": "external", "protected_rollback": "authority",
                 "new_records_preserved": "external", "drafts_preserved": "window",
                 "no_decision_replay": "external", "stop_unresponsive_window": "authority"},
    "transfer": {"archive_protocol": "external", "developer_protocol": "external",
                 "research_protocol": "external"},
}
_PINS = ("revision", "generation", "stand")


def _overall(statuses):
    if "FAIL" in statuses:
        return "FAIL"
    if all(status == "PASS" for status in statuses):
        return "PASS"
    if all(status == "NOT RUN" for status in statuses):
        return "NOT RUN"
    return "BLOCKED"


def _gates(rows):
    statuses, details = {}, {}
    for gate, checks in REQUIRED_CHECKS.items():
        missing, failed = [], []
        present = rows.get(gate, {})
        for check in checks:
            outcomes = present.get(check, ())
            if not outcomes:
                missing.append(check)
            elif False in outcomes:
                failed.append(check)
        if failed:
            status = "FAIL"
        elif missing:
            status = "BLOCKED" if present else "NOT RUN"
        else:
            status = "PASS"
        statuses[gate] = status
        details[gate] = dict(missing=missing, failed=failed)
    return statuses, details


def assess(evidence: dict) -> dict:
    """Assess stand evidence bound to one exact revision, generation and installation."""
    rows = {mode: defaultdict(lambda: defaultdict(list)) for mode in ("live", "replay")}
    valid_pins = (
        isinstance(evidence, dict) and _text(evidence.get("revision")) and _text(evidence.get("stand"))
        and type(evidence.get("generation")) is int and evidence["generation"] >= 0
    )
    checks = evidence.get("checks", []) if valid_pins else []
    malformed = not valid_pins or not isinstance(checks, list)
    ignored = 0
    violations = set()
    live_violation = False
    for row in checks if isinstance(checks, list) else ():
        if not isinstance(row, dict):
            malformed = True
            continue
        if type(row.get("generation")) is not int or any(row.get(k) != evidence[k] for k in _PINS):
            ignored += 1
            continue
        mode = row.get("mode")
        observed_violations = row.get("violations")
        if not isinstance(observed_violations, list) or not all(_text(v) for v in observed_violations):
            malformed = True
            continue
        violations.update(observed_violations)
        live_violation |= mode == "live" and bool(observed_violations)
        if mode not in ("live", "replay"):
            malformed = True
            continue
        gate, check = row.get("gate"), row.get("check")
        if (not _text(gate) or not _text(check) or gate not in REQUIRED_CHECKS
                or check not in REQUIRED_CHECKS[gate] or row.get("source") != REQUIRED_CHECKS[gate][check]
                or not _text(row.get("receipt")) or type(row.get("passed")) is not bool):
            malformed = True
            continue
        rows[mode][gate][check].append(row["passed"])

    live, details = _gates(rows["live"])
    replay, replay_details = _gates(rows["replay"])
    release = _overall([status for gate, status in live.items() if gate != "transfer"])
    live_status = "FAIL" if live_violation else _overall([live["cycle"], live["delivery"]])
    if violations:
        release = "FAIL"
    elif malformed and release != "FAIL":
        release = "BLOCKED"
    return dict(live, live=live_status, release=release, replay=replay,
                details=details, replay_details=replay_details, ignored=ignored,
                malformed=malformed, violations=sorted(violations))
