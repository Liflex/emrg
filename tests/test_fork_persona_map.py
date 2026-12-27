"""Private provider projections and native decisions on synthetic installations."""
import asyncio
import json

import pytest

from emrg.fork.persona_context import PRIVATE_REPLY, private_turn
from emrg.fork.routes import LocalClient
from emrg.fork.state import bind
from emrg.protocol import TaskRequest
from tests.test_fork_persona_context import _enable_knowledge, _scene_knowledge, decision, desktop, event, stand
from tests.test_fork_native import Sink


def _edit(center, sid, document, text, rid):
    view = center.handle(dict(action="list", sid=sid))
    result = center.handle(dict(action="edit", sid=sid, document=document, text=text,
                                reason="Synthetic", expected_revision=view["documents"][document]["revision"],
                                expected_snapshot=view["snapshot"], rid=rid))
    assert result["status"] == "ok"


def _configure(center, sid, enabled):
    view = center.handle(dict(action="status", sid=sid))
    result = center.handle(dict(action="configure", sid=sid, enabled=enabled, self_edit=True,
                                expected_generation=view["settings"]["generation"],
                                recipient=view["recipient"], rid="fixture-configure"))
    assert result["status"] == "ok"


def _map(body):
    message, = [item["content"] for item in body["messages"]
                if isinstance(item.get("content"), str) and item["content"].startswith("Local persona data:\n")]
    assert len(message.encode("utf-8")) < 8192
    return json.loads(message.partition("\n")[2])


def test_compact_map_uses_wire_byte_budgets_and_separates_knowledge(desktop, tmp_path, monkeypatch):
    payloads = []

    async def respond(request):
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return decision("persona_search", query="delivery date")
        if len(payloads) == 2:
            return decision("persona_get", document="MEMORY")
        return event("Synthetic reply")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    documents = {name: f"{name} start\n" + '\\"🪐\n' * 480 + f"{name} end"
                 for name in ("SOUL", "USER", "MEMORY", "TOOLS", "PROJECT")}
    for name, value in documents.items():
        _edit(center, sid, name, value, f"map-{name}")
    _scene_knowledge(center, sid, "OPTIONAL_DISABLED_RECORD", "disabled-record")

    asyncio.run(run())
    entries = _map(payloads[0])["documents"]
    assert set(entries) == set(documents)
    for name, row in entries.items():
        assert row["text"].startswith(f"{name} start")
        assert row["truncated"] is True
        assert documents[name].startswith(row["text"])
        assert row["revision"]
    assert _map(payloads[0])["knowledge_enabled"] is False
    actions = payloads[0]["tools"][0]["function"]["parameters"]["properties"]["action"]["enum"]
    assert "persona_search" not in actions and "persona_get" in actions
    assert "OPTIONAL_DISABLED_RECORD" not in repr(payloads)
    denied, = [json.loads(row["content"]) for row in payloads[1]["messages"] if row["role"] == "tool"]
    assert denied == {"status": "disabled"}
    retrieved = [json.loads(row["content"]) for row in payloads[-1]["messages"] if row["role"] == "tool"][-1]
    assert retrieved["document"]["text"] == documents["MEMORY"]


def test_default_grant_cannot_disclose_project_data_or_project_knowledge(desktop, tmp_path, monkeypatch):
    payloads = []

    async def respond(request):
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return decision("persona_get", document="PROJECT")
        if len(payloads) == 2:
            return decision("persona_search", query="delivery date")
        return event("Synthetic reply")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    _edit(center, sid, "PROJECT", "SCOPED_PERSONA_CANARY", "project-edition")
    _scene_knowledge(center, sid, "SCOPED_KNOWLEDGE_CANARY", "project-record")
    _scene_knowledge(center, None, "GLOBAL_KNOWLEDGE_CANARY", "global-record")
    _configure(center, None, True)
    assert _enable_knowledge(center, None, rid="enable-search")["status"] == "ok"
    assert center.handle(dict(action="status", sid=sid)).get("authorization_scope") == "installation"

    asyncio.run(run())
    assert "PROJECT" not in _map(payloads[0])["documents"]
    assert "SCOPED_PERSONA_CANARY" not in repr(payloads)
    assert "SCOPED_KNOWLEDGE_CANARY" not in repr(payloads)
    assert "GLOBAL_KNOWLEDGE_CANARY" in repr(payloads[-1])


def test_native_decisions_pin_shared_store_snapshot_to_registered_scope(desktop, tmp_path, monkeypatch):
    async def respond(_):
        return event("Unused")

    runtime, session, _, _ = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    other = tmp_path / "other" / session.cwd.name
    other.mkdir(parents=True)
    bind(runtime.db, "other", other)
    desktop._get_or_create_session("other-persona", other)
    seen = center.handle(dict(action="list", topic="knowledge", sid=sid))
    docs = center.handle(dict(action="list", sid=sid))
    revision = docs["documents"]["USER"]["revision"]
    edit = dict(action="edit", topic="knowledge", subject="sample", value="synthetic", reason="Fixture",
                expected_snapshot=seen["snapshot"], rid="scope-pinned-edit")
    old_history = dict(action="history", document="USER", revision=revision, expected_snapshot=docs["snapshot"])
    original = runtime.session_cwd
    monkeypatch.setattr(runtime, "session_cwd", lambda requested: str(other) if requested == sid else original(requested))
    assert center.handle(dict(edit, sid=sid)) == {"status": "stale"}
    assert center.handle(dict(old_history, sid=sid)) == {"status": "stale"}
    assert center.handle(dict(action="list", topic="knowledge", sid=sid))["records"] == []
    monkeypatch.setattr(runtime, "session_cwd", original)
    saved = center.handle(dict(edit, sid=sid))
    assert saved["status"] == "ok"
    assert center.handle(dict(edit, sid=sid)) == saved
    assert center.handle(dict(old_history, sid=sid))["snapshot"] == docs["snapshot"]


@pytest.mark.parametrize("boundary", ["same", "socket", "edit", "revoke", "route", "generation", "intervening", "history"])
def test_only_latest_delivered_pair_can_reach_next_private_request(desktop, tmp_path, monkeypatch, caplog, boundary):
    payloads = []
    private = "SYNTHETIC_LIVE_ONLY_PAIR"
    replies = [private, "Synthetic second reply", "Synthetic third reply"]

    async def respond(request):
        payloads.append(json.loads(request.content))
        return event(replies[len(payloads) - 1])

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id

    async def exercise():
        await run(prompt="Synthetic previous question", rid="previous")
        assert any(frame.get("content") == private for frame in ui.frames)
        if boundary == "socket":
            replacement = Sink()
            desktop._all_connections.discard(ui)
            desktop._all_connections.add(replacement)
            desktop._session_subscribers[sid] = {replacement: str(session.cwd)}
            request = TaskRequest(id="reopened", session_id=sid, cwd=str(session.cwd), prompt="Follow up")
            request.owner_input = True
            desktop._remember_owner_connection(session, request.id, replacement)
            await desktop._start_turn(session, request, replacement)
            return
        if boundary == "edit":
            _edit(center, sid, "MEMORY", "New map", "changed-map")
        if boundary == "revoke":
            _configure(center, sid, False)
            _configure(center, sid, True)
        if boundary == "route":
            runtime.profiles.select("chat/" + sid, "beta", "same")
            runtime.profiles.select("chat/" + sid, "alpha", "same")
        if boundary == "generation":
            runtime.generation += 1
        if boundary == "intervening":
            await run(prompt="Ordinary input", rid="ordinary", remember=False)
        if boundary == "history":
            read_history = session._read_history

            def edited_history():
                return [dict(row, content="Changed") if row.get("request_id") == "previous" else row
                        for row in read_history()]

            monkeypatch.setattr(session, "_read_history", edited_history)
        await run(prompt="Follow up", rid="next")
        if boundary == "same":
            await run(prompt="Follow up again", rid="third")

    asyncio.run(exercise())
    sent = payloads[1]["messages"]
    if boundary == "same":
        index, = [i for i, row in enumerate(sent) if row.get("content") == private]
        assert sent[index]["role"] == "assistant"
        assert sent[index - 1]["role"] == "user" and "Synthetic previous question" in sent[index - 1]["content"]
        assert private not in repr(payloads[-1]) and replies[1] in repr(payloads[-1])
    else:
        assert private not in repr(payloads)
    assert private not in caplog.text
    assert all(private.encode() not in path.read_bytes() for path in session.dir_path.rglob("*") if path.is_file())
    assert any(row.get("content") == PRIVATE_REPLY for row in session._read_history())


@pytest.mark.parametrize("after_projection", [False, True])
def test_previous_exchange_rechecks_knowledge(desktop, tmp_path, monkeypatch, after_projection):
    payloads = []
    private = "SYNTHETIC_KNOWLEDGE_PAIR"

    async def respond(request):
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return decision("persona_search", query="delivery date")
        return event(private)

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    assert _enable_knowledge(center, sid, rid="recall-enabled")["status"] == "ok"
    _scene_knowledge(center, sid, "SYNTHETIC_RECALL_FOR_PAIR", "recall-record")

    def disable():
        now = center.knowledge.settings()
        assert center.knowledge.configure(enabled=False, expected_generation=now["generation"],
                                          request_id="recall-disabled")["status"] == "ok"

    get_client = LocalClient._get_client

    async def revoke_after_projection(client):
        if private_turn.get().replay_at is not None:
            disable()
        return await get_client(client)

    async def exercise():
        await run(rid="recall-previous")
        if after_projection:
            monkeypatch.setattr(LocalClient, "_get_client", revoke_after_projection)
        else:
            disable()
        await run(rid="recall-new")

    asyncio.run(exercise())
    assert len(payloads) == (2 if after_projection else 3)
    assert private not in repr(payloads[-1])
    assert any(frame.get("request_id") == "recall-new" and frame.get("cancelled") for frame in ui.frames) is after_projection


def test_knowledge_opt_in_checks_displayed_recipient_and_persona_generation(desktop, tmp_path, monkeypatch):
    async def respond(_):
        return event("Unused")

    runtime, session, _, _ = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    status = lambda: center.handle(dict(action="status", sid=sid))
    view = status()
    enable = dict(action="configure", topic="knowledge", enabled=True, sid=sid, rid="enable-recall",
                  expected_generation=view["knowledge"]["generation"], recipient=view["recipient"],
                  expected_persona_generation=view["settings"]["generation"])
    assert center.handle({k: v for k, v in enable.items() if k != "recipient"}) == {"status": "stale"}
    runtime.profiles.select("chat/" + sid, "beta", "same")
    assert center.handle(enable) == {"status": "stale"}
    runtime.profiles.select("chat/" + sid, "alpha", "same")
    assert center.handle(enable) == {"status": "stale"}
    _configure(center, None, True)
    view = status()
    assert view["authorization_scope"] == "installation"
    assert center.handle(dict(enable, recipient=view["recipient"],
                              expected_persona_generation=view["settings"]["generation"])) == {"status": "stale"}
    _configure(center, sid, True)
    view = status()
    assert view["authorization_scope"] == "project"
    assert center.handle(dict(enable, recipient=view["recipient"],
                              expected_persona_generation=view["settings"]["generation"]))["status"] == "ok"
    _configure(center, sid, False)
    assert center.handle(dict(action="configure", topic="knowledge", sid="unregistered", enabled=False,
                              expected_generation=center.knowledge.settings()["generation"],
                              rid="disable-recall"))["status"] == "ok"


def test_native_erasure_requires_the_scope_pinned_preview(desktop, tmp_path, monkeypatch):
    async def respond(_):
        return event("Unused")

    runtime, session, _, _ = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    current = center.handle(dict(action="get", sid=sid, document="SOUL"))
    base = dict(sid=sid, document="SOUL", expected_snapshot=current["snapshot"],
                expected_revision=current["document"]["revision"])
    preview = center.handle(dict(action="get", preview="erase", **base))
    assert preview["affected"][-1]["document"] == "SOUL"
    erase = dict(action="erase", reason="Synthetic erasure", rid="native-erase", **base)
    assert center.handle(erase) == {"status": "confirmation_required"}
    assert center.handle(dict(erase, expected_erasure="0" * 64)) == {"status": "stale"}

    other = tmp_path / "other" / session.cwd.name
    other.mkdir(parents=True)
    monkeypatch.setattr(runtime, "session_cwd", lambda _: other)
    assert center.handle(dict(erase, expected_erasure=preview["erasure"])) == {"status": "stale"}
    monkeypatch.setattr(runtime, "session_cwd", desktop._canonical_session_cwd)
    # The read in the rebound project can seed its PROJECT and advance the journal snapshot.
    current = center.handle(dict(action="get", sid=sid, document="SOUL"))
    base["expected_snapshot"] = current["snapshot"]
    fresh = center.handle(dict(action="get", preview="erase", **base))
    assert center.handle(dict(erase, expected_snapshot=current["snapshot"],
                              expected_erasure=fresh["erasure"]))["status"] == "ok"
    assert center.handle(dict(action="get", sid=sid, document="SOUL"))["document"]["text"] is None


@pytest.mark.parametrize("save", ["edit", "adopt", "discard"])
def test_equivalent_persona_save_keeps_erasure_in_the_next_projection(desktop, tmp_path, monkeypatch, save):
    payloads = []
    sentinel = "SYNTHETIC_ERASURE_DEPENDENCY"
    text = f"Synthetic note\n{sentinel}"

    async def respond(request):
        body = json.loads(request.content)
        payloads.append(body)
        if len(payloads) == 1:
            view = _map(body)
            assert view["documents"]["USER"]["text"] == sentinel
            return decision("persona_edit", document="MEMORY", text=text, reason="Synthetic",
                            expected_revision=view["documents"]["MEMORY"]["revision"],
                            expected_snapshot=view["snapshot"])
        return event("Synthetic reply")

    runtime, session, _, run = stand(desktop, tmp_path, monkeypatch, respond)
    center, sid = runtime.persona, session.session_id
    _edit(center, sid, "USER", sentinel, "source-edition")
    asyncio.run(run(rid="derive-memory"))
    memory = center.handle(dict(action="get", sid=sid, document="MEMORY"))["document"]
    assert (memory["text"], memory["source"]) == (text, "agent")

    normalized_equivalent = text.replace("\n", "\r\n")
    options = dict(text=normalized_equivalent)
    if save != "edit":
        external = normalized_equivalent if save == "adopt" else "Unapproved external contents"
        center.persona._path("MEMORY").write_bytes(external.encode("utf-8-sig"))
        current = center.handle(dict(action="get", sid=sid, document="MEMORY"))["document"]
        options = dict(expected_external=current["external_revision"], accept=save == "adopt")

    current = center.handle(dict(action="list", sid=sid))
    saved = center.handle(dict(action="edit", sid=sid, document="MEMORY", rid="owner-save",
                               expected_revision=memory["revision"], reason="Synthetic save",
                               expected_snapshot=current["snapshot"], **options))
    assert saved["status"] == "ok"
    current = center.handle(dict(action="list", sid=sid))
    base = dict(sid=sid, document="USER", expected_snapshot=current["snapshot"],
                expected_revision=current["documents"]["USER"]["revision"])
    preview = center.handle(dict(action="get", preview="erase", **base))
    memory_plan, = [row for row in preview["affected"] if row["document"] == "MEMORY"]
    assert memory_plan == dict(document="MEMORY", removes_current=True,
                               revisions=[memory["revision"], saved["revision"]])
    assert center.handle(dict(action="erase", reason="Synthetic", rid="erase-source",
                              expected_erasure=preview["erasure"], **base))["status"] == "ok"
    assert not center.persona._path("MEMORY").exists()
    assert sentinel not in center.persona._journal.read_text(encoding="utf-8")
    asyncio.run(run(rid="project-after-erase"))
    projection = _map(payloads[-1])
    assert projection["knowledge_enabled"] is False
    assert projection["documents"]["MEMORY"]["text"] is None
    assert sentinel not in repr(payloads[-1])
