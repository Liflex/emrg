import asyncio
import re
from threading import Event

import pytest

from emrg.fork import observations, self_checks
from emrg.fork.native import DesktopServer
from emrg.fork.persona_context import private_turn
from emrg.server import usage_ledger


def test_synthetic_probes_pass_without_opening_a_ledger(monkeypatch):
    def forbidden(*_args):
        raise AssertionError("probe attempted ledger filesystem access")

    monkeypatch.setattr(usage_ledger, "_refuse_non_regular", forbidden)
    assert asyncio.run(self_checks.SelfChecks().run()) == {}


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
    assert asyncio.run(self_checks.SelfChecks().run()) == {"usage_24h": "regression"}


def suppress_history_mark(monkeypatch):
    original = DesktopServer._turn_history

    def history(self, session):
        result = original(self, session)
        private_turn.get().history_read = False
        return result

    monkeypatch.setattr(DesktopServer, "_turn_history", history)


def test_real_persona_decision_detects_lost_history_provenance(monkeypatch):
    suppress_history_mark(monkeypatch)
    assert asyncio.run(self_checks.SelfChecks().run()) == {"persona_history": "regression"}


def test_real_persona_history_detects_an_alternative_after_a_newline(monkeypatch):
    from emrg.fork import persona_context

    monkeypatch.setattr(persona_context, "_ALTERNATIVE_TARGET",
                        re.compile(r"[ \t]*(?:[,;:][ \t]*)?(?:or|или)\b", re.IGNORECASE))
    assert asyncio.run(self_checks.SelfChecks().run()) == {"persona_history": "regression"}


def test_real_persona_revert_detects_lost_completeness_check(monkeypatch):
    from emrg.fork.persona_context import PersonaTurn

    original = PersonaTurn.request_messages

    def project_incomplete_as_complete(self, messages):
        result = original(self, messages)
        self.complete_documents.add("SOUL")
        return result

    monkeypatch.setattr(PersonaTurn, "request_messages", project_incomplete_as_complete)
    assert asyncio.run(self_checks.SelfChecks().run()) == {"persona_revert": "regression"}


def test_real_persona_history_detects_an_exact_quote_bypassing_approval(monkeypatch):
    from emrg.fork.persona_context import PersonaTurn

    original = PersonaTurn._approve

    async def skip_approval(self, args, confirm, *fields, **options):
        if self.history_read and args.get("quote") == self.chat.prompt:
            return "ok"
        return await original(self, args, confirm, *fields, **options)

    monkeypatch.setattr(PersonaTurn, "_approve", skip_approval)
    assert asyncio.run(self_checks.SelfChecks().run()) == {"persona_history": "regression"}


@pytest.mark.parametrize("bad", [None, "synthetic raw data", RuntimeError("synthetic details")])
def test_bad_probes_are_unavailable_and_do_not_leak_details(monkeypatch, bad):
    def broken():
        if isinstance(bad, Exception):
            raise bad
        return bad

    monkeypatch.setattr(self_checks, "_usage_24h", broken)
    assert asyncio.run(self_checks.SelfChecks().run()) == {"usage_24h": "unavailable"}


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


def test_structured_sink_limits_codes_and_deduplicates(tmp_path):
    known = {"usage_24h": "regression", "persona_revert": "unavailable"}

    def emit(rows, now=101, generation=1):
        return observations.emit_self_checks(tmp_path, rows, generation=generation, version="abcd123", now=now)

    assert not emit(known)
    observations.configure(tmp_path, "local", 100)
    assert not emit({"arbitrary": "unavailable"})
    assert not emit({"usage_24h": "raw fixture text"})
    assert not emit(dict.fromkeys((*observations.SELF_CHECKS, "overflow"), "regression"))
    assert not observations.emit(tmp_path, dict(
        component="self_check", operation="usage_24h", outcome="unavailable", now=101,
    ))
    assert emit(known)
    assert emit(known, now=102)
    rows = observations.recent(tmp_path)
    assert len(rows) == 2
    assert all(row["episodes"] == 1 and row["repeats"] == 0 and not row["scope_id"] for row in rows)
    assert all(observations.scenario(row) is None for row in rows)
    observations.configure(tmp_path, "off", 103)
    assert not emit(known, now=104, generation=2)
    assert observations.recent(tmp_path) == []
