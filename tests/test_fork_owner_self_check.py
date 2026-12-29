import asyncio
from importlib.util import find_spec
import json
import re
import sys
from types import SimpleNamespace

import pytest

from emrg.fork.owner import Chat, OwnerTool, private_turn, standalone, turn
from emrg.fork.self_checks import _PersonaHistoryCase
from emrg.server.daemon import EmrgServer
from emrg.session import Session, stamped_user_text
from tests.test_fork_persona_context import decision, desktop, event, stand
from tests.test_fork_trees import repository


COMMAND = "Проведи самопроверку EMRG"
STAMP = "2026-12-29T01:22:00"


@pytest.fixture
def engine(monkeypatch):
    state = SimpleNamespace(calls=0, result={}, cases={}, error=None)

    class SelfChecks:
        async def run_with_cases(self):
            state.calls += 1
            if state.error:
                raise state.error
            return state.result, state.cases

    monkeypatch.setitem(sys.modules, "emrg.fork.self_checks", SimpleNamespace(SelfChecks=SelfChecks))
    return state


def invoke(tool, chat, **overrides):
    args = dict(action="self_check", quote=chat.prompt)
    args.update(overrides)
    token = turn.set(chat)
    try:
        result = asyncio.run(tool.execute(args))
        assert not result.error, result.content
        return json.loads(result.content)
    finally:
        turn.reset(token)


def test_diagnosis_names_the_clear_read_fixture_when_observation_is_lost(tmp_path, monkeypatch):
    process_message = EmrgServer._process_message

    async def omit_observation(self, msg, ws, *, storage_epoch=None):
        self._observe_storage_error = lambda *_args: None
        await process_message(self, msg, ws, storage_epoch=storage_epoch)

    tool = OwnerTool(None, None)
    with monkeypatch.context() as faulty:
        faulty.setattr(EmrgServer, "_process_message", omit_observation)
        diagnosis = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "clear-read-fault"))

    finding = diagnosis["findings"]["session_settings"]
    assert (finding["status"], finding["case"]) == ("regression", "clear_read")
    assert finding["source"] == "EmrgServer._process_message"
    assert finding["fixture"] == "emrg/fork/self_checks.py::_session_settings_clear_read"
    assert diagnosis["edits"] is False
    fresh = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "clear-read-clean"))
    assert "session_settings" not in fresh["findings"]


def test_diagnosis_names_only_the_observed_withdrawal_fixture(tmp_path, monkeypatch):
    from emrg.fork import persona_context

    tool = OwnerTool(None, None)
    with monkeypatch.context() as faulty:
        faulty.setattr(persona_context, "_OWNER_WITHDRAWAL", re.compile(r"(?!)"))
        diagnosis = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "faulty"))
    finding = diagnosis["findings"]["persona_history"]
    assert finding["status"] == "regression"
    assert finding["case"] == "withdrawal"
    assert "Перепиши SOUL, но не сейчас." in finding["verify"]
    assert "owner_instruction_required" in finding["expected"]
    assert finding["paths"][0] == "emrg/fork/persona_context.py"
    assert finding["source"] == "_owner_instruction"
    assert finding["fixture"] == "emrg/fork/self_checks.py::_persona_history"
    assert diagnosis["edits"] is False
    clean = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "clean"))
    assert "persona_history" not in clean["findings"]


def test_diagnosis_detects_lost_full_summary_through_rewind(tmp_path, monkeypatch):
    tool = OwnerTool(None, None)
    with monkeypatch.context() as faulty:
        faulty.setattr(Session, "_summary_for_archive", lambda self, summary, archived: summary)
        diagnosis = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "faulty-archive"))

    finding = diagnosis["findings"]["history_rewind"]
    assert finding["status"] == "regression" and finding["case"] == "truncated_summary"
    assert finding["source"] == "_summary_for_archive"
    assert "Session.rewind_to" in finding["verify"]
    assert diagnosis["edits"] is False
    fresh = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "fresh-archive"))
    assert "history_rewind" not in fresh["findings"]


def test_diagnosis_reports_pre_clear_summary_and_only_a_fixed_case(tmp_path, monkeypatch):
    from emrg import session as session_module

    tool = OwnerTool(None, None)
    with monkeypatch.context() as faulty:
        faulty.setattr(session_module, "_summary_survives_history_drop", lambda *_args, **_kwargs: True)
        diagnosis = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "faulty-clear"))

    finding, = diagnosis["findings"].values()
    assert diagnosis["edits"] is False
    assert finding["status"] == "regression" and finding["case"] == "pre_clear_summary"
    assert finding["source"] == "_summary_survives_history_drop"
    assert finding["fixture"] == "emrg/fork/self_checks.py::_history_rewind"
    assert "_archive_records" in finding["verify"] and "Session.rewind_to" in finding["verify"]
    assert "synthetic pre-clear poison" not in json.dumps(diagnosis)
    fresh = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "healthy-clear"))
    assert "history_rewind" not in fresh["findings"]


@pytest.mark.parametrize("fault", ["implicit_fallback", "missing_child_signal"])
def test_diagnosis_reports_cancel_scope_regressions(tmp_path, monkeypatch, fault):
    from emrg.server.daemon import EmrgServer

    resolve = EmrgServer._cancel_target
    request_cancel = EmrgServer._request_turn_cancel

    def fallback_to_previous(explicit, current, events, tasks, event, task):
        if not explicit and current and current not in tasks:
            return current, event, task
        return resolve(explicit, current, events, tasks, event, task)

    def drop_child_signal(self, task, event, *, explicit=True):
        if task is not None:
            request_cancel(self, task, event, explicit=explicit)

    tool = OwnerTool(None, None)
    assert invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "healthy")) == {
        "status": "ok", "findings": {}, "edits": False,
    }
    with monkeypatch.context() as faulty:
        if fault == "implicit_fallback":
            faulty.setattr(EmrgServer, "_cancel_target", staticmethod(fallback_to_previous))
        else:
            faulty.setattr(EmrgServer, "_request_turn_cancel", drop_child_signal)
        result = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "faulty"))

    finding, = result["findings"].values()
    assert result["findings"]["cancel_scope"] == finding
    assert result["edits"] is False and finding["status"] == "regression"
    assert finding["source"] == "EmrgServer._cancel_target"
    assert finding["fixture"] == "emrg/fork/turn_checks.py::check_cancel"
    assert "_handle_client" in finding["verify"] and "_request_turn_cancel" in finding["verify"]
    assert "case" not in finding


@pytest.mark.parametrize("subject, case", [
    ("Изменение личной записи SOUL", "direct_edit_declined"),
    ("Откат личной записи SOUL", "direct_revert_declined"),
])
def test_diagnosis_detects_lost_approval_for_direct_instruction(tmp_path, monkeypatch, subject, case):
    from emrg.fork.persona_context import PersonaTurn

    approve = PersonaTurn._approve

    async def skip_one_approval(self, confirm, actual_subject, *fields):
        if actual_subject == subject:
            return "ok"
        return await approve(self, confirm, actual_subject, *fields)

    tool = OwnerTool(None, None)
    with monkeypatch.context() as faulty:
        faulty.setattr(PersonaTurn, "_approve", skip_one_approval)
        diagnosis = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "faulty"))
    finding = diagnosis["findings"]["persona_history"]
    assert finding["status"] == "regression"
    assert finding["case"] == case
    assert diagnosis["edits"] is False
    clean = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "clean"))
    assert "persona_history" not in clean["findings"]


def test_fresh_checks_in_ordinary_chat_without_runtime_or_approval(tmp_path, engine):
    tool = OwnerTool(None, None)
    actions = tool.definition().parameters["properties"]["action"]["enum"]
    assert "self_check" in actions and standalone(COMMAND)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "first")
    assert invoke(tool, chat) == {"status": "ok", "findings": {}, "edits": False}
    assert invoke(tool, chat) == {"status": "already_run"}
    assert engine.calls == 1

    engine.result = {"usage_24h": "regression", "persona_history": "unavailable",
                     "persona_revert": "regression", "reflection_off": "regression",
                     "cancel_scope": "unavailable", "task_replay": "regression", "session_settings": "unavailable"}
    engine.cases = {"persona_history": "withdrawal"}
    fresh = Chat("ordinary", tmp_path, "Разбери диагностику EMRG.", {}, "second")
    result = invoke(tool, fresh)
    assert result["status"] == "findings"
    findings = result["findings"]
    assert {key: fields["status"] for key, fields in findings.items()} == engine.result
    assert findings["usage_24h"]["paths"] == ["emrg/server/usage_ledger.py"]
    assert findings["persona_history"]["paths"] == ["emrg/fork/native.py", "emrg/fork/persona_context.py"]
    assert findings["persona_revert"]["paths"] == ["emrg/fork/persona_context.py"]
    assert "emrg/fork/native.py" in findings["reflection_off"]["paths"]
    assert "emrg/server/daemon.py" in findings["cancel_scope"]["paths"]
    assert "emrg/fork/turn_checks.py" in findings["cancel_scope"]["paths"]
    replay = findings["task_replay"]
    assert replay["paths"] == [
        "emrg/fork/turn_receipts.py", "emrg/fork/turn_checks.py", "emrg/fork/native.py",
    ]
    assert "read-only" in replay["expected"] and "active writer" in replay["expected"]
    assert "retained inbox" in replay["expected"] and "at most one" in replay["expected"]
    assert "_separate_turn" in replay["verify"] and "_claim_inbox_injection" in replay["verify"]
    settings = findings["session_settings"]
    assert settings["paths"] == ["emrg/session.py", "emrg/fork/self_checks.py"]
    assert "revoked paths" in settings["expected"] and "persisted message count" in settings["expected"]
    assert "Session._save_meta_with_title and _merge_meta_settings" in settings["verify"]
    assert all(set(fields) == {"status", "paths", "source", "line", "fixture", "expected", "verify"}
               and fields["source"] and "::" in fields["fixture"]
               and fields["expected"] and fields["verify"] for fields in findings.values())
    assert engine.calls == 2


@pytest.mark.parametrize("case", ["preserve", "reset", "stale_count"])
def test_session_settings_finding_is_separate_from_replay(tmp_path, engine, case):
    engine.result = {"session_settings": "regression"}
    engine.cases = {"session_settings": case}
    tool = OwnerTool(None, None)
    result = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "current"))
    assert result["status"] == "findings" and result["edits"] is False
    assert set(result["findings"]) == {"session_settings"}
    assert result["findings"]["session_settings"]["case"] == case
    assert result["findings"]["session_settings"]["paths"][0] == "emrg/session.py"

    engine.result = {"session_settings": "unavailable"}
    later = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "later"))
    assert "case" not in later["findings"]["session_settings"]


@pytest.mark.parametrize("case", list(_PersonaHistoryCase))
def test_every_trusted_persona_case_is_reported(tmp_path, engine, case):
    engine.result = {"persona_history": "regression"}
    engine.cases = {"persona_history": case.value}
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current")
    finding = invoke(OwnerTool(None, None), chat)["findings"]["persona_history"]
    assert finding["case"] == case.value
    if case is _PersonaHistoryCase.DIRECT_EDIT_DECLINED:
        assert "one approval" in finding["expected"] and "SOUL replacement" in finding["expected"]
        assert "cancelled" in finding["expected"] and "no archive read or edit" in finding["expected"]
    elif case is _PersonaHistoryCase.DIRECT_REVERT_DECLINED:
        assert "one archive read" in finding["expected"] and "one approval" in finding["expected"]
        assert "archived" in finding["expected"] and "cancelled" in finding["expected"]
        assert "no edit" in finding["expected"]


@pytest.mark.parametrize(("case", "source", "test_path"), [
    ("keep_summary", "_filter_archive_lines", "tests/test_session.py"),
    ("distinct_id", "_filter_archive_lines", "tests/test_session.py"),
    ("duplicate_id", "_filter_archive_lines", "tests/test_session.py"),
    ("torn_drop_marker", "_archive_row", "tests/test_archive_boundaries.py"),
    ("archive_cut_order", "_filter_archive_lines", "tests/test_archive_boundaries.py"),
    ("legacy_drop_source", "_legacy_dropped_summaries", "tests/test_archive_boundaries.py"),
    ("truncated_summary", "_summary_for_archive", "tests/test_fork_history_rewind.py"),
    ("ambiguous_summary", "_summary_for_archive", "tests/test_fork_history_rewind.py"),
    ("summary_source", "_fit_tail", "tests/test_fork_history_rewind.py"),
])
def test_history_rewind_guides_tracked_source_investigation(tmp_path, engine, case, source, test_path):
    engine.result = {"history_rewind": "regression"}
    engine.cases = {"history_rewind": case}
    tool = OwnerTool(None, None)
    result = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "current"))
    assert result["status"] == "findings" and result["edits"] is False
    assert set(result["findings"]) == {"history_rewind"}
    finding = result["findings"]["history_rewind"]
    assert finding["case"] == case
    assert finding["paths"] == ["emrg/session.py", "emrg/fork/self_checks.py", test_path]
    assert finding["source"] == source
    assert finding["fixture"] == "emrg/fork/self_checks.py::_history_rewind"
    assert finding["expected"] and finding["verify"]

    engine.result = {"history_rewind": "unavailable"}
    later = invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}, "later"))
    assert "case" not in later["findings"]["history_rewind"]


@pytest.mark.parametrize("check", ["persona_history", "session_settings", "history_rewind"])
def test_unknown_diagnostic_case_text_does_not_leave_the_tool(tmp_path, engine, check):
    engine.result = {check: "regression"}
    engine.cases = {check: "synthetic arbitrary details"}
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current")
    result = invoke(OwnerTool(None, None), chat)
    assert result["findings"][check]["status"] == "regression"
    assert "case" not in result["findings"][check]
    assert "synthetic arbitrary details" not in json.dumps(result)


@pytest.mark.parametrize("sandbox", ["read-only", "workspace-write", "danger-full-access", None])
def test_ordinary_chat_accepts_the_model_facing_timestamp(tmp_path, engine, sandbox):
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current", sandbox=sandbox)
    quote = stamped_user_text(COMMAND, STAMP)
    assert quote == f"[2026-12-29 01:22] {COMMAND}"
    assert invoke(tool, chat, quote=quote) == {"status": "ok", "findings": {}, "edits": False}
    assert invoke(tool, chat) == {"status": "already_run"}
    assert engine.calls == 1


def test_diagnostic_turn_denies_all_other_emrg_local_actions(tmp_path, engine):
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current", sandbox="workspace-write")
    tool = OwnerTool(None, None)
    actions = tool.definition().parameters["properties"]["action"]["enum"]
    for action in set(actions) - {"self_check", "list", "read"}:
        assert invoke(tool, chat, action=action) == {"status": "denied"}


def test_diagnostic_turn_is_read_only_through_the_native_loop(desktop, tmp_path, monkeypatch):
    from emrg.fork.cards import Cards
    from emrg.fork.instance import Runtime
    from emrg.fork.trees import git
    from emrg.server.daemon import resolve_client_tier

    # A protected path outside the Python runtime probe's scope.
    path = "tests/test_sample.py"
    fix = f"Исправь {path}"
    tool_results = []

    def propose(quote):
        return decision("propose", quote=quote, summary="Synthetic fix",
                        edits=[dict(path=path, old="", new="value = 1")])

    async def respond(request):
        body = json.loads(request.content)
        messages = body["messages"]
        previous = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
        if messages[-1]["role"] == "user":
            return propose(fix if messages[-1]["content"].endswith(fix) else COMMAND)
        if any(message["role"] == "user" and message["content"].endswith(fix) for message in messages):
            tool_results.append(previous[-1])
            return event("ok")
        if len(previous) == 1:
            displayed = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            assert displayed.startswith("[") and displayed.endswith(COMMAND)
            return decision("self_check", quote=displayed)
        if len(previous) == 2:
            return decision("self_check", quote=COMMAND)
        if len(previous) == 3:
            return propose(COMMAND)
        if len(previous) == 4:
            return decision("list", path="owned")
        if len(previous) == 5:
            return decision("read", path="owned.py")
        tool_results.extend(previous)
        return event("ok")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    assert resolve_client_tier(session, None) == "workspace-write"
    assert runtime.persona.handle(dict(action="configure", enabled=False, rid="off"))["status"] == "ok"
    basepath = tmp_path / "fixture"
    basepath.mkdir()
    runtime.repo, base = repository(basepath)
    runtime.cards = Cards(runtime.db)
    runtime.journal = SimpleNamespace(current=lambda: dict(bundle=base))
    runtime.modules = SimpleNamespace(active=lambda: {})
    runtime.context = lambda: Runtime.context(runtime)

    async def exercise():
        await run(prompt=COMMAND)
        assert runtime.cards.all() == []
        await run(prompt=fix, rid="explicit-fix")

    asyncio.run(exercise())
    unavailable = {}
    if find_spec("emrg.fork.turn_checks") is None:
        unavailable.update(cancel_scope="unavailable", task_replay="unavailable")
    if not hasattr(Session, "_commit_meta"):
        unavailable["session_settings"] = "unavailable"
    expected_status = "findings" if unavailable else "ok"
    assert [row["status"] for row in tool_results[:4]] == ["denied", expected_status, "already_run", "denied"]
    assert {key: fields["status"] for key, fields in tool_results[1]["findings"].items()} == unavailable
    assert tool_results[4]["paths"] == ["owned.py"]
    assert tool_results[5]["content"] == "original"
    card, = runtime.cards.all()
    assert tool_results[6]["id"] == card["id"]
    assert tool_results[6]["verification"] == {"startup": "not_reported", "behavior": "not_reported"}
    assert card["authorized"] == [path] and card["checks"]["ok"] and not card["applications"]
    assert git(runtime.repo, "rev-parse", "HEAD") == base and not (runtime.repo / path).exists()


def test_proposal_reports_startup_and_behavior_independently(tmp_path, monkeypatch):
    from emrg.fork import owner

    async def cycle(_db, _task):
        return "candidate"

    path = "emrg/fork/sample.py"
    card = dict(state="pending", checks={"ok": False, "startup": True, "behavior": False}, paths=[path])
    runtime = SimpleNamespace(
        db=None, repo=tmp_path, context=lambda: {"base": "a" * 40},
        modules=SimpleNamespace(active=lambda: {}), cards={"candidate": card},
    )
    monkeypatch.setattr(owner, "cycle", cycle)
    chat = Chat("ordinary", tmp_path, "Исправь тестовый файл", {}, "current")
    result = invoke(OwnerTool(runtime, None), chat, action="propose", summary="Synthetic fix",
                    edits=[dict(path=path, old="", new="value = 1")])
    assert result["checks"] == card["checks"]
    assert result["verification"] == {"startup": "passed", "behavior": "not_passed"}
    assert result["applied"] is False


@pytest.mark.parametrize("prompt,overrides,expected", [
    (COMMAND, {"quote": "самопроверку EMRG"}, "clarify"),
    (COMMAND, {"quote": "[2026-12-29 01:22] Разбери диагностику EMRG"}, "clarify"),
    (COMMAND, {"quote": f"[2026-12-29 01:22] {COMMAND}."}, "clarify"),
    (COMMAND, {"quote": f"[2026-12-29 01:22]  {COMMAND}"}, "clarify"),
    (COMMAND, {"quote": f"[2026-12-29 01:22:00] {COMMAND}"}, "clarify"),
    (COMMAND, {"quote": f"[2026-02-31 01:22] {COMMAND}"}, "clarify"),
    (COMMAND, {"quote": f"[2026-12-29 01:22] [2026-12-29 01:22] {COMMAND}"}, "clarify"),
    (COMMAND, {"quote": None}, "clarify"),
    (f"[2026-12-29 01:22] {COMMAND}", {"quote": COMMAND}, "clarify"),
    (f"«{COMMAND}»", {"quote": stamped_user_text(COMMAND, STAMP)}, "clarify"),
    (f"Пример:\n{COMMAND}", {"quote": stamped_user_text(COMMAND, STAMP)}, "clarify"),
    (COMMAND, {"path": "synthetic.txt"}, "denied"),
    (COMMAND, {"timeout": 9}, "denied"),
    (f"«{COMMAND}»", {}, "clarify"),
    (f"> {COMMAND}", {}, "clarify"),
    (f"    {COMMAND}", {}, "clarify"),
    (f"Пример:\n{COMMAND}", {}, "clarify"),
    (f"{COMMAND}\nЭто только пример.", {}, "clarify"),
    (f"{COMMAND} по журналам", {}, "clarify"),
    (f"Не надо: {COMMAND}", {}, "clarify"),
])
def test_indirect_or_extra_inputs_do_not_dispatch(tmp_path, engine, prompt, overrides, expected):
    chat = Chat("ordinary", tmp_path, prompt, {}, "current", sandbox="read-only")
    assert invoke(OwnerTool(None, None), chat, **overrides)["status"] == expected
    assert engine.calls == 0


def test_denies_non_owner_private_and_delegated_contexts(tmp_path, engine):
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current")
    tool = OwnerTool(None, None)
    args = dict(action="self_check", quote=COMMAND)
    assert asyncio.run(tool.execute(args)).error
    assert asyncio.run(tool.run(chat, args)) == {"status": "denied"}
    assert invoke(tool, Chat("ordinary", tmp_path, COMMAND, {}))["status"] == "denied"
    assert invoke(tool, Chat("sub-ordinary-1", tmp_path, COMMAND, {}, "current"))["status"] == "denied"
    team = Chat("ordinary", tmp_path, COMMAND, {}, "current", team=SimpleNamespace())
    assert invoke(tool, team)["status"] == "denied"
    private = SimpleNamespace(chat=chat, knowledge_enabled=False, view={}, model_actions=lambda: [])
    token = private_turn.set(private)
    try:
        assert "self_check" not in tool.definition().parameters["properties"]["action"]["enum"]
        assert invoke(tool, chat) == {"status": "denied"}
    finally:
        private_turn.reset(token)
    assert engine.calls == 0


@pytest.mark.parametrize("value,error", [
    ({"synthetic-private-key": "regression"}, None),
    ({"usage_24h": "synthetic-private-error"}, None),
    ({"usage_24h": ["regression"]}, None),
    (None, None),
    ({}, ValueError("synthetic-private-error")),
])
def test_malformed_or_failed_engine_gives_no_raw_data_or_retry(tmp_path, engine, value, error):
    engine.result, engine.error = value, error
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current")
    assert invoke(tool, chat) == {"status": "unavailable"}
    assert invoke(tool, chat) == {"status": "already_run"}
    assert engine.calls == 1


def test_missing_engine_keeps_tool_available_without_retry(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "emrg.fork.self_checks", None)
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current")
    assert invoke(tool, chat) == {"status": "unavailable"}
    assert invoke(tool, chat) == {"status": "already_run"}
