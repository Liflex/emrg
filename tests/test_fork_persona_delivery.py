"""Synthetic delivery at the foreground owner's terminal-frame boundary."""
import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from emrg.fork.codex_client import CodexClient
from emrg.fork.persona_context import MAP_PREFIX, PRIVATE_REPLY
from emrg.fork.routes import Route
from tests.test_fork_native import Sink, desktop
from tests.test_fork_persona_context import ANSWER, EDIT, decision, event, stand


def persona_map(messages):
    raw, = [item["content"] for item in messages
            if isinstance(item.get("content"), str) and item["content"].startswith(MAP_PREFIX)]
    return json.loads(raw.removeprefix(MAP_PREFIX))


@pytest.mark.parametrize("boundary", ["current", "revoked", "reconnected"])
def test_private_terminal_frame_only_reaches_original_socket(desktop, tmp_path, monkeypatch, boundary):
    async def respond(request):
        return event(ANSWER)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    bystander = Sink()
    desktop._all_connections.add(bystander)
    desktop._session_subscribers[sid][bystander] = str(session.cwd)
    broadcast = desktop._broadcast

    async def intercept(session_id, frame):
        if frame.get("done") and frame.get("content") == PRIVATE_REPLY:
            if boundary == "revoked":
                persona = runtime.persona
                status = persona.handle(dict(action="status", sid=sid))
                assert persona.handle(dict(action="configure", enabled=False, rid="revoked-at-send",
                                           expected_generation=status["settings"]["generation"]))["status"] == "ok"
            elif boundary == "reconnected":
                desktop._all_connections.remove(ui)
                desktop._session_subscribers[sid].pop(ui)
                runtime.persona.forget_connection(ui)
            await broadcast(session_id, frame)
        await broadcast(session_id, frame)

    monkeypatch.setattr(desktop, "_broadcast", intercept)
    asyncio.run(run())
    visible = [frame for frame in ui.frames if ANSWER in repr(frame)]
    if boundary == "current":
        assert len(visible) == 1
        assert visible[0]["done"] and visible[0]["private_reply"]
        assert visible[0]["content"] == ANSWER and visible[0]["private_receipt"] == PRIVATE_REPLY
        assert runtime.persona.take_pair(sid, ui).answer == ANSWER
    else:
        assert visible == []
        assert runtime.persona.take_pair(sid, ui) is None
        if boundary == "revoked":
            assert any(frame.get("cancelled") for frame in ui.frames)
    assert ANSWER not in repr(bystander.frames)
    assert any(frame.get("done") and frame.get("content") == PRIVATE_REPLY for frame in bystander.frames)
    assert ANSWER not in repr(session._read_history())


@pytest.mark.parametrize("boundary", ["current", "profile", "document", "socket"])
def test_companion_reply_requires_exact_post_write_binding(desktop, tmp_path, monkeypatch, caplog, boundary):
    requests = []

    async def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) > 1:
            return event("Next synthetic answer")
        tool, = body["tools"]
        assert tool["function"]["parameters"]["properties"]["reply"]["type"] == "string"
        current = persona_map(body["messages"])
        return decision("persona_edit", document="SOUL", expected_snapshot=current["snapshot"],
                        expected_revision=current["documents"]["SOUL"]["revision"],
                        text=EDIT, reason="Synthetic", reply=ANSWER)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    bystander = Sink()
    desktop._all_connections.add(bystander)
    desktop._session_subscribers[sid][bystander] = str(session.cwd)
    broadcast = desktop._broadcast

    async def intercept(session_id, frame):
        if frame.get("done") and str(frame.get("content", "")).startswith("Личная запись сохранена."):
            if boundary == "profile":
                runtime.profiles.select("chat/" + sid, "beta", "same")
            elif boundary == "document":
                center = runtime.persona
                view = center.handle(dict(action="list", sid=sid))
                row = view["documents"]["MEMORY"]
                assert center.handle(dict(action="edit", sid=sid, document="MEMORY", text="New synthetic revision",
                                          reason="Concurrent edit", rid="late-edit", expected_revision=row["revision"],
                                          expected_snapshot=view["snapshot"]))["status"] == "ok"
            elif boundary == "socket":
                desktop._all_connections.remove(ui)
                desktop._session_subscribers[sid].pop(ui)
                runtime.persona.forget_connection(ui)
        await broadcast(session_id, frame)

    monkeypatch.setattr(desktop, "_broadcast", intercept)
    asyncio.run(run(prompt="Update SOUL, and answer the other question."))
    assert len(requests) == 1
    assert runtime.persona.handle(dict(action="get", sid=sid, document="SOUL"))["document"]["text"] == EDIT
    assert ANSWER not in repr(bystander.frames) and ANSWER not in caplog.text
    assert ANSWER not in repr(session._read_history())
    assert runtime.persona.take_pair(sid, ui) is None
    visible = [frame for frame in ui.frames if ANSWER in repr(frame)]
    if boundary == "current":
        frame, = visible
        assert frame["private_reply"] and frame["done"]
        assert frame["content"] == frame["private_receipt"] + "\n\n" + ANSWER
        asyncio.run(run(rid="next-turn"))
        assert ANSWER not in repr(requests[-1])
    else:
        assert visible == []
    assert any(frame.get("done") and str(frame.get("content", "")).startswith("Личная запись сохранена.")
               for frame in bystander.frames)


def test_codex_completed_answer_and_edit_companion_share_live_delivery(desktop, tmp_path, monkeypatch):
    calls = []
    prompt = "Update SOUL and answer my other question."

    async def unreachable(request):
        pytest.fail("The synthetic Codex route must not use HTTP")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, unreachable)
    sid = session.session_id
    center = runtime.persona
    runtime.profiles.save_codex(dict(id="managed", models=["synthetic-model"]), "synthetic-account",
                                {"synthetic-model": ["low"]})
    runtime.profiles.select("chat/" + sid, "managed", "synthetic-model")
    status = center.handle(dict(action="status", sid=sid))
    assert center.handle(dict(action="configure", sid=sid, enabled=True, self_edit=True,
                              recipient=status["recipient"], rid="codex-consent",
                              expected_generation=status["settings"]["generation"]))["status"] == "ok"
    monkeypatch.setattr(Route, "client", lambda route, profiles: CodexClient(route))
    original_send = ui.send

    async def approve(raw):
        await original_send(raw)
        frame = json.loads(raw)
        if frame.get("type") == "approval_request":
            assert frame["question"].startswith("Изменение личной записи SOUL\n")
            desktop._resolve_approval(dict(session_id=sid, request_id=frame["request_id"], approved=True), ui)

    monkeypatch.setattr(ui, "send", approve)

    class Rpc:
        async def identity(self):
            return "synthetic-account"

        async def start(self, model, base, instructions):
            assert model == "synthetic-model" and '"reply"' in instructions
            return "synthetic-thread"

        async def rpc(self, operation, **params):
            assert operation == "turn/start"
            calls.append(json.loads(params["input"][0]["text"]))
            if len(calls) == 1:
                final = dict(action="answer", arguments="{}", answer=ANSWER)
            else:
                current = persona_map(calls[-1])
                final = dict(action="emrg_local", answer="", arguments=json.dumps(dict(
                    action="persona_edit", document="SOUL", expected_snapshot=current["snapshot"],
                    expected_revision=current["documents"]["SOUL"]["revision"],
                    text=EDIT, reason="Synthetic", quote=prompt, reply="Synthetic companion answer",
                )))
            self.events = iter([
                ("item/completed", dict(item=dict(id="agent", type="agentMessage", text=json.dumps(final)))),
                ("turn/completed", dict(turn=dict(id="turn", status="completed"))),
            ])
            return dict(turn=dict(id="turn"))

        async def receive(self):
            method, details = next(self.events)
            return dict(method=method, params=dict(threadId="synthetic-thread", turnId="turn", **details))

    @asynccontextmanager
    async def connect():
        yield Rpc()

    monkeypatch.setattr("emrg.fork.codex_client.connect", connect)

    async def exercise():
        await run(rid="codex-answer")
        await run(rid="codex-edit", prompt=prompt)

    asyncio.run(exercise())
    assert len(calls) == 2 and ANSWER in repr(calls[1])
    assert sum(frame.get("type") == "approval_request" for frame in ui.frames) == 1
    first, second = [frame for frame in ui.frames if frame.get("private_reply")]
    assert first["content"] == ANSWER
    assert second["content"] == second["private_receipt"] + "\n\nSynthetic companion answer"
    assert "Synthetic companion answer" not in repr(session._read_history())
    assert center.take_pair(sid, ui) is None
