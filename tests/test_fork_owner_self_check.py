import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from emrg.fork.owner import Chat, OwnerTool, private_turn, standalone, turn
from emrg.session import stamped_user_text


COMMAND = "Проведи самопроверку EMRG"
STAMP = "2026-12-29T01:22:00"


@pytest.fixture
def engine(monkeypatch):
    state = SimpleNamespace(calls=0, result={}, error=None)

    class SelfChecks:
        async def run(self):
            state.calls += 1
            if state.error:
                raise state.error
            return state.result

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


def test_fresh_checks_in_ordinary_chat_without_runtime_or_approval(tmp_path, engine):
    tool = OwnerTool(None, None)
    actions = tool.definition().parameters["properties"]["action"]["enum"]
    assert "self_check" in actions and standalone(COMMAND)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "first")
    assert invoke(tool, chat) == {"status": "ok", "findings": {}}
    assert invoke(tool, chat) == {"status": "already_run"}
    assert engine.calls == 1

    engine.result = {"usage_24h": "regression", "persona_history": "unavailable",
                     "persona_revert": "regression"}
    fresh = Chat("ordinary", tmp_path, "Разбери диагностику EMRG.", {}, "second")
    assert invoke(tool, fresh) == {"status": "findings", "findings": {
        "usage_24h": {"status": "regression", "paths": ["emrg/server/usage_ledger.py"]},
        "persona_history": {"status": "unavailable", "paths": [
            "emrg/fork/native.py", "emrg/fork/persona_context.py"]},
        "persona_revert": {"status": "regression", "paths": ["emrg/fork/persona_context.py"]},
    }}
    assert engine.calls == 2


def test_read_only_chat_accepts_the_model_facing_timestamp(tmp_path, engine):
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current", sandbox="read-only")
    quote = stamped_user_text(COMMAND, STAMP)
    assert quote == f"[2026-12-29 01:22] {COMMAND}"
    assert invoke(tool, chat, quote=quote) == {"status": "ok", "findings": {}}
    assert invoke(tool, chat) == {"status": "already_run"}
    assert engine.calls == 1


def test_timestamp_compatibility_requires_read_only_sandbox(tmp_path, engine):
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current", sandbox="workspace-write")
    assert invoke(OwnerTool(None, None), chat, quote=stamped_user_text(COMMAND, STAMP))["status"] == "clarify"
    assert engine.calls == 0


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
