import asyncio
import json

import httpx
import pytest

from emrg.config import LlmConfig
from emrg.server import llm


def _sse(delta, finish_reason=None):
    chunk = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
    return f"data: {json.dumps(chunk)}\n\n".encode()


_DONE = b"data: [DONE]\n\n"
_FINISHED = _sse({"content": "complete"}) + _sse({}, "stop") + _DONE


@pytest.fixture
def stream(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BASE_DELAY", 0)

    def run(*bodies):
        responses = iter(bodies)
        request_count = 0
        chunks = []

        def respond(request):
            nonlocal request_count
            request_count += 1
            return httpx.Response(200, content=next(responses))

        async def consume():
            client = llm.LlmClient(LlmConfig(model="test-model", base_url="https://example.invalid/v1"))
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond), trust_env=False, timeout=1.0,
            ) as http_client:
                client._client = http_client
                async for chunk in client.chat_stream([{"role": "user", "content": "hi"}]):
                    chunks.append(chunk)

        try:
            asyncio.run(consume())
        except RuntimeError as error:
            return request_count, chunks, error
        return request_count, chunks, None

    return run


@pytest.mark.parametrize("tail", [b"", b"data: {broken\n\n", _DONE], ids=["eof", "malformed", "done"])
@pytest.mark.parametrize(
    "delta",
    [
        {"content": "partial"},
        {"tool_calls": [{
            "index": 0,
            "id": "call_test",
            "function": {"name": "lookup", "arguments": '{"query":'},
        }]},
        {"role": "assistant"},
    ],
    ids=["text", "tool-fragment", "role-only"],
)
def test_incomplete_stream_after_delta_is_not_retried(stream, delta, tail):
    requests, chunks, error = stream(_sse(delta) + tail, _FINISHED)

    assert requests == 1
    assert len(chunks) == 1
    assert chunks[0]["content"] == delta.get("content")
    assert chunks[0]["tool_calls"] == delta.get("tool_calls")
    assert chunks[0]["finish_reason"] is None
    assert str(error) == "LLM stream ended without finish_reason"


@pytest.mark.parametrize("prefix", [(), (b"",)], ids=["finished", "empty-then-retry"])
def test_stream_can_finish(stream, prefix):
    requests, chunks, error = stream(*prefix, _FINISHED)

    assert requests == len(prefix) + 1
    assert [(chunk["content"], chunk["finish_reason"]) for chunk in chunks] == [
        ("complete", None),
        (None, "stop"),
    ]
    assert error is None
