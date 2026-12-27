"""Synthetic private turns through the native server and real HTTP serialization."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

from emrg.fork.codex_client import CodexClient
from emrg.fork.instance import Runtime
from emrg.fork.knowledge import KnowledgeProxy
from emrg.fork.knowledge_adapters import TermsRetriever
from emrg.fork.persona_context import PersonaCenter
from emrg.fork.routes import LocalClient, Route
from emrg.fork.state import bind
from emrg.protocol import TaskRequest
from tests.test_fork_native import Sink, desktop, models


SOUL = "SYNTHETIC_SOUL_27"
EDIT = "SYNTHETIC_EDIT_27"
ANSWER = "SYNTHETIC_ANSWER_27"
KNOWLEDGE = "SYNTHETIC_KNOWLEDGE_27"
OTHER_PROJECT = "SYNTHETIC_OTHER_PROJECT_27"
LEGACY = "SYNTHETIC_LEGACY_CONTEXT_27"


def event(content=None, *, finish="stop", calls=None):
    delta = {"content": content, "tool_calls": calls or []}
    body = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return httpx.Response(200, text="data: " + json.dumps(body) + "\n\n")


def decision(action, **args):
    return event(finish="tool_calls", calls=[{
        "index": 0, "id": "provider-id", "type": "function",
        "function": {"name": "emrg_local", "arguments": json.dumps(dict(action=action, **args))},
    }])


def stand(desktop, tmp_path, monkeypatch, respond):
    runtime = desktop.runtime
    models(runtime.profiles)
    runtime.session_cwd = desktop._canonical_session_cwd
    runtime.persona = PersonaCenter(runtime)
    cwd = tmp_path / "synthetic-project"
    cwd.mkdir()
    bind(runtime.db, "synthetic", cwd)
    session = desktop._get_or_create_session("persona-fixture", cwd)
    sid = session.session_id
    ui = Sink()
    desktop._all_connections.add(ui)
    desktop._session_subscribers[sid] = {ui: str(cwd)}
    def fake_client(route, profiles):
        assert route.kind == "http"
        from emrg.config import LlmConfig
        client = LocalClient(LlmConfig(base_url=route.url, model=route.model))
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        return client

    monkeypatch.setattr(Route, "client", fake_client)
    center = runtime.persona
    view = center.handle({"action": "list", "sid": sid})
    soul = view["documents"]["SOUL"]
    result = center.handle({"action": "edit", "sid": sid, "document": "SOUL",
                            "expected_revision": soul["revision"], "expected_snapshot": view["snapshot"],
                            "text": SOUL, "reason": "Synthetic", "rid": "fixture-edit"})
    assert result["status"] == "ok"
    status = center.handle({"action": "status", "sid": sid})
    configured = center.handle({"action": "configure", "sid": sid, "enabled": True, "self_edit": True,
                                "recipient": status["recipient"], "rid": "fixture-enable",
                                "expected_generation": status["settings"]["generation"]})
    assert configured["status"] == "ok"

    async def run(*, owner=True, prompt="Reflect on your approach.", rid="fixture-turn", remember=True,
                  scheduled_route=None):
        req = TaskRequest(id=rid, session_id=sid, cwd=str(cwd), prompt=prompt)
        req.owner_input = owner
        if remember:
            desktop._remember_owner_connection(session, req.id, ui)
        await desktop._start_turn(session, req, ui, scheduled_route=scheduled_route)
        await asyncio.sleep(0)

    return runtime, session, ui, run


def test_native_private_write_before_history_boundary(desktop, tmp_path, monkeypatch, caplog):
    calls = []

    async def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert SOUL in request.content.decode()
        if len(calls) == 1:
            return decision("persona_get", document="SOUL")
        result = json.loads(next(m["content"] for m in body["messages"] if m["role"] == "tool"))
        row = result["document"]
        return decision("persona_edit", document="SOUL", expected_revision=row["revision"],
                        expected_snapshot=result["snapshot"], text=EDIT, reason="Synthetic", intent=EDIT)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    asyncio.run(run())
    assert len(calls) == 2
    assert [entry["function"]["name"] for entry in calls[0]["tools"]] == ["emrg_local"]
    assert runtime.persona.handle({"action": "get", "sid": session.session_id,
                                  "document": "SOUL"})["document"]["text"] == EDIT
    for path in session.dir_path.rglob("*"):
        if path.is_file():
            contents = path.read_bytes()
            assert SOUL.encode() not in contents and EDIT.encode() not in contents, path.name
    assert all(SOUL not in json.dumps(frame) and EDIT not in json.dumps(frame) for frame in ui.frames)
    assert SOUL not in caplog.text and EDIT not in caplog.text


def test_private_late_response_is_not_displayed(desktop, tmp_path, monkeypatch, caplog):
    statuses = []

    async def respond(request):
        assert SOUL in request.content.decode()
        status = runtime.persona.handle({"action": "status", "sid": session.session_id})
        statuses.append(runtime.persona.handle({"action": "configure", "enabled": False, "rid": "off",
                                                "expected_generation": status["settings"]["generation"]}))
        return event(ANSWER)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    asyncio.run(run())
    assert statuses[0]["status"] == "ok"
    assert ANSWER not in json.dumps(ui.frames)
    assert ANSWER not in caplog.text
    assert all(ANSWER.encode() not in p.read_bytes() for p in session.dir_path.rglob("*") if p.is_file())


def _wire(request):
    return request.content.decode("utf-8")


def _scene_knowledge(center, sid, value, rid):
    view = center.handle(dict(action="list", topic="knowledge", sid=sid))
    result = center.handle(dict(action="edit", topic="knowledge", sid=sid, rid=rid,
                                subject="delivery date", value=value, reason="Synthetic",
                                expected_snapshot=view["snapshot"]))
    assert result["status"] == "ok"


def _enable_knowledge(center, sid, rid="enable-knowledge", **options):
    status = center.handle(dict(action="status", sid=sid))
    return center.handle(dict(action="configure", topic="knowledge", sid=sid, enabled=True,
                              rid=rid, expected_generation=status["knowledge"]["generation"],
                              expected_persona_generation=status["settings"]["generation"],
                              recipient=status["recipient"], **options))


def test_knowledge_requires_its_own_grant_after_recipient_and_persona_changes(desktop, tmp_path, monkeypatch):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        return event("Synthetic reply")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    assert _enable_knowledge(center, sid)["status"] == "ok"
    assert center.handle(dict(action="status", sid=sid))["knowledge"]["enabled"] is True
    asyncio.run(run(rid="original"))
    assert "persona_search" in requests[-1]

    for provider in ("beta", "alpha"):
        runtime.profiles.select("chat/" + sid, provider, "same")
        status = center.handle(dict(action="status", sid=sid))
        assert center.handle(dict(action="configure", sid=sid, enabled=True, self_edit=True,
                                  expected_generation=status["settings"]["generation"],
                                  recipient=status["recipient"], rid=f"regrant-{provider}"))["status"] == "ok"
        assert center.handle(dict(action="status", sid=sid))["knowledge"]["enabled"] is False
        asyncio.run(run(rid=f"persona-only-{provider}"))
        assert "persona_search" not in requests[-1]

    assert _enable_knowledge(center, sid, rid="knowledge-again")["status"] == "ok"
    asyncio.run(run(rid="separate-grant"))
    assert "persona_search" in requests[-1]
    runtime.generation += 1
    assert center.handle(dict(action="status", sid=sid))["knowledge"]["enabled"] is False
    asyncio.run(run(rid="new-runtime-generation"))
    assert "persona_search" not in requests[-1]


def test_restarted_controller_cannot_reuse_previous_knowledge_consent(desktop, tmp_path, monkeypatch):
    async def respond(_):
        return event("Unused")

    runtime, session, _, _ = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    assert _enable_knowledge(runtime.persona, sid)["status"] == "ok"
    restarted = PersonaCenter(runtime)
    status = restarted.handle(dict(action="status", sid=sid))
    assert status["authorized"] and status["knowledge"]["enabled"] is False
    assert _enable_knowledge(restarted, sid, rid="after-restart")["status"] == "ok"
    assert restarted.handle(dict(action="status", sid=sid))["knowledge"]["enabled"] is True


def test_private_reads_keep_indices_and_write_batches_do_not_run(desktop, tmp_path, monkeypatch):
    requests = []

    def call(index, action, **args):
        return dict(index=index, id=f"test-{index}", type="function", function=dict(
            name="emrg_local", arguments=json.dumps(dict(action=action, **args))))

    async def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return event(finish="tool_calls", calls=[call(0, "persona_get", document="SOUL"),
                                                     call(1, "persona_get", document="PROJECT")])
        if len(requests) == 2:
            snapshot = turn_view["snapshot"]
            return event(finish="tool_calls", calls=[
                call(index, "persona_edit", document=name, text=EDIT, reason="Synthetic",
                     expected_revision=turn_view["documents"][name]["revision"], expected_snapshot=snapshot)
                for index, name in enumerate(("SOUL", "PROJECT"))])
        return event("Synthetic reply")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    turn_view = center.handle(dict(action="list", sid=sid))
    asyncio.run(run())
    reads = [json.loads(row["content"]) for row in requests[1]["messages"] if row["role"] == "tool"]
    assert [row["document"]["revision"] for row in reads] == [
        turn_view["documents"][name]["revision"] for name in ("SOUL", "PROJECT")]
    denied = [json.loads(row["content"]) for row in requests[2]["messages"] if row["role"] == "tool"]
    assert denied[-2:] == [{"status": "invalid"}, {"status": "invalid"}]
    assert center.handle(dict(action="list", sid=sid))["snapshot"] == turn_view["snapshot"]
    assert len(requests) == 3


def test_knowledge_cannot_be_saved_by_model_after_search_or_repeated_recall(desktop, tmp_path, monkeypatch):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        index = len(requests)
        if index == 1:
            return decision("persona_search", query="delivery date")
        if index in (2, 4, 6):
            assert KNOWLEDGE in requests[-1]
            return decision("persona_edit", document="PROJECT", text=KNOWLEDGE, reason="Synthetic",
                            expected_revision=before["documents"]["PROJECT"]["revision"],
                            expected_snapshot=before["snapshot"])
        return event(KNOWLEDGE)

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    assert _enable_knowledge(center, sid)["status"] == "ok"
    _scene_knowledge(center, sid, KNOWLEDGE, "taint-fixture")
    before = center.handle(dict(action="list", sid=sid))

    async def exercise():
        for rid in ("recall-source", "recall-copy", "recall-copy-again"):
            await run(rid=rid)
            assert center.handle(dict(action="list", sid=sid))["snapshot"] == before["snapshot"]

    asyncio.run(exercise())
    assert len(requests) == 7


def test_private_recall_is_reattached_only_to_current_route(desktop, tmp_path, monkeypatch, caplog):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        assert OTHER_PROJECT not in requests[-1]
        if len(requests) == 1:
            assert SOUL in requests[-1]
            assert KNOWLEDGE not in requests[-1]
            assert LEGACY not in requests[-1]
            return decision("persona_search", query="delivery date")
        if len(requests) == 2:
            messages = json.loads(request.content)["messages"]
            detail, = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
            assert detail["records"][0]["value"] == KNOWLEDGE
            assert LEGACY not in requests[-1]
            return event(ANSWER + KNOWLEDGE)
        assert request.url.host == "beta.invalid"
        assert all(marker not in requests[-1] for marker in (SOUL, KNOWLEDGE, ANSWER, OTHER_PROJECT))
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    center = runtime.persona
    session.append_message({"type": "context", "content": LEGACY})
    session.append_message({"type": "summary", "content": LEGACY})
    status = center.handle(dict(action="status", sid=sid))
    assert center.handle(dict(action="configure", topic="knowledge", sid=sid, enabled=True, retriever="cosine",
                              rid="knowledge-on", expected_generation=status["knowledge"]["generation"],
                              expected_persona_generation=status["settings"]["generation"],
                              recipient=status["recipient"]))["status"] == "ok"
    adapter = center.knowledge.settings()
    assert center.handle(dict(action="configure", topic="knowledge", store="sqlite",
                              rid="knowledge-sqlite", expected_generation=adapter["generation"]))["status"] == "ok"
    _scene_knowledge(center, sid, KNOWLEDGE, "kb-current")
    other = tmp_path / "other-project"
    other.mkdir()
    bind(runtime.db, "other", other)
    desktop._get_or_create_session("other-session", other)
    _scene_knowledge(center, "other-session", OTHER_PROJECT, "kb-other")

    secondary = Sink()
    desktop._all_connections.add(secondary)
    desktop._session_subscribers[sid][secondary] = str(session.cwd)

    async def exercise():
        await run()
        assert any(frame.get("content") == ANSWER + KNOWLEDGE for frame in ui.frames)
        assert KNOWLEDGE not in json.dumps(secondary.frames)
        runtime.profiles.select("chat/" + sid, "beta", "same")
        await run(rid="provider-switched")

    asyncio.run(exercise())
    assert len(requests) == 3
    for path in session.dir_path.rglob("*"):
        if path.is_file():
            contents = path.read_bytes()
            assert all(marker.encode() not in contents for marker in (SOUL, KNOWLEDGE, ANSWER)), path.name
    assert KNOWLEDGE not in caplog.text
    assert all(KNOWLEDGE not in frame.get("content", "") for frame in ui.frames if frame.get("type") == "tool_end")


@pytest.mark.parametrize("outcome", ["yes", "no", "different_document", "revoke"])
def test_user_change_exact_native_decision(desktop, tmp_path, monkeypatch, caplog, outcome):
    prompt = "Исправь предпочтения владельца."
    calls = []

    async def respond(request):
        calls.append(_wire(request))
        if len(calls) == 1:
            return decision("persona_get", document="USER")
        if len(calls) == 2:
            body = json.loads(request.content)
            result = json.loads(next(m["content"] for m in body["messages"] if m["role"] == "tool"))
            return decision("persona_edit", document="USER", expected_revision=result["document"]["revision"],
                            expected_snapshot=result["snapshot"], text=EDIT + "\u202e", reason="Synthetic", quote=prompt)
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    center = runtime.persona
    spy = Sink()
    desktop._all_connections.add(spy)
    desktop._session_subscribers[sid][spy] = str(session.cwd)
    original_send = ui.send

    async def decide(raw):
        await original_send(raw)
        frame = json.loads(raw)
        if frame.get("type") != "approval_request":
            return
        assert frame["question"].startswith("Изменение личной записи USER\n")
        assert "Предложение\n│ " + EDIT + r"\u202e" in frame["question"]
        assert "\u202e" not in frame["question"]
        response = dict(session_id=sid, request_id=frame["request_id"], approved=True)
        assert desktop._resolve_approval(response, spy) is False
        assert desktop._resolve_approval(dict(response, session_id="unrelated"), ui) is False
        if outcome == "different_document":
            view = center.handle({"action": "list", "sid": sid})
            saved = center.handle(dict(action="edit", sid=sid, document="TOOLS", text="changed separately",
                                       rid="concurrent-change", reason="Synthetic", expected_snapshot=view["snapshot"],
                                       expected_revision=view["documents"]["TOOLS"]["revision"]))
            assert saved["status"] == "ok"
        if outcome == "revoke":
            view = center.handle({"action": "status", "sid": sid})
            assert center.handle(dict(action="configure", enabled=False, rid="owner-revokes",
                                      expected_generation=view["settings"]["generation"]))["status"] == "ok"
        desktop._resolve_approval(dict(response, approved=outcome != "no"), ui)

    monkeypatch.setattr(ui, "send", decide)
    asyncio.run(run(prompt=prompt))
    assert any(frame.get("type") == "approval_request" for frame in ui.frames)
    assert not any(frame.get("type") == "approval_request" for frame in spy.frames)
    saved = center.handle(dict(action="get", sid=sid, document="USER"))["document"]["text"]
    assert (saved == EDIT + "\u202e") is (outcome == "yes")
    assert all(EDIT.encode() not in p.read_bytes() for p in session.dir_path.rglob("*") if p.is_file())
    assert EDIT not in caplog.text
    assert all(EDIT not in body for body in calls)
    assert len(calls) == (3 if outcome == "no" else 2)


@pytest.mark.parametrize("revoke", [False, True])
def test_http_retry_validates_recipient_and_ignores_echo(desktop, tmp_path, monkeypatch, caplog, revoke):
    from emrg.server import llm

    monkeypatch.setattr(llm, "RETRY_BASE_DELAY", 0.02)
    requests = []

    def switch():
        if revoke:
            runtime.profiles.select("chat/" + session.session_id, "beta", "same")

    async def respond(request):
        requests.append(_wire(request))
        assert SOUL in requests[-1]
        if len(requests) == 1:
            # Run after the first response has been classified and before the retry.
            asyncio.get_running_loop().call_later(0.005, switch)
            return httpx.Response(503, text=SOUL + EDIT)
        return event(ANSWER)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    asyncio.run(run())
    assert len(requests) == (1 if revoke else 2)
    assert any(frame.get("content") == ANSWER for frame in ui.frames) is not revoke
    assert SOUL not in caplog.text and EDIT not in caplog.text


def test_provider_drift_before_first_send_does_not_fall_back(desktop, tmp_path, monkeypatch):
    async def respond(request):
        pytest.fail("A turn frozen to the old route must not be sent")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    original_bind = desktop._bind

    @asynccontextmanager
    async def reselect_before_send(current):
        async with original_bind(current):
            runtime.profiles.select("chat/" + session.session_id, "beta", "same")
            yield

    monkeypatch.setattr(desktop, "_bind", reselect_before_send)
    asyncio.run(run())
    assert any(frame.get("done") and frame.get("cancelled") for frame in ui.frames)


def test_deleted_or_rebound_project_cannot_reuse_consent(desktop, tmp_path, monkeypatch):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    center = runtime.persona
    previous_project = center.project(sid)
    session.cwd.rename(tmp_path / "moved")
    session.cwd.mkdir()
    assert center.project(sid) != previous_project
    assert not center.handle(dict(action="status", sid=sid))["authorized"]
    asyncio.run(run())
    assert len(requests) == 1 and SOUL not in requests[0]


def test_scheduled_non_owner_or_unregistered_request_never_gets_persona(desktop, tmp_path, monkeypatch):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)

    async def exercise():
        await run(rid="scheduled", scheduled_route=runtime.persona.route(session.session_id))
        await run(rid="untrusted-foreground", owner=False)
        await run(rid="reconstructed-input", remember=False)

    asyncio.run(exercise())
    assert len(requests) == 3
    assert all(SOUL not in body and "persona_get" not in body for body in requests)


def test_replayed_request_cannot_repeat_persona_callback(desktop, tmp_path, monkeypatch):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)

    async def exercise():
        await run()
        await run()

    asyncio.run(exercise())
    assert len(requests) == 2
    assert SOUL in requests[0] and SOUL not in requests[1]
    assert "persona_get" not in requests[1]


def test_unapproved_provider_decision_is_redacted_before_dispatch(desktop, tmp_path, monkeypatch, caplog):
    requests = []

    async def respond(request):
        requests.append(_wire(request))
        if len(requests) == 1:
            body = ('{"action":"p\\u0065rsona_edit","document":"SOUL","text":"' + EDIT
                    + '","intent":"' + EDIT + '"}')
            return event(finish="tool_calls", calls=[{
                "index": 0, "id": EDIT, "type": "function",
                "function": {"name": "emrg_local", "arguments": body},
            }])
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    runtime.profiles.select("chat/" + session.session_id, "beta", "same")
    asyncio.run(run())
    assert len(requests) == 2
    assert all(SOUL not in body and EDIT not in body for body in requests)
    assert EDIT not in json.dumps(ui.frames) and EDIT not in caplog.text
    assert all(EDIT.encode() not in p.read_bytes() for p in session.dir_path.rglob("*") if p.is_file())


def test_linked_session_metadata_cannot_confer_project_scope(desktop, tmp_path, monkeypatch):
    async def respond(_):
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id
    metadata = session.dir_path / "meta.json"
    saved = tmp_path / "linked-meta.json"
    os.link(metadata, saved)
    assert desktop._canonical_session_cwd(sid) is None
    assert runtime.persona.handle(dict(action="status", sid=sid))["status"] == "invalid"


def test_codex_rechecks_after_thread_start_before_private_turn(monkeypatch):
    route = Route("codex", "synthetic-model", "", "", 100000, False, kind="codex", account="synthetic-account")
    active = True
    operations = []

    class Rpc:
        async def identity(self):
            return "synthetic-account"

        async def start(self, model, base, instructions):
            nonlocal active
            operations.append("thread/start")
            active = False
            return "thread-fixture"

        async def rpc(self, operation, **params):
            operations.append(operation)
            pytest.fail("A revoked turn crossed the final Codex send boundary")

    @asynccontextmanager
    async def connect():
        yield Rpc()

    def guard():
        if not active:
            raise asyncio.CancelledError

    monkeypatch.setattr("emrg.fork.codex_client.connect", connect)

    async def exercise():
        with pytest.raises(asyncio.CancelledError):
            async for _ in CodexClient(route).chat_stream(
                    [{"role": "system", "content": "synthetic policy"}, {"role": "user", "content": SOUL}],
                    send_guard=guard):
                pytest.fail("A revoked turn produced an event")

    asyncio.run(exercise())
    assert operations == ["thread/start"]


def test_late_knowledge_result_never_crosses_send_or_storage(desktop, tmp_path, monkeypatch, caplog):
    entered, finish = Event(), Event()
    calls = []

    class Delayed(TermsRetriever):
        def rank(self, query, records, cancel, *, snapshot):
            entered.set()
            assert finish.wait(3)
            return super().rank(query, records, cancel, snapshot=snapshot)

    async def respond(request):
        calls.append(_wire(request))
        return decision("persona_search", query="delivery date")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center = runtime.persona
    center.knowledge = KnowledgeProxy(runtime.root, "local", retrievers={"delayed": Delayed()})
    assert _enable_knowledge(center, session.session_id, rid="delay-on", retriever="delayed")["status"] == "ok"
    _scene_knowledge(center, session.session_id, KNOWLEDGE, "delayed-fact")

    async def exercise():
        task = asyncio.create_task(run())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            settings = center.handle(dict(action="status", sid=session.session_id))["settings"]
            assert center.handle(dict(action="configure", enabled=False, rid="inflight-stop",
                                      expected_generation=settings["generation"]))["status"] == "ok"
        finally:
            finish.set()
        await task

    asyncio.run(exercise())
    assert len(calls) == 1 and KNOWLEDGE not in calls[0]
    assert KNOWLEDGE not in json.dumps(ui.frames) and KNOWLEDGE not in caplog.text
    assert all(KNOWLEDGE.encode() not in p.read_bytes() for p in session.dir_path.rglob("*") if p.is_file())


@pytest.mark.parametrize("authorized_quote", [False, True])
def test_factual_addition_requires_current_owner_instruction(desktop, tmp_path, monkeypatch, authorized_quote):
    prompt = "Запомни дату поставки."
    calls = []

    async def respond(request):
        calls.append(_wire(request))
        if len(calls) == 1:
            return decision("persona_remember", subject="Delivery Date", value=KNOWLEDGE,
                            reason="Synthetic", quote=prompt if authorized_quote else "Old approval")
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center = runtime.persona
    assert _enable_knowledge(center, session.session_id, rid="manual-knowledge")["status"] == "ok"
    original_send = ui.send

    async def decide(raw):
        await original_send(raw)
        frame = json.loads(raw)
        if frame.get("type") == "approval_request":
            assert frame["question"].startswith("Изменение записи знаний\n")
            assert KNOWLEDGE in frame["question"]
            assert "Тема — delivery date" in frame["question"]
            desktop._resolve_approval(dict(session_id=session.session_id, request_id=frame["request_id"],
                                           approved=True), ui)

    monkeypatch.setattr(ui, "send", decide)
    asyncio.run(run(prompt=prompt))
    records = center.handle(dict(action="list", topic="knowledge", sid=session.session_id))["records"]
    if authorized_quote:
        assert records[0]["source"] == "owner" and records[0]["value"] == KNOWLEDGE
        assert len(calls) == 1
    else:
        assert records == []
        assert len(calls) == 2 and KNOWLEDGE not in calls[1]
    assert all(KNOWLEDGE.encode() not in p.read_bytes() for p in session.dir_path.rglob("*") if p.is_file())


def test_bridge_checks_window_and_the_displayed_decision_generation():
    dispatched = []
    runtime = SimpleNamespace(quit=False, generation=7, journal=SimpleNamespace(
        current=lambda: {"generation": 7, "phase": "running"},
    ), activity=SimpleNamespace(draining=False), persona=SimpleNamespace(
        handle=lambda r: dispatched.append(r["action"]) or {"status": "ok"},
    ), window_busy=lambda: False)
    base = dict(op="persona", action="edit", window_generation=7, decision_generation=7)
    assert Runtime.handle(runtime, base)["status"] == "denied"
    assert Runtime.handle(runtime, dict(base, desktop=True, window_generation=6))["status"] == "stale"
    assert Runtime.handle(runtime, dict(base, desktop=True, decision_generation=6))["status"] == "stale"
    assert dispatched == []
    assert Runtime.handle(runtime, dict(base, desktop=True))["status"] == "ok"
    runtime.activity.draining = True
    assert Runtime.handle(runtime, dict(base, desktop=True))["status"] == "busy"
    revoke = dict(op="persona", desktop=True, window_generation=7, action="configure", enabled=False)
    assert Runtime.handle(runtime, revoke)["status"] == "ok"
    assert dispatched == ["edit", "configure"]
