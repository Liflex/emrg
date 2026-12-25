import asyncio
from emrg.fork.state import open_state
from emrg.fork.activity import Activity
from emrg.fork.evolution import inspect_change
from emrg.fork.trees import Trees, git
from emrg.fork.delivery import Delivery
from tests.test_fork_trees import repository


def setup_delivery(tmp_path):
    repo,base = repository(tmp_path)
    active = Activity()
    d = Delivery(open_state(tmp_path,"one"),active,repo,base,lambda:{})
    work = Trees(repo,tmp_path/"trees").prepare(base,"test")
    (work/"owned.py").write_text("value=2")
    git(work,"commit","-am","test")
    cid = d.cards.create("local",base,"summary")
    d.cards.review(cid,1,**inspect_change(work,base,{}))
    d.cards.decide(cid,1,2,"accept","a")
    return d,cid


def test_cutover_crashes(tmp_path):
    d,cid = setup_delivery(tmp_path)
    token = d.activity.enter("turn")
    assert asyncio.run(d.transition(cid,1)) == "draining"
    d.journal.enqueue("new","test","hello")
    d.activity.leave(token)
    assert asyncio.run(d.transition(cid,1)) == "restoring"
    assert d.journal.current()["phase"] == "restoring"
    assert d.journal.recover()["pending"] == ["new"]
    d.ready(2)
    assert d.cards.get(cid)["applications"] == 1
    assert git(d.repo,"rev-parse","refs/emrg/running") == d.journal.current()["bundle"]


def test_tamper(tmp_path):
    d,cid = setup_delivery(tmp_path)
    from pathlib import Path
    (Path(d.cards.get(cid)["bundle"]["root"])/"owned.py").write_text("new")
    assert asyncio.run(d.transition(cid,1)) == "blocked"
    assert d.journal.current()["generation"] == 1
    assert not d.activity.draining
