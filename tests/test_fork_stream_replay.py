import asyncio
import inspect
import json
from textwrap import dedent
from types import SimpleNamespace

import pytest

from emrg.fork import observations, self_checks
from emrg.fork.owner import Chat, OwnerTool, turn
from emrg.server.llm import LlmClient


def _variant(old, new):
    method = LlmClient.chat_stream
    source = dedent(inspect.getsource(method))
    assert source.count(old) == 1
    scope = dict(method.__globals__)
    exec(compile(source.replace(old, new), "<synthetic chat_stream>", "exec"), scope)
    return scope[method.__name__]


def test_stream_replay_passes_in_the_default_self_check_batch():
    assert "stream_replay" in self_checks.SELF_CHECKS
    assert asyncio.run(self_checks._evaluate_with_case("stream_replay")) == (None, None)
    assert "stream_replay" not in asyncio.run(self_checks.SelfChecks().run())


@pytest.mark.parametrize("guard", [
    "False", "yielded_delta and not tc_by_index", "yielded_delta and not content_parts",
], ids=["guard-removed", "tool-only-replays", "text-only-replays"])
def test_stream_replay_catches_duplicate_requests_after_a_fragment(guard):
    method = _variant("if yielded_delta:\n            raise last_error", f"if {guard}:\n            raise last_error")
    assert asyncio.run(self_checks._stream_replay(method)) is False


@pytest.mark.parametrize(("old", "new"), [
    ("if yielded_delta:\n            raise last_error", "if True:\n            raise last_error"),
    ("if finish:\n", 'if finish == "tool_calls":\n'),
    ('"LLM stream ended without finish_reason"', '"unexpected failure"'),
], ids=["empty-retry-prevented", "valid-finish-lost", "unexpected-error"])
def test_stream_replay_is_unavailable_without_a_valid_control_or_eof_contract(old, new):
    assert asyncio.run(self_checks._stream_replay(_variant(old, new))) is None


@pytest.mark.parametrize("outcome", ["regression", "unavailable"])
def test_stream_replay_finding_exposes_only_fixed_source_guidance(tmp_path, outcome):
    async def report():
        return {"stream_replay": outcome}, {"stream_replay": "synthetic private details"}

    tool = OwnerTool(None, None)
    tool._self_checks = SimpleNamespace(run_with_cases=report)
    command = "Проведи самопроверку EMRG"
    token = turn.set(Chat("synthetic", tmp_path, command, {}, "synthetic-request"))
    try:
        result = asyncio.run(tool.execute(dict(action="self_check", quote=command)))
    finally:
        turn.reset(token)

    payload = json.loads(result.content)
    assert payload["status"] == "findings" and payload["edits"] is False
    finding = payload["findings"]["stream_replay"]
    assert finding["status"] == outcome and finding["source"] == "LlmClient.chat_stream"
    assert finding["paths"][0] == "emrg/server/llm.py"
    assert finding["fixture"] == "emrg/fork/self_checks.py::_stream_replay"
    assert "yielded_delta" in finding["verify"] and "local approval" in finding["verify"]
    assert "case" not in finding and "synthetic private details" not in result.content


def test_stream_replay_observation_keeps_only_the_allowlisted_outcome(tmp_path):
    observations.configure(tmp_path, "local", 100)
    assert not observations.emit_self_checks(tmp_path, {"stream_replay": "fragment"},
                                             generation=1, version="abcdef0", now=101)
    assert observations.emit_self_checks(tmp_path, {"stream_replay": "regression"},
                                         generation=1, version="abcdef0", now=101)
    event, = observations.recent(tmp_path)
    assert (event["operation"], event["outcome"]) == ("stream_replay", "regression")
    assert observations.scenario(event) is None
