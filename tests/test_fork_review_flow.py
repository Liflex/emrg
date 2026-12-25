"""Local changes should remain reviewable without a new model call."""
import asyncio
import json
from pathlib import Path

import pytest

from emrg.fork.evolution import cycle
from emrg.fork.modules import Modules
from emrg.fork.trees import git
from tests.test_fork_source import controller


def request(card, action, rid, **fields):
    return dict(op="decide", id=card["id"], rev=card["rev"], version=card["version"],
                action=action, rid=rid, **fields)


def prepare(runtime):
    task = dict(runtime.context(),kind="order", paths=["owned.py","other.py"],
                edits=[dict(path=name, old="original", new="value = 1")
                       for name in ("owned.py", "other.py")], context={"feedback":"demo"})
    return asyncio.run(cycle(runtime.db,task))


def test_review_does_not_consume_request_without_model(tmp_path):
    rt = controller(tmp_path)
    cid = prepare(rt)
    before = rt.cards.get(cid)
    for action in ("revise","condition"):
        reply = asyncio.run(ask(rt,request(before,action,action,comment="try again")))
        assert reply["status"] == "needs_model"
        assert rt.cards.get(cid) == before
    reply = asyncio.run(ask(rt,request(before,"condition","omit",comment="omit",scope={"omit":["other.py"]})))
    assert reply["status"] == "checking"
    assert rt.cards.get(cid)["state"] == "waiting"


async def ask(rt, payload):
    reply = rt.handle(payload)
    await asyncio.gather(*rt.running)
    return reply


@pytest.mark.parametrize("tamper",[False,True])
def test_module_recheck_is_local_and_never_renews_approval(tmp_path, tamper):
    rt = controller(tmp_path)
    # The disposable repository must ship the panel it is being asked to retain.
    manifest(rt.repo / "modules","version-summary",["commit"])
    git(rt.repo,"add","modules")
    git(rt.repo,"commit","-m","include panel")
    rt.modules = Modules(rt.db,rt.repo / "modules")
    assert rt.delivery.reload_source(1) == "restoring"
    rt.delivery.ready(2)
    rt.generation = 2
    cid = prepare(rt)
    initial = rt.cards.get(cid)
    rt.handle(request(initial,"accept","approve"))
    rt.modules.set_enabled("version-summary",True,["version.read"])
    invalid = rt.cards.get(cid)
    assert invalid["state"] == "review" and not invalid["checks"]
    if tamper:
        (Path(initial["bundle"]["root"]) / "owned.py").write_text("different")
    reply = asyncio.run(ask(rt,request(invalid,"recheck","repeat")))
    assert reply["status"] == "rechecking"
    card = rt.cards.get(cid)
    assert card["state"] == "review" and card["rev"] == initial["rev"]
    assert card["diff"] == initial["diff"]
    assert bool(card["checks"].get("ok")) == (not tamper)
    if not tamper:
        assert card["modules"] == ["version-summary"]
        assert card["blockers"] == []
    assert rt.handle(request(invalid,"accept","old"))["status"] == "stale"
    assert not rt.activity.live


def manifest(root, mid, fields, requires=()):
    folder = root / mid
    folder.mkdir(exist_ok=True,parents=True)
    (folder/"module.json").write_text(json.dumps(dict(id=mid,version="1",api=[1,1],
        requires=requires,permissions=["version.read"],kind="panel")))
    (folder/"panel.json").write_text(json.dumps(dict(title=mid,fields=fields)))


def test_invalid_module_cannot_break_other_panels(tmp_path):
    rt = controller(tmp_path)
    manifest(tmp_path,"invalid",{"commit":1})
    manifest(tmp_path,"valid",["commit"])
    modules = Modules(rt.db,tmp_path)
    assert modules.items["invalid"]["error"]
    assert not modules.items["valid"]["error"]


def test_disabled_dependency_does_not_conceal_a_saved_grant(tmp_path):
    rt = controller(tmp_path)
    manifest(tmp_path,"main",["commit"])
    manifest(tmp_path,"child",["generation"],["main"])
    modules = Modules(rt.db,tmp_path)
    for name in ("main","child"):
        modules.set_enabled(name, True, ["version.read"])
    manifest(tmp_path,"main",["unsupported"])
    damaged = Modules(rt.db,tmp_path)
    assert not damaged.active()
    assert damaged.set_enabled("child",False,[]) == "changed"
    manifest(tmp_path,"main",["commit"])
    assert set(Modules(rt.db,tmp_path).active()) == {"main"}


def test_module_switch_cancels_wait_and_rechecks_after_drain(tmp_path):
    async def exercise():
        rt = controller(tmp_path)
        rt.modules.set_enabled("version-summary",True,["version.read"])
        # A candidate without the enabled module would fail. Start from the
        # exact installed panel and disable it while a turn is active.
        import shutil
        shutil.copytree(Path("modules/version-summary"),rt.repo/"modules/version-summary")
        git(rt.repo,"add","modules")
        git(rt.repo,"commit","-m","panel")
        assert rt.delivery.reload_source(1) == "restoring"
        rt.delivery.ready(2)
        rt.generation = 2
        cid = await cycle(rt.db,dict(rt.context(),kind="order",paths=["owned.py"],
                         edits=[dict(path="owned.py",old="original",new="x=1")],
                         context={"feedback":"demo"}))
        assert rt.handle(request(rt.cards.get(cid),"accept","approve"))["status"] == "accepted"
        ticket = rt.activity.enter("chat")
        assert await rt.tick() == "draining"
        assert rt.handle(dict(op="module",id="version-summary",enabled=False,grants=[]))["status"] == "changed"
        assert not rt.activity.draining and ticket in rt.activity.live
        await asyncio.gather(*rt.running)
        card = rt.cards.get(cid)
        assert card["state"] == "review" and card["checks"]["ok"] and not card["modules"]
        rt.activity.leave(ticket)
        await rt.tick()
        assert rt.journal.current()["generation"] == 2

    asyncio.run(exercise())


def test_omissions_accumulate_after_deferral(tmp_path):
    async def exercise():
        rt = controller(tmp_path)
        paths = ["owned.py", "other.py", "third.py"]
        cid = await cycle(rt.db,dict(rt.context(),kind="order",paths=paths,
                          edits=[dict(path=name,old="original" if i<2 else "",new="value=2")
                                 for i,name in enumerate(paths)],context={"feedback":"three"}))
        with rt.db:
            card = rt.cards.get(cid)
            card.update(source="upstream",tip=card["base"],decision_history=[])
            rt.cards.save(card,"preview")
        for index,name in enumerate(paths[:2]):
            if index:
                rt.handle(request(rt.cards.get(cid),"defer","pause"))
            await ask(rt,request(rt.cards.get(cid),"condition","omit"+str(index),
                                 comment="omit",scope={"omit":[name]}))
            assert rt.cards.get(cid)["state"] == "waiting"
        card = rt.cards.get(cid)
        assert card["paths"] == ["third.py"] and set(card["excluded"]) == set(paths[:2])
    asyncio.run(exercise())


def test_only_committed_panels_can_join_candidate_checks(tmp_path):
    rt = controller(tmp_path)
    root = rt.repo / "modules"
    manifest(root,"draft",["generation"])
    modules = Modules(rt.db,root,source=True)
    assert modules.items["draft"]["error"] == "uncommitted_module"
    with pytest.raises(ValueError):
        modules.set_enabled("draft",True,["version.read"])
    rt.modules = modules
    assert rt.cards.get(prepare(rt))["checks"]["ok"]

    git(rt.repo,"add","modules")
    assert Modules(rt.db,root,source=True).items["draft"]["error"]
    git(rt.repo,"commit","-m","local panel")
    committed = Modules(rt.db,root,source=True)
    committed.set_enabled("draft",True,["version.read"])
    assert "draft" in committed.active()
    manifest(root,"draft",["commit"])
    edited = Modules(rt.db,root,source=True)
    assert not edited.active()
    assert edited.set_enabled("draft",False,[]) == "changed"
    manifest(root,"draft",["generation"])
    assert not Modules(rt.db,root,source=True).active()


@pytest.mark.parametrize("blocked",["module_path","prior_rejection"])
def test_module_switch_cannot_clear_upstream_blockers(tmp_path,blocked):
    from emrg.fork.imports import preview_import
    rt = controller(tmp_path)
    root = rt.repo / "modules"
    manifest(root,"sample",["commit"])
    gap = "# separate hunks\n" * 20
    (rt.repo/"owned.py").write_text("value=0\n"+gap+"other=0\n")
    git(rt.repo,"add","modules","owned.py")
    git(rt.repo,"commit","-m","example")
    rt.modules = Modules(rt.db,root,source=True)
    args = dict(repo=rt.repo,root=tmp_path/"trees",active=git(rt.repo,"rev-parse","HEAD"),modules={})

    def preview():
        git(rt.repo,"commit","-am","upstream")
        cid = preview_import(rt.db,"upstream",git(rt.repo,"rev-parse","HEAD"),**args)
        return rt.cards.get(cid)

    if blocked == "module_path":
        manifest(root,"sample",["generation"])
    else:
        (rt.repo/"owned.py").write_text("value=1\n"+gap+"other=0\n")
        rt.handle(request(preview(),"reject","decline"))
        (rt.repo/"owned.py").write_text("value=1\n"+gap+"other=2\n")
    card = preview()
    assert card["bundle"] and (card["conflicts"] or card["blocked_by"])
    rt.modules.set_enabled("sample",True,["version.read"])
    changed = rt.cards.get(card["id"])
    assert "modules_changed" in changed["blockers"]
    for action in ("recheck","accept"):
        assert rt.handle(request(changed,action,action))["status"] == "unchecked"
