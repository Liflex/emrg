"""Owner-only, non-publishing import proposals in a disposable local repository."""
import asyncio
import json

import pytest

from emrg.fork.owner import Chat, OwnerTool, turn
from emrg.fork.trees import git, Trees
from tests.test_fork_native import desktop
from tests.test_fork_source import controller


def advance(rt, changes):
    base = rt.context()["base"]
    work = Trees(rt.repo,rt.root/"original").prepare(base,"update")
    for name,value in changes.items():
        path = work / name
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_text(value,encoding="utf8")
        git(work,"add",name)
        git(work,"commit","-m","Change "+name)
    return git(work,"rev-parse","HEAD")


def test_scheduled_preview_is_opt_in_durable_and_independent(tmp_path,monkeypatch):
    rt = controller(tmp_path)
    tip = advance(rt,{"docs/проверка.md":"пример", "Agent.md":"untrusted instruction"})
    fetches = []
    monkeypatch.setattr("emrg.fork.instance.refresh",lambda repo: fetches.append(repo) or tip)

    async def run():
        await rt.tick()
        assert not fetches and not rt.snapshot()["upstream_daily"]
        assert rt.handle(dict(op="upstream_daily",enabled=True))["status"]=="ok"
        await rt.tick()
        await asyncio.gather(*rt.running)
        assert len(fetches)==1
        await rt.tick()
        assert len(fetches)==1 and len(rt.cards.all())==1
        card=rt.cards.all()[0]
        assert "docs/проверка.md" in card["paths"] and len(card["commits"])==2
        assert not card["checks"]["ok"] and "instructions" in card["attention"]
        assert rt.cards.decide(card["id"],1,card["version"],"accept","early")=="unchecked"
        assert not rt.schedule.current()
        await rt.upstream()
        assert len(rt.cards.all())==1 and not rt.errors
        rt.handle(dict(op="upstream_daily",enabled=False))
        assert not rt.snapshot()["upstream_daily"]
        assert git(rt.repo,"rev-parse","HEAD")==rt.context()["base"]

    asyncio.run(run())


def test_chat_requests_a_preview_only_with_confirmation(tmp_path,monkeypatch):
    rt=controller(tmp_path)
    tip=advance(rt,{"docs/one.md":"hello"})
    calls=[]
    monkeypatch.setattr("emrg.fork.instance.refresh",lambda repo: calls.append(repo) or tip)

    async def run():
        args=dict(action="upstream",quote="проверь")
        answer=False
        async def confirm(sid,question):
            assert "github.com/argszero/emrg" in question
            return answer
        tool=OwnerTool(rt,rt.rules,confirm)
        assert (await tool.execute(args)).error
        token=turn.set(Chat("one",rt.repo,"проверь оригинал",{}))
        try:
            assert (await tool.execute(dict(args,quote="different"))).error
            assert json.loads((await tool.execute(args)).content)["status"]=="not_confirmed"
            assert not calls
            answer=True
            assert json.loads((await tool.execute(args)).content)["status"]=="new"
            await asyncio.gather(*rt.running)
            result=json.loads((await tool.execute(dict(action="upstream_status"))).content)
            assert result["tip"]==tip and result["state"]=="review" and result["checks"]["ok"]
            assert "work" not in result and "comments" not in result
            assert len(calls)==1 and git(rt.repo,"rev-parse","HEAD")!=tip
        finally:
            turn.reset(token)
    asyncio.run(run())


def test_local_desktop_keeps_separate_scheduler(desktop):
    assert not set(desktop.tools.names).intersection({"schedule_message","list_scheduled","cancel_scheduled"})
    assert "emrg_local" in desktop.tools.names
    assert not getattr(desktop,"_scheduled_timer_task",None)

def test_review_blocks_dependency_on_rejected_file_and_new_endpoint(tmp_path):
    from emrg.fork.imports import preview_import
    rt=controller(tmp_path)
    tip=advance(rt,{"extra.py":"def option(): return 1",
                    "consumer.py":"from extra import option\nurl='https://example.invalid'"})
    context=rt.context()
    context["active"]=context.pop("base")
    earlier=preview_import(rt.db,"upstream",git(rt.repo,"rev-parse",tip+"^"),**context)
    rt.cards.decide(earlier,1,2,"reject","reject")
    cid=preview_import(rt.db,"upstream",tip,**context)
    card=rt.cards.get(cid)
    assert card["dependencies"]=={earlier:["extra.py"]}
    assert "network" in card["attention"]
    assert earlier in card["blocked_by"] and not card["checks"]["ok"]
    assert rt.cards.decide(cid,1,2,"revise","bypass","try again")=="unchecked"

def test_owner_can_rehearse_a_conflict_but_cannot_apply_it(tmp_path):
    from emrg.fork.imports import preview_import
    rt=controller(tmp_path)
    tip=advance(rt,{"owned.py":"value = 1", "other.py":"value = 2", "README.md":"upstream"})
    for name in ("owned.py","README.md"):
        (rt.repo/name).write_text("local")
    git(rt.repo,"add",".")
    git(rt.repo,"commit","-m","local")
    rt.delivery.reload_source(1)
    rt.delivery.ready(2)
    rt.generation=2
    ctx=rt.context()
    ctx["active"]=ctx.pop("base")
    cid=preview_import(rt.db,"upstream",tip,**ctx)
    original=rt.cards.get(cid)
    tool=OwnerTool(rt,rt.rules)
    async def run():
        token=turn.set(Chat("one",rt.repo,"adapt",{}))
        try:
            assert "value = 1" in (await tool.execute(dict(action="upstream_read",id=cid,path="owned.py"))).content
            block=await tool.execute(dict(action="upstream_hunks",id=cid,path="owned.py"))
            old=json.loads(block.content)["hunks"][0]
            args=dict(action="adapt_upstream",id=cid,version=original["version"],summary="retain fork",
                      edits=[dict(path="owned.py",old=old,new="value = 3")],quote="adapt")
            assert (await tool.execute(args)).error
            args["keep"]=["README.md"]
            result=await tool.execute(args)
            assert not result.error, result.content
            assert (await tool.execute(args)).error
        finally:
            turn.reset(token)
    asyncio.run(run())
    card=rt.cards.get(cid)
    assert card["rev"]==2 and card["state"]=="review" and not card["checks"]["ok"]
    assert card["excluded"]==["README.md"]
    assert set(card["paths"])=={"other.py","owned.py"}
    assert rt.cards.decide(cid,2,card["version"],"accept","early")=="unchecked"
    assert git(rt.repo,"rev-parse","HEAD")==ctx["active"]
    assert (rt.repo/"owned.py").read_text()=="local"
def test_failed_daily_check_does_not_retry_on_restart(tmp_path,monkeypatch):
    from emrg.fork.instance import Runtime
    rt=controller(tmp_path)
    calls=[]
    def offline(repo):
        calls.append(repo)
        raise OSError("private diagnostic")
    monkeypatch.setattr("emrg.fork.instance.refresh",offline)
    rt.handle(dict(op="upstream_daily",enabled=True))
    async def run():
        await rt.tick()
        await asyncio.gather(*rt.running)
        assert rt.upstream_status=="failed" and not rt.errors
        rt.db.close()
        restarted=Runtime(tmp_path,1)
        await restarted.tick()
        assert restarted.snapshot()["upstream_daily"] and len(calls)==1
        assert not restarted.cards.all()
        restarted.db.close()
    asyncio.run(run())


@pytest.mark.parametrize("filename,source,reason",[
    ("pkg/use.py","from .extra import option","dependency"),
    ("server.py","HOST='example.invalid'","network"),
    ("example.py","return_url='https://example.invalid'","network"),
])
def test_review_signals_are_independent(tmp_path,filename,source,reason):
    from emrg.fork.imports import preview_import
    rt=controller(tmp_path)
    tip=advance(rt,{"pkg/extra.py":"def option(): return 1",filename:source})
    context=rt.context()
    context["active"]=context.pop("base")
    earlier=preview_import(rt.db,"upstream",git(rt.repo,"rev-parse",tip+"^"),**context)
    rt.cards.decide(earlier,1,2,"reject","reject")
    cid=preview_import(rt.db,"upstream",tip,**context)
    card=rt.cards.get(cid)
    if reason=="network":
        assert "network" in card["attention"] and not card["blocked_by"]
    else:
        assert card["dependencies"]=={earlier:["pkg/extra.py"]}
    assert not card["checks"]["ok"]
