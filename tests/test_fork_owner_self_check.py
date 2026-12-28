import asyncio
from importlib.util import find_spec
import json
import sys
from types import SimpleNamespace

import pytest

from emrg.fork.owner import Chat, OwnerTool, private_turn, standalone, turn
from emrg.session import stamped_user_text
from tests.test_fork_persona_context import decision, desktop, event, stand
from tests.test_fork_trees import repository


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
                     "persona_revert": "regression", "reflection_off": "regression",
                     "cancel_scope": "unavailable", "task_replay": "regression"}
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
    assert "emrg/fork/self_checks.py" in findings["task_replay"]["paths"]
    assert all(set(fields) == {"status", "paths", "expected", "verify"}
               and fields["expected"] and fields["verify"] for fields in findings.values())
    assert engine.calls == 2


@pytest.mark.parametrize("sandbox", ["read-only", "workspace-write", "danger-full-access", None])
def test_ordinary_chat_accepts_the_model_facing_timestamp(tmp_path, engine, sandbox):
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, COMMAND, {}, "current", sandbox=sandbox)
    quote = stamped_user_text(COMMAND, STAMP)
    assert quote == f"[2026-12-29 01:22] {COMMAND}"
    assert invoke(tool, chat, quote=quote) == {"status": "ok", "findings": {}}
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

    path = "emrg/fork/sample.py"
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
    missing_turn_checks = find_spec("emrg.fork.turn_checks") is None
    expected_status = "findings" if missing_turn_checks else "ok"
    assert [row["status"] for row in tool_results[:4]] == ["denied", expected_status, "already_run", "denied"]
    assert {key: fields["status"] for key, fields in tool_results[1]["findings"].items()} == (
        {"cancel_scope": "unavailable", "task_replay": "unavailable"} if missing_turn_checks else {}
    )
    assert tool_results[4]["paths"] == ["owned.py"]
    assert tool_results[5]["content"] == "original"
    card, = runtime.cards.all()
    assert tool_results[6]["id"] == card["id"]
    assert card["authorized"] == [path] and card["checks"]["ok"] and not card["applications"]
    assert git(runtime.repo, "rev-parse", "HEAD") == base and not (runtime.repo / path).exists()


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
