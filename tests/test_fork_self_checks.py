import asyncio
from importlib.util import find_spec
import inspect
from pathlib import Path
import re
import sys
from textwrap import dedent
from threading import Event
from types import SimpleNamespace

import pytest

from emrg.fork import observations, self_checks
from emrg import session as session_module
from emrg.fork.native import DesktopServer
from emrg.fork.persona_context import private_turn
from emrg.server import usage_ledger
from emrg.server.daemon import EmrgServer
from emrg.session import Session


TURN_CHECKS_UNAVAILABLE = (
    {"cancel_scope": "unavailable", "task_replay": "unavailable"}
    if find_spec("emrg.fork.turn_checks") is None else {}
)
SETTINGS_UNAVAILABLE = {} if hasattr(Session, "_commit_meta") else {"session_settings": "unavailable"}


def check_failures(**expected):
    assert asyncio.run(self_checks.SelfChecks().run()) == {
        **TURN_CHECKS_UNAVAILABLE, **SETTINGS_UNAVAILABLE, **expected,
    }


def test_synthetic_probes_pass_without_opening_a_ledger(monkeypatch):
    def forbidden(*_args):
        raise AssertionError("probe attempted ledger filesystem access")

    monkeypatch.setattr(usage_ledger, "_refuse_non_regular", forbidden)
    check_failures()


def test_history_rewind_fixture_has_no_storage_access(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("history rewind fixture attempted filesystem access")

    with monkeypatch.context() as guarded:
        for path in ("builtins.open", "io.open", "os.open", "os.scandir", "os.stat", "os.lstat"):
            guarded.setattr(path, forbidden)
        result = self_checks._history_rewind()
    assert result is True


@pytest.mark.parametrize(("fault", "case"), [
    ("True", "pre_clear_summary"),
    ("False", "post_clear_summary"),
])
def test_history_rewind_checks_both_sides_of_clear(monkeypatch, fault, case):
    assert self_checks._history_rewind() is True
    source = inspect.getsource(session_module._summary_survives_history_drop)
    anchor = "if not cut < covers <= written:"
    assert source.count(anchor) == 1
    namespace = vars(session_module).copy()
    exec(source.replace(anchor, f"if not {fault}:"), namespace)
    monkeypatch.setattr(session_module, "_summary_survives_history_drop",
                        namespace["_summary_survives_history_drop"])
    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == ("regression", case)


def test_history_rewind_detects_a_summary_covering_a_removed_turn(monkeypatch):
    comparator = session_module._summary_survives_history_drop
    assert self_checks._history_rewind() is True

    def ignore_removed_turn(summary, *, cut, dropped, first_removed, tied_removal=False):
        return comparator(summary, cut=cut, dropped=dropped, first_removed=None, tied_removal=tied_removal)

    monkeypatch.setattr(session_module, "_summary_survives_history_drop", ignore_removed_turn)
    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == (
        "regression", "dropped_summary_coverage",
    )


def test_history_rewind_catches_summaries_before_the_clear_marker(monkeypatch):
    assert self_checks._history_rewind() is True
    source = inspect.getsource(session_module._collect_archive_history)
    anchor = "summaries.clear()"
    assert source.count(anchor) == 1
    namespace = vars(session_module).copy()
    exec(source.replace(anchor, "pass"), namespace)
    monkeypatch.setattr(session_module, "_collect_archive_history", namespace["_collect_archive_history"])
    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == ("regression", "archive_clear_order")


@pytest.mark.parametrize(("predicate", "case"), [
    ("False", "keep_summary"),
    ("True", "distinct_id"),
    ("any(parsed.get('compact_id') == row.get('compact_id') for row in standing)", "duplicate_id"),
])
def test_history_rewind_detects_production_filter_mutations(monkeypatch, predicate, case):
    assert self_checks._history_rewind() is True
    source = inspect.getsource(session_module._filter_archive_lines)
    anchor = "if any(parsed == row and _record_digest(parsed) == _record_digest(row) for row in standing):"
    assert source.count(anchor) == 1
    namespace = vars(session_module).copy()
    exec(source.replace(anchor, f"if {predicate}:"), namespace)
    monkeypatch.setattr(session_module, "_filter_archive_lines", namespace["_filter_archive_lines"])

    failures, cases = asyncio.run(self_checks.SelfChecks().run_with_cases())
    assert failures == {**TURN_CHECKS_UNAVAILABLE, **SETTINGS_UNAVAILABLE, "history_rewind": "regression"}
    assert cases == {"history_rewind": case}


@pytest.mark.parametrize(("function", "original", "mutation", "case"), [
    ("_archive_row", "if _ARCHIVE_DROP_FIELD.search(damaged):", "if False:", "torn_drop_marker"),
    ("_filter_archive_lines", "if kept_counts[digest]:",
     "digest = next((key for key, count in kept_counts.items() if count), digest)\n"
     "        if kept_counts[digest]:", "archive_cut_order"),
    ("_legacy_dropped_summaries", "unresolved = set().union", "return set()\n    unresolved = set().union",
     "legacy_drop_source"),
    ("_summary_may_cover_removal", "covers > removed_at", "covers >= removed_at", "dropped_summary_coverage"),
])
def test_history_rewind_detects_archive_boundary_mutations(monkeypatch, function, original, mutation, case):
    assert self_checks._history_rewind() is True
    source = inspect.getsource(getattr(session_module, function))
    assert source.count(original) == 1
    namespace = vars(session_module).copy()
    exec(source.replace(original, mutation), namespace)
    monkeypatch.setattr(session_module, function, namespace[function])

    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == ("regression", case)


@pytest.mark.parametrize(("method", "original", "mutation", "case"), [
    ("rewind_to", "self._summary_for_archive(summary, summaries)", "summary", "truncated_summary"),
    ("_summary_for_archive", "if original is not None:\n            return summary",
     "if original is not None:\n            return original", "ambiguous_summary"),
    ("_fit_tail", 'shortened["untrimmed_summary_digest"] = _record_digest(record)',
     "pass", "summary_source"),
    ("_fit_tail", "source = self._summary_for_archive(record, archive_summaries)",
     "source = record", "legacy_summary_source"),
])
def test_history_rewind_detects_truncation_mutations(monkeypatch, method, original, mutation, case):
    assert self_checks._history_rewind() is True
    source = dedent(inspect.getsource(getattr(Session, method)))
    assert source.count(original) == 1
    namespace = vars(session_module).copy()
    exec(source.replace(original, mutation), namespace)
    monkeypatch.setattr(Session, method, namespace[method])

    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == ("regression", case)


def test_history_rewind_missing_filter_is_unavailable_without_a_case(monkeypatch):
    monkeypatch.delattr(session_module, "_filter_archive_lines")
    assert asyncio.run(self_checks._evaluate_with_case("history_rewind")) == ("unavailable", None)


@pytest.mark.parametrize("fault", ["narrow_window", "zero_missing", "future", "group"])
def test_real_ledger_defects_are_detected(monkeypatch, fault):
    ledger = usage_ledger.UsageLedger
    if fault == "narrow_window":
        monkeypatch.setattr(usage_ledger, "WINDOW_SECONDS", 3600)
    elif fault == "zero_missing":
        original = ledger._sums

        def sums(*args):
            result = original(*args)
            result["session"]["output"] = result["session"]["output"] or 0
            return result

        monkeypatch.setattr(ledger, "_sums", sums)
    elif fault == "future":
        original = ledger._window_entries
        monkeypatch.setattr(ledger, "_window_entries", lambda self, start, end: original(self, start, end + 1))
    else:
        original = ledger._groups
        monkeypatch.setattr(ledger, "_groups", lambda self, entries: original(self, entries)[:-1])
    check_failures(usage_24h="regression")


def suppress_history_mark(monkeypatch):
    original = DesktopServer._turn_history

    def history(self, session):
        result = original(self, session)
        private_turn.get().history_read = False
        return result

    monkeypatch.setattr(DesktopServer, "_turn_history", history)


def test_real_persona_decision_detects_lost_history_provenance(monkeypatch):
    suppress_history_mark(monkeypatch)
    check_failures(persona_history="regression")


def test_real_persona_history_detects_an_alternative_after_a_newline(monkeypatch):
    from emrg.fork import persona_context

    monkeypatch.setattr(persona_context, "_ALTERNATIVE_TARGET",
                        re.compile(r"[ \t]*(?:[,;:][ \t]*)?(?:or|или)\b", re.IGNORECASE))
    check_failures(persona_history="regression")


@pytest.mark.parametrize(("guard", "fault", "expected"), [
    ("_OWNER_DOCUMENT", r"\bSOUL\b", "second_document"),
    ("_OWNER_WITHDRAWAL", r"(?!)", "withdrawal"),
])
def test_persona_history_detects_loss_of_second_target_or_withdrawal(monkeypatch, guard, fault, expected):
    from emrg.fork import persona_context

    monkeypatch.setattr(persona_context, guard, re.compile(fault, re.IGNORECASE))
    check_failures(persona_history="regression")
    failures, cases = asyncio.run(self_checks.SelfChecks().run_with_cases())
    assert failures == {**TURN_CHECKS_UNAVAILABLE, **SETTINGS_UNAVAILABLE, "persona_history": "regression"}
    assert cases == {"persona_history": expected}
    assert asyncio.run(self_checks._evaluate("persona_history")) == "regression"


def test_real_persona_revert_detects_lost_completeness_check(monkeypatch):
    from emrg.fork.persona_context import PersonaTurn

    original = PersonaTurn.request_messages

    def project_incomplete_as_complete(self, messages):
        result = original(self, messages)
        self.complete_documents.add("SOUL")
        return result

    monkeypatch.setattr(PersonaTurn, "request_messages", project_incomplete_as_complete)
    check_failures(persona_revert="regression")


def test_real_persona_history_detects_an_exact_quote_bypassing_approval(monkeypatch):
    from emrg.fork.persona_context import PersonaTurn

    original = PersonaTurn._approve

    async def skip_approval(self, confirm, *fields):
        if self.history_read:
            return "ok"
        return await original(self, confirm, *fields)

    monkeypatch.setattr(PersonaTurn, "_approve", skip_approval)
    check_failures(persona_history="regression")


def test_reflection_probe_detects_restored_upstream_hook(monkeypatch):
    monkeypatch.setattr(DesktopServer, "_maybe_reflect_memory", EmrgServer._maybe_reflect_memory)
    check_failures(reflection_off="regression")


def test_missing_turn_checks_do_not_disable_session_settings(monkeypatch):
    monkeypatch.setitem(sys.modules, "emrg.fork.turn_checks", None)
    assert asyncio.run(self_checks.SelfChecks().run_with_cases()) == (
        {"cancel_scope": "unavailable", "task_replay": "unavailable", **SETTINGS_UNAVAILABLE}, {},
    )


def test_turn_probes_await_the_corresponding_check_and_validate_its_result(monkeypatch):
    async def check_cancel():
        return False

    async def check_replay():
        return "unexpected output"

    monkeypatch.setitem(sys.modules, "emrg.fork.turn_checks", SimpleNamespace(
        check_cancel=check_cancel, check_replay=check_replay,
    ))
    assert asyncio.run(self_checks.SelfChecks().run()) == {
        "cancel_scope": "regression", "task_replay": "unavailable",
        **SETTINGS_UNAVAILABLE,
    }


@pytest.mark.parametrize("bad", [None, "synthetic raw data", RuntimeError("synthetic details")])
def test_bad_probes_are_unavailable_and_do_not_leak_details(monkeypatch, bad):
    def broken():
        if isinstance(bad, Exception):
            raise bad
        return bad

    monkeypatch.setattr(self_checks, "_usage_24h", broken)
    check_failures(usage_24h="unavailable")


def test_deadline_drops_late_results_without_starting_another_worker(monkeypatch):
    entered, release = Event(), Event()

    def slow():
        entered.set()
        release.wait(5)
        return False

    monkeypatch.setattr(self_checks, "_usage_24h", slow)
    checks = self_checks.SelfChecks()

    async def verify():
        unavailable = dict.fromkeys(observations.SELF_CHECKS, "unavailable")
        assert await checks.run(timeout=0.1) == unavailable
        assert entered.is_set()  # The controller deadline expired while the worker was blocked.
        worker = checks.worker
        assert await checks.run() == unavailable
        assert checks.worker is worker

    try:
        asyncio.run(verify())
    finally:
        release.set()
        checks.worker.join(2)
    assert not checks.worker.is_alive()


@pytest.mark.parametrize(("check", "case"), [
    ("persona_history", self_checks._PersonaHistoryCase.WITHDRAWAL),
    ("session_settings", self_checks._SessionSettingsCase.RESET),
    ("history_rewind", self_checks._HistoryRewindCase.DUPLICATE_ID),
])
def test_timed_out_case_is_not_reused_by_a_later_run(monkeypatch, check, case):
    entered, release = Event(), Event()
    checks = self_checks.SelfChecks()

    def late_case():
        entered.set()
        release.wait(5)
        return case

    async def late_withdrawal():
        return late_case()

    with monkeypatch.context() as faulty:
        reevaluate = late_withdrawal if check == "persona_history" else late_case
        faulty.setattr(self_checks, f"_{check}", reevaluate)
        try:
            failures, cases = asyncio.run(checks.run_with_cases(timeout=0.25))
            assert entered.is_set()
            assert failures[check] == "unavailable"
            assert cases == {}
            assert asyncio.run(checks.run_with_cases()) == (
                dict.fromkeys(observations.SELF_CHECKS, "unavailable"), {},
            )
        finally:
            release.set()
            checks.worker.join(2)
    assert asyncio.run(checks.run_with_cases()) == ({**TURN_CHECKS_UNAVAILABLE, **SETTINGS_UNAVAILABLE}, {})


def test_structured_sink_limits_codes_and_deduplicates(tmp_path):
    known = {"reflection_off": "regression", "cancel_scope": "unavailable", "task_replay": "regression",
             "session_settings": "regression", "history_rewind": "regression"}

    def emit(rows, now=101, generation=1):
        return observations.emit_self_checks(tmp_path, rows, generation=generation, version="abcd123", now=now)

    assert not emit(known)
    observations.configure(tmp_path, "local", 100)
    assert not emit({"arbitrary": "unavailable"})
    assert not emit({"usage_24h": "raw fixture text"})
    assert not emit({"session_settings": "stale_count"})
    assert not emit({"history_rewind": "duplicate_id"})
    assert not emit(dict.fromkeys((*observations.SELF_CHECKS, "overflow"), "regression"))
    assert not observations.emit(tmp_path, dict(
        component="self_check", operation="usage_24h", outcome="unavailable", now=101,
    ))
    assert emit(known)
    assert emit(known, now=102)
    rows = observations.recent(tmp_path)
    assert len(rows) == len(known)
    assert {row["operation"]: row["outcome"] for row in rows} == known
    assert all(row["episodes"] == 1 and row["repeats"] == 0 and not row["scope_id"] for row in rows)
    assert all(observations.scenario(row) is None for row in rows)
    observations.configure(tmp_path, "off", 103)
    assert not emit(known, now=104, generation=2)
    assert observations.recent(tmp_path) == []


def _clear_read_fake(exc):
    from emrg.server.daemon import EmrgServer

    class MemoryServer:
        def __init__(self):
            self.frames = []
            self.observations = []
            self.opened = []

        def _get_or_create_session(self, session_id, cwd):
            self.opened.append((session_id, str(cwd)))
            raise exc

        async def _send(self, _ws, frame):
            self.frames.append(frame)
            return True

        def _observe_storage_error(self, operation, epoch):
            self.observations.append((operation, epoch))

        _refuse_an_unsafe_session_id = EmrgServer._refuse_an_unsafe_session_id

    return MemoryServer()


def _clear_read_message():
    return {"type": "clear_session", "session_id": "synthetic", "cwd": "Z:\\synthetic-clear"}


def test_session_settings_clear_read_answers_the_failure():
    assert asyncio.run(self_checks._session_settings_clear_read()) is True


def test_session_settings_clear_read_simulates_the_prior_hole(monkeypatch):
    from emrg.session import SessionMetadataError

    server = _clear_read_fake(SessionMetadataError("synthetic metadata read failed"))

    async def legacy(self, msg, ws, *, storage_epoch=None):
        self._get_or_create_session(msg.get("session_id"), Path(msg.get("cwd")))
        await self._send(ws, {"type": "clear_result", "session_id": msg.get("session_id"), "ok": True})

    monkeypatch.setattr(EmrgServer, "_process_message", legacy)
    with pytest.raises(SessionMetadataError):
        asyncio.run(EmrgServer._process_message(server, _clear_read_message(), None, storage_epoch=4))
    assert server.frames == []
    assert server.opened == [("synthetic", "Z:\\synthetic-clear")]


def test_session_settings_clear_read_keeps_unrelated_errors_unavailable():
    server = _clear_read_fake(ValueError("synthetic unrelated failure"))
    with pytest.raises(ValueError):
        asyncio.run(EmrgServer._process_message(server, _clear_read_message(), None, storage_epoch=4))
    assert server.frames == []
