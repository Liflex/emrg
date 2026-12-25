import pytest
from bootstrap.launch import source_checkout
from emrg.fork.trees import git, Trees
from tests.test_fork_trees import repository


def test_source_in_place_and_rollback(tmp_path):
    repo,initial=repository(tmp_path)
    branch=git(repo,"branch","--show-current")
    work=Trees(repo,tmp_path/"trees").prepare(initial,"demo")
    (work/"owned.py").write_text("value=2")
    git(work,"commit","-am","local")
    target=git(work,"rev-parse","HEAD")
    (repo/"other.py").write_text("owner edits")
    with pytest.raises(ValueError):
        source_checkout(repo,initial,target,2)
    assert (repo/"other.py").read_text()=="owner edits"
    (repo/"other.py").write_text("original")
    source_checkout(repo,initial,target,2)
    assert (repo/"owned.py").read_text()=="value=2"
    assert git(repo,"rev-parse",branch)==initial
    source_checkout(repo,target,initial,3)
    assert (repo/"owned.py").read_text()=="original"
    assert git(repo,"rev-parse","HEAD")==initial

def test_reload_waits_and_adopts_local_commit(tmp_path):
    import asyncio
    from emrg.fork.activity import Activity
    from emrg.fork.delivery import Delivery
    from emrg.fork.state import open_state
    repo,initial=repository(tmp_path)
    d=Delivery(open_state(tmp_path,"one"),Activity(),repo,initial,lambda:{})
    d.source=True
    token=d.activity.enter("chat")
    (repo/"other.py").write_text("mine")
    git(repo,"commit","-am","owner")
    assert d.reload_source(1)=="draining"
    assert d.journal.current()["bundle"]==initial
    d.activity.leave(token)
    assert d.reload_source(1)=="restoring"
    d.ready(2)
    assert d.journal.current()["bundle"]==git(repo,"rev-parse","HEAD")
    assert d.journal.current()["previous"]==initial
