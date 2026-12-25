from tests.test_fork_trees import repository
from emrg.fork.imports import preview_import, reconcile
from emrg.fork.cards import Cards
from emrg.fork.trees import git
from emrg.fork.state import open_state
from emrg.fork.journal import Journal


def test_consecutive_ranges(tmp_path):
    repo,base = repository(tmp_path)
    db = open_state(tmp_path,"one")
    Journal(db)
    cards = Cards(db)
    (repo/"owned.py").write_text("value=1")
    git(repo,"commit","-am","first")
    first = git(repo,"rev-parse","HEAD")
    (repo/"owned.py").write_text("value=2")
    git(repo,"commit","-am","next")
    second = git(repo,"rev-parse","HEAD")
    (repo/"extra").write_text("unchanged")
    args = dict(repo=repo,root=tmp_path/"trees",active=base,modules={})
    cid = preview_import(db,"upstream",first,**args)
    assert cards.get(cid)["checks"]["ok"]
    assert preview_import(db,"upstream",first,**args) is None
    cards.decide(cid,1,2,"reject","r1")
    other = preview_import(db,"upstream",second,**args)
    assert cid in cards.get(other)["blocked_by"]
    assert other in reconcile(db,first)
    assert (repo/"extra").read_text()=="unchanged"
    assert git(repo,"rev-parse","HEAD")==second
