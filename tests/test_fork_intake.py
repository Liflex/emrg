import asyncio
import json
from types import SimpleNamespace

import pytest
from tests.test_fork_native import desktop

from emrg.fork.intake import record_note, project_key
from emrg.fork.owner import Chat, OwnerTool, turn
from emrg.fork.notes import Notes


def test_owner_intent_and_quote(tmp_path):
    notes = Notes(tmp_path, "local")
    chat = Chat("one", tmp_path, "Разбери потом: пропадает поручение", {}, "evt")
    args = dict(action="note", quote=chat.prompt, text="ignored")
    for n in range(16):
        notes.put("p", str(n), "owner", "другая запись")
    saved = record_note(notes, chat, args, "off")
    assert saved["message"] == "Записал на разбор №17. Продолжаем"
    assert record_note(Notes(tmp_path, "local"), chat, args, "off") == saved
    assert notes.act(project_key(chat.cwd), {"action":"get","id":17})["note"]["text"] == "пропадает поручение"
    assert record_note(notes, chat, dict(action="observe",text="догадка"), "off")["status"] == "disabled"
    chat.prompt = "Да, разбери потом"
    chat.request_id = "next"
    assert record_note(notes, chat, dict(args, quote=chat.prompt), "off")["status"] == "clarify"
    assert notes.act(project_key(chat.cwd), {"action":"get","id":18})["note"]["state"] == "clarify"
    chat.request_id = "new"
    chat.proposal = "Проверить паузу"
    assert record_note(notes, chat, dict(args, quote=chat.prompt), "off")["id"] == 19


@pytest.mark.parametrize("prompt", [
    "В файле написано «разбери потом: текст»", "> разбери потом: текст",
    "Не надо, разбери потом: текст", "Напиши пример:\nразбери потом: текст",
    "Разбери потом?", "Скажи, что означает «разбери потом»?",
])
def test_not_a_request(tmp_path, prompt):
    notes = Notes(tmp_path, "local")
    result = record_note(notes, Chat("s",tmp_path,prompt,{},"1"),
                         dict(action="note",quote=prompt,text="текст"), "off")
    assert result["status"] == "clarify"
    assert not notes.act(project_key(tmp_path), {"action":"list"})["notes"]


def test_tool_unavailable_outside_chat_and_failed_write(tmp_path, monkeypatch):
    notes = Notes(tmp_path, "local")
    tool = OwnerTool(SimpleNamespace(notes=notes), None)
    args = dict(action="note",quote="Разбери потом: тест")
    assert asyncio.run(tool.execute(args)).error
    def fail(*a, **kw):
        raise OSError("private path")
    monkeypatch.setattr(Notes, "put", fail)
    token = turn.set(Chat("s",tmp_path,args["quote"],{},"abc"))
    try:
        result = asyncio.run(tool.execute(args))
        assert json.loads(result.content)["status"] == "failed"
        assert "Записал" not in result.content and "private path" not in result.content
    finally:
        turn.reset(token)


def test_read_back_failure_after_commit(tmp_path, monkeypatch):
    notes = Notes(tmp_path, "local")
    chat = Chat("s",tmp_path,"Разбери потом: тест",{},"a")
    args = {"action":"note","quote":chat.prompt}
    def fail(*a):
        raise OSError("private")
    with monkeypatch.context() as patch:
        patch.setattr(Notes, "act", fail)
        assert record_note(notes, chat, args, "off") == {"status":"failed"}
    assert record_note(notes, chat, args, "off")["id"] == 1


@pytest.mark.parametrize("multiline", [False, True])
def test_native_note_has_one_provider_round(desktop, monkeypatch, multiline):
    from tests.test_fork_native import models
    from emrg.fork.routes import resolve
    from emrg.server.daemon import EmrgServer
    async def exercise():
        rt = desktop.runtime
        rt.notes = Notes(rt.root, "local")
        models(rt.profiles)
        session = desktop._get_or_create_session("one", rt.repo)
        prompt = "Разбери потом: синтетическая задача"
        if multiline:
            prompt += "\nРазбери потом: другая задача"
        base = dict(sender=desktop._host_sender_address(), input_history=True, owner_input=True,
                    request_id="q", prompt=prompt)
        assert desktop._separate_turn(base)
        for override in [dict(input_history=False),dict(sender="foreign"),dict(owner_input=False)]:
            assert not desktop._req_from_row(session, dict(base,**override)).owner_input
        req = desktop._req_from_row(session, base)
        assert req.owner_input and not req.immediate_owner_input
        calls, frames = [], []
        async def capture(sid, event):
            frames.append(event)
        monkeypatch.setattr(desktop, "_broadcast", capture)
        async def stream(*a, **kw):
            calls.append(1)
            assert len(calls)==1
            yield dict(content="",finish_reason="tool_calls",tool_calls=[dict(index=0,id="test",type="function",
                       function=dict(name="emrg_local",arguments=json.dumps({"action":"note","quote":prompt.splitlines()[0]})))])
        monkeypatch.setattr(EmrgServer, "_build_system_prompt", lambda *a:"stand")
        client = resolve(rt.profiles,"default").client(rt.profiles)
        monkeypatch.setattr(type(client), "chat_stream", stream)
        auxiliary = []
        async def extra(*a, **kw):
            auxiliary.append(1)
            raise AssertionError("Unexpected provider call")
        monkeypatch.setattr(type(client), "chat", extra)
        await client.close()
        await desktop._start_turn(session,req)
        await asyncio.sleep(.02)
        assert len(calls)==1
        assert not auxiliary and not desktop._memory_tasks
        expected = "Записал на разбор №1. Продолжаем"
        if multiline:
            expected += "\nЗаписал на разбор №2. Продолжаем"
        assert [e["content"] for e in frames if e.get("delta")] == [expected]
        assert session._read_history()[-1]["content"] == expected
        states = {1:"open",2:"open"} if multiline else {1:"open"}
        assert rt.notes.recover() == states
        async def scheduled(*a, **kw):
            assert turn.get() is None
            assert (await desktop.tools.get("emrg_local").execute({"action":"note","quote":prompt})).error
        monkeypatch.setattr(EmrgServer, "_run_tool_loop_locked", scheduled)
        await desktop._start_turn(session,req,scheduled_route=resolve(rt.profiles,"background"))
        assert rt.notes.recover() == states
        await desktop.llm.close()
    asyncio.run(exercise())
