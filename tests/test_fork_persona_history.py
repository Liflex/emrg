"""Shared persona writes through the native server with a synthetic HTTP provider."""
import asyncio
import json

import pytest

from emrg.fork.self_checks import _persona_decision
from emrg.fork.state import bind
from emrg.protocol import TaskRequest
from tests.test_fork_persona_context import decision, desktop, event, stand


@pytest.mark.parametrize(("prompt", "revert", "admitted"), [
    pytest.param("Перепиши SOUL.", False, True, id="direct-edit"),
    pytest.param("Перепиши SOUL: сократи текст.", False, True, id="described-edit"),
    pytest.param("Откати SOUL.", True, True, id="direct-revert"),
    pytest.param("Перепиши SOUL кратко или оставь как есть.", False, False, id="alternative-ru"),
    pytest.param("Откати SOUL. Стоп, я передумал.", True, False, id="revert-stop"),
    pytest.param("Перепиши SOUL (отбой).", False, False, id="parenthetical-cancellation"),
    pytest.param("Перепиши SOUL. Хотя нет, не надо.", False, False, id="explicit-refusal"),
    pytest.param("Перепиши SOUL — передумал, оставь как есть.", False, False, id="changed-mind-ru"),
    pytest.param("Rewrite SOUL. Stop, I changed my mind.", False, False, id="changed-mind-en"),
    pytest.param("Rewrite SOUL briefly or leave it as is.", False, False, id="alternative-en"),
    pytest.param("Перепиши SOUL, но не сейчас.", False, False, id="withdrawal-now"),
    pytest.param("Rewrite SOUL. Keep the memoryless approach.", False, True, id="exact-document"),
    pytest.param("Rewrite SOUL: use two short paragraphs or bullet points.", False, True, id="free-description"),
    pytest.param("Перепиши SOUL: оставь как есть первый абзац, сократи остальные.",
                 False, True, id="partial-preservation"),
    pytest.param("Rewrite SOUL briefly or don't.", False, False, id="alternative-refusal"),
    pytest.param("Réécris SOUL.", False, False, id="unsupported-imperative"),
])
def test_frozen_persona_instruction_reaches_approval_only_when_direct(prompt, revert, admitted):
    status, writes, reads, approvals = asyncio.run(_persona_decision(
        history=True, revert=revert, prompt=prompt, quote=prompt,
    ))
    assert status == ("cancelled" if admitted else "owner_instruction_required")
    assert writes == []
    assert reads == ([True] if admitted and revert else [])
    assert len(approvals) == int(admitted)


def persona_map(body):
    content = next(message["content"] for message in body["messages"]
                   if (message.get("content") or "").startswith("Local persona data:"))
    return json.loads(content.split("\n", 1)[1])


def document_command(body, action, document, **options):
    context = persona_map(body)
    return decision(action, document=document, reason="Synthetic regression",
                    expected_snapshot=context["snapshot"],
                    expected_revision=context["documents"][document]["revision"], **options)


def document(center, session, name):
    return center.handle(dict(action="get", sid=session.session_id, document=name))


def seed_document(center, session, name, text, rid):
    view = document(center, session, name)
    result = center.handle(dict(action="edit", sid=session.session_id, document=name, text=text,
                                reason="Synthetic setup", rid=rid, expected_snapshot=view["snapshot"],
                                expected_revision=view["document"]["revision"]))
    assert result["status"] == "ok"
    return result["revision"]


def answer_approval(desktop, session, ui, monkeypatch, approved):
    original_send = ui.send

    async def send(raw):
        await original_send(raw)
        frame = json.loads(raw)
        if frame.get("type") == "approval_request":
            desktop._resolve_approval(dict(session_id=session.session_id, request_id=frame["request_id"],
                                           approved=approved), ui)

    monkeypatch.setattr(ui, "send", send)


def tool_status(body):
    return json.loads(next(message["content"] for message in body["messages"] if message["role"] == "tool"))["status"]


@pytest.mark.parametrize("role", ["assistant", "user", "private"])
def test_earlier_history_cannot_be_promoted_across_projects(desktop, tmp_path, monkeypatch, role):
    marker = "SYNTHETIC_OLD_PROJECT_CONTENT"
    old_user_command = f"Перепиши MEMORY. {marker}"
    calls = []

    async def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        if role == "private" and len(calls) == 1:
            return event(marker)
        if len(calls) == (2 if role == "private" else 1):
            source = next(message["content"] for message in body["messages"]
                          if marker in (message.get("content") or ""))
            return document_command(body, "persona_edit", "MEMORY", text=source, quote=old_user_command)
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center = runtime.persona
    status = center.handle(dict(action="status"))
    assert center.handle(dict(action="configure", enabled=True, self_edit=True, rid="shared-grant",
                              recipient=status["recipient"],
                              expected_generation=status["settings"]["generation"]))["status"] == "ok"
    if role != "private":
        session.append_message(dict(type="message", role=role, content=old_user_command))
    for kind in ("summary", "context"):
        session.append_message(dict(type=kind, content=f"SYNTHETIC_LEGACY_{kind}"))
    other = tmp_path / "other-project"
    other.mkdir()
    bind(runtime.db, "other", other)
    sibling = desktop._get_or_create_session("other-session", other)

    async def exercise():
        if role == "private":
            await run(prompt="Respond privately", rid="previous-private")
        await run(prompt="Hello")
        req = TaskRequest(id="other-turn", session_id=sibling.session_id, cwd=str(other), prompt="Hello")
        req.owner_input = True
        desktop._remember_owner_connection(sibling, req.id, ui)
        await desktop._start_turn(sibling, req, ui)

    asyncio.run(exercise())
    attempted = calls[-3]
    assert marker in str(attempted)
    assert "SYNTHETIC_LEGACY_" not in str(attempted)
    assert "PROJECT" not in persona_map(attempted)["documents"]
    assert tool_status(calls[-2]) == "owner_instruction_required"
    assert marker not in str(calls[-1])
    assert not any(frame.get("type") == "approval_request" for frame in ui.frames)
    if role == "private":
        assert all(marker not in str(row) for row in session._read_history())


@pytest.mark.parametrize(("source", "prompt", "quote", "approval", "status"), [
    ("project", "Измени SOUL", None, None, "owner_instruction_required"),
    ("project", "Перепиши SOUL", "Перепиши SOUL", True, "ok"),
    ("history", "Перепиши SOUL", "Перепиши SOUL", False, "cancelled"),
    ("history", "Перепиши SOUL", "Перепиши SOUL", True, "ok"),
    ("history", "Перепиши MEMORY", "Перепиши MEMORY", None, "owner_instruction_required"),
    ("history", "Откати SOUL", "Откати SOUL", None, "owner_instruction_required"),
    ("history", "Перепиши SOUL", "Перепиши SOUL.", None, "owner_instruction_required"),
    ("history", "Перепиши абзац из чата. Не изменяй SOUL.",
     "Перепиши абзац из чата. Не изменяй SOUL.", None, "owner_instruction_required"),
    ("history", "Rewrite the chat paragraph about SOUL.",
     "Rewrite the chat paragraph about SOUL.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL or MEMORY.", "Rewrite SOUL or MEMORY.", None, "owner_instruction_required"),
    ("history", "Перепиши SOUL\nили MEMORY.", "Перепиши SOUL\nили MEMORY.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL\r\n\t or MEMORY.", "Rewrite SOUL\r\n\t or MEMORY.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL. Do not edit SOUL.",
     "Rewrite SOUL. Do not edit SOUL.", None, "owner_instruction_required"),
    ("history", "Please rewrite the document SOUL.", "Please rewrite the document SOUL.", False, "cancelled"),
    ("history", "Rewrite SOUL: make it shorter.", "Rewrite SOUL: make it shorter.", True, "ok"),
    ("history", "Rewrite SOUL. Keep the memoryless approach.",
     "Rewrite SOUL. Keep the memoryless approach.", True, "ok"),
    ("history", "Перепиши SOUL либо MEMORY.", "Перепиши SOUL либо MEMORY.", None, "owner_instruction_required"),
    ("history", "Перепиши SOUL.\nИли MEMORY.", "Перепиши SOUL.\nИли MEMORY.", None, "owner_instruction_required"),
    ("project", "Rewrite SOUL — (or MEMORY).", "Rewrite SOUL — (or MEMORY).", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL and the entire MEMORY.",
     "Rewrite SOUL and the entire MEMORY.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL / MEMORY.", "Rewrite SOUL / MEMORY.", None, "owner_instruction_required"),
    ("history", "Перепиши SOUL, но не сейчас.", "Перепиши SOUL, но не сейчас.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL. Do not proceed.", "Rewrite SOUL. Do not proceed.", None, "owner_instruction_required"),
    ("history", "Rewrite SOUL (or leave it as is).",
     "Rewrite SOUL (or leave it as is).", None, "owner_instruction_required"),
])
def test_shared_edit_requires_matching_instruction_and_approval(
    desktop, tmp_path, monkeypatch, source, prompt, quote, approval, status,
):
    calls = []
    proposed = "SYNTHETIC_PROPOSED_SOUL"

    async def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return document_command(body, "persona_edit", "SOUL", text=proposed, quote=quote)
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center = runtime.persona
    if source == "project":
        seed_document(center, session, "PROJECT", "Synthetic project goal", "project-text")
    else:
        session.append_message(dict(type="message", role="user", content="Synthetic previous input"))
    answer_approval(desktop, session, ui, monkeypatch, approval)
    asyncio.run(run(prompt=prompt))
    description = calls[0]["tools"][0]["function"]["description"]
    assert "earlier chat messages or a customized PROJECT excerpt" in description
    assert "Перепиши SOUL" in description
    approvals = [frame["question"] for frame in ui.frames if frame.get("type") == "approval_request"]
    assert bool(approvals) is (approval is not None)
    if approvals:
        assert "Изменение личной записи SOUL" in approvals[0] and proposed in approvals[0]
    assert (document(center, session, "SOUL")["document"]["text"] == proposed) is (status == "ok")
    if status != "ok":
        assert tool_status(calls[-1]) == status


@pytest.mark.parametrize(("current", "prompt", "read_full", "approval", "status"), [
    ("Z" * 16000 + "_CURRENT_END", "Откати SOUL", False, None, "incomplete_document"),
    ("Z" * 4000 + "_CURRENT_END", "Откати SOUL", True, True, "ok"),
    ("Synthetic current", "Откати SOUL", False, False, "cancelled"),
    ("Synthetic current", "Откати SOUL", False, True, "ok"),
    ("Synthetic current", "Hello", False, None, "owner_instruction_required"),
    ("Synthetic current", "Откати правку в чате. Не восстанавливай SOUL.", False, None, "owner_instruction_required"),
    ("Synthetic current", "Откати SOUL;\nили MEMORY.", False, None, "owner_instruction_required"),
    ("Synthetic current", "Откати SOUL. Либо MEMORY.", False, None, "owner_instruction_required"),
    ("Synthetic current", "Restore SOUL and the entire MEMORY.", False, None, "owner_instruction_required"),
    ("Synthetic current", "Restore SOUL, but not now.", False, None, "owner_instruction_required"),
    ("Synthetic current", "Restore the document SOUL", False, False, "cancelled"),
])
def test_model_revert_requires_complete_current_document_and_exact_preview(
    desktop, tmp_path, monkeypatch, current, prompt, read_full, approval, status,
):
    calls = []
    archived = "SYNTHETIC_ARCHIVED_TEXT_NOT_SENT_TO_MODEL"

    async def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            assert target in body["messages"][-1]["content"]
            if read_full:
                assert persona_map(body)["documents"]["SOUL"]["truncated"]
                return decision("persona_get", document="SOUL")
        if read_full and len(calls) == 2:
            tool = next(message["content"] for message in body["messages"] if message["role"] == "tool")
            assert json.loads(tool)["document"]["text"] == current
        if len(calls) == (2 if read_full else 1):
            return document_command(body, "persona_revert", "SOUL", target_revision=target, quote=command)
        return event("ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)
    center = runtime.persona
    target = seed_document(center, session, "SOUL", archived, "archive")
    seed_document(center, session, "SOUL", current, "current")
    command = f"{prompt} {target}"
    answer_approval(desktop, session, ui, monkeypatch, approval)
    asyncio.run(run(prompt=command))
    assert all(archived not in str(body) for body in calls)
    approvals = [frame["question"] for frame in ui.frames if frame.get("type") == "approval_request"]
    assert bool(approvals) is (approval is not None)
    if approvals:
        assert "Откат личной записи SOUL" in approvals[0]
        assert current in approvals[0] and archived in approvals[0]
    assert document(center, session, "SOUL")["document"]["text"] == (archived if status == "ok" else current)
    if status != "ok":
        assert tool_status(calls[-1]) == status


def test_model_switch_preserves_owner_input_and_omits_private_reply(desktop, tmp_path, monkeypatch):
    calls = []
    owner_input = "SYNTHETIC_OWNER_INPUT"
    private_reply = "SYNTHETIC_PRIVATE_REPLY"

    async def respond(request):
        calls.append((request.url.host, json.loads(request.content)))
        return event(private_reply if len(calls) == 1 else "ok")

    runtime, session, ui, run = stand(desktop, tmp_path, monkeypatch, respond)

    async def exercise():
        await run(prompt=owner_input)
        runtime.profiles.select("chat/" + session.session_id, "beta", "same")
        await run(prompt="Hello", rid="switched")

    asyncio.run(exercise())
    assert any(frame.get("private_reply") and frame.get("content") == private_reply for frame in ui.frames)
    assert any(row.get("role") == "user" and row.get("content") == owner_input for row in session._read_history())
    host, body = calls[-1]
    assert host == "beta.invalid"
    assert owner_input in str(body) and private_reply not in str(body)
    assert "Local persona data:" not in str(body)
