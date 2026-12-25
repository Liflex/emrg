import asyncio
from pathlib import Path

import pytest

from emrg.fork.owner import Chat, OwnerTool, instructions, turn
from emrg.fork.routes import delegation_pool, resolve
from emrg.fork.trees import git
from tests.test_fork_native import desktop, models
from tests.test_fork_source import controller


def test_owner_can_propose_from_chat_without_a_background_model(tmp_path):
    async def exercise():
        runtime = controller(tmp_path)
        tool = OwnerTool(runtime, runtime.rules)
        chat = Chat("one", runtime.repo, "rewrite the core", {})
        args = dict(action="propose", quote="rewrite", summary="Owner change",
                    edits=[dict(path="owned.py", old="original", new="value = 1"),
                           dict(path="docs/example.md", old="", new="# Docs")])
        assert (await tool.execute(args)).error
        token = turn.set(chat)
        try:
            assert (await tool.execute(dict(args, quote="not requested"))).error
            assert (await tool.execute(dict(action="read", path="../private"))).error
            assert (await tool.execute(dict(action="read", path=".env"))).error
            assert "owned.py" in (await tool.execute(dict(action="list", path="owned"))).content
            assert "original" in (await tool.execute(dict(action="read", path="owned.py"))).content
            assert (await tool.execute(dict(args, edits=[dict(args["edits"][0],old="stale")]))).error
            assert not runtime.cards.all()
            result = await tool.execute(args)
            assert not result.error, result.content
            card, = runtime.cards.all()
            assert card["dialog"] == "one" and card["state"] == "review"
            assert card["checks"]["ok"] and "+value = 1" in card["diff"]
            assert not git(runtime.repo,"status","--porcelain")
            assert (runtime.repo / "owned.py").read_text() == "original"
            assert (await tool.execute(dict(action="accept",id=card["id"]))).error
        finally:
            turn.reset(token)
            runtime.db.close()
    asyncio.run(exercise())


def test_rule_scope_edit_and_removal(tmp_path):
    runtime = controller(tmp_path)
    chat = Chat("one",runtime.repo,"remember for reviews",{})
    other = Chat("two",runtime.repo,"",{})
    remote = Chat("three",tmp_path,"",{})
    rules = runtime.rules
    for scope in ("chat","project","global"):
        rules.change(chat,scope,"rule "+scope)
    assert len(rules.list(chat)) == 3 and len(rules.list(other)) == 2
    assert [r["scope"] for r in rules.list(remote)] == ["global"]
    rid = rules.list(chat)[0]["id"]
    with pytest.raises(ValueError):
        rules.change(other,"chat","removed",rid)
    rid = rules.change(chat,"chat","revised",rid)
    assert "revised" in instructions(rules,chat) and "revised" not in instructions(rules,other)
    assert str(runtime.repo) not in instructions(rules,chat)
    rules.change(chat,"chat","",rid)
    assert "revised" not in instructions(rules,chat)
    runtime.db.close()


def test_cross_provider_opt_in_and_revocation(desktop, monkeypatch):
    from emrg.server.daemon import EmrgServer

    async def exercise():
        profiles = desktop.runtime.profiles
        models(profiles)
        route = resolve(profiles, "default")
        assert "beta / same" not in delegation_pool(profiles,route)
        row = dict(id="beta",url="https://beta.invalid/v1",models=["same"],delegation=True)
        profiles.save(row,"")
        chat = Chat("one", Path(desktop.runtime.repo), "review", delegation_pool(profiles,route))
        assert "beta / same" in instructions(desktop.rules,chat)
        assert "https://" not in instructions(desktop.rules,chat)

        async def capture(server, **kwargs):
            assert not turn.get() and not kwargs["parent_tools"]
            return dict(text=server.llm.config.base_url)

        monkeypatch.setattr(EmrgServer, "_run_subagent_tool", capture)
        session = desktop._get_or_create_session("one",chat.cwd)
        token = turn.set(chat)
        try:
            async with desktop._bind(session):
                result = await desktop._run_subagent_tool(model="beta / same",parent_tools=["emrg_local"])
                assert result["text"] == "beta / same\nhttps://beta.invalid/v1"
                assert desktop.llm.config.base_url == "https://alpha.invalid/v1"
                profiles.save(dict(row,delegation=False),"")
                assert "error" in await desktop._run_subagent_tool(model="beta / same")
                assert "error" in await desktop._run_subagent_tool(model="gamma / same")
        finally:
            turn.reset(token)
            await desktop.llm.close()
    asyncio.run(exercise())


def test_persistent_rule_requires_owner_response(tmp_path):
    async def exercise():
        runtime = controller(tmp_path)
        chat = Chat("one",runtime.repo,"Давай иногда делегировать?",{})
        args = dict(action="rule",scope="global",text="Use another provider",quote="иногда")
        answers = iter([None, False, True])

        async def confirm(sid, question):
            assert sid == chat.sid and "все проекты" in question and args["text"] in question
            return next(answers)

        tool = OwnerTool(runtime,runtime.rules,confirm)
        for expected in [False,False,True]:
            assert (await tool.run(chat,args))["saved"] is expected
            assert bool(runtime.rules.list()) is expected
        runtime.db.close()
    asyncio.run(exercise())


def test_delegation_does_not_follow_changed_endpoint(tmp_path):
    runtime = controller(tmp_path)
    row = dict(id="reviewer", url="https://before.invalid", models=["b"], delegation=True)
    runtime.profiles.save(row, "")
    row.update(url="https://after.invalid")
    with pytest.raises(ValueError,match="Confirm delegation"):
        runtime.profiles.save(row,None)
    assert runtime.profiles.list_public()[0]["url"] == "https://before.invalid"
    runtime.profiles.save(dict(row,delegation_url=row["url"]),None)
    assert runtime.profiles.list_public()[0]["url"] == row["url"]
    runtime.db.close()


def test_windows_chat_edits_keep_crlf():
    from emrg.fork.evolution import apply_edits
    result = apply_edits({"a.py":"one\r\ntwo\r\n"},[dict(path="a.py",old="one\ntwo",new="a\nb")])
    assert result["a.py"] == "a\r\nb\r\n"


def test_owner_renderer_syntax_and_scope(tmp_path):
    from emrg.fork.evolution import inspect_change
    from emrg.fork.trees import Trees
    from tests.test_fork_trees import repository

    repo, base = repository(tmp_path)
    index = repo / "emrg/gui/renderer/src/index.html"
    index.parent.mkdir(parents=True)
    index.write_text('<script type="module" src="./view.tsx"></script>')
    git(repo,"add",".")
    git(repo,"commit","-m","window")
    base = git(repo,"rev-parse","HEAD")
    trees = Trees(repo,tmp_path / "trees")
    name = "emrg/gui/renderer/src/view.tsx"
    for idx, source in enumerate(["export const view = <b>OK</b>", "export const view = <b>",
                                  'import "./does-not-exist"']):
        work = trees.prepare(base,str(idx))
        file = work / name
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text(source)
        trees.capture(work,[name],{name:None})
        assert not inspect_change(work,base,{})["checks"]["ok"]
        checks = inspect_change(work,base,{},[name])["checks"]
        assert checks["ok"] == (idx==0)
        if idx == 2:
            assert checks["syntax"] and not checks["renderer"]


def test_desktop_queues_owner_confirmations(desktop, monkeypatch):
    from emrg.server.daemon import EmrgServer

    async def exercise():
        seen = []
        first, release = asyncio.Event(), asyncio.Event()

        async def hold(server, sid, question, parts):
            seen.append((sid, question))
            first.set()
            await release.wait()
            return sid == "one"

        monkeypatch.setattr(EmrgServer, "request_approval", hold)
        a = asyncio.create_task(desktop.request_approval("one", "first"))
        await first.wait()
        b = asyncio.create_task(desktop.request_approval("two", "second"))
        await asyncio.sleep(0)
        assert seen == [("one", "first")]
        release.set()
        assert await asyncio.gather(a,b) == [True,False]
        assert seen == [("one","first"),("two","second")]
        await desktop.llm.close()
    asyncio.run(exercise())
