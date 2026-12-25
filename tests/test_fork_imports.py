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


def test_later_rejection_invalidates_overlapping_waiting_import(tmp_path):
    import asyncio
    from tests.test_fork_source import controller
    rt = controller(tmp_path)
    repo = rt.repo
    args = dict(repo=repo,root=tmp_path/"trees",active=git(repo,"rev-parse","HEAD"),modules={})
    (repo/"a.py").write_text("a=1")
    git(repo,"add","a.py")
    git(repo,"commit","-m","first")
    first = preview_import(rt.db,"upstream",git(repo,"rev-parse","HEAD"),**args)
    (repo/"b.py").write_text("b=1")
    git(repo,"add","b.py")
    git(repo,"commit","-m","second")
    tip = git(repo,"rev-parse","HEAD")
    second = preview_import(rt.db,"upstream",tip,**args)
    assert rt.cards.decide(second,1,2,"accept","approve") == "accepted"
    ticket = rt.activity.enter("chat")
    assert asyncio.run(rt.tick()) == "draining"
    assert rt.cards.decide(first,1,2,"reject","reject") == "rejected"
    assert rt.cards.get(second)["state"] == "outdated"
    rt.activity.leave(ticket)
    asyncio.run(rt.tick())
    assert not rt.activity.draining
    fresh = preview_import(rt.db,"upstream",tip,**args)
    assert fresh and rt.cards.get(fresh)["paths"] == ["b.py"]
    assert rt.cards.get(fresh)["checks"]["ok"]


def test_upstream_rewrite_is_not_an_empty_update(tmp_path):
    from emrg.fork.trees import Trees
    repo,base = repository(tmp_path)
    cards = Cards(open_state(tmp_path,"one"))
    args = dict(repo=repo,root=tmp_path/"trees",active=base,modules={})
    first, second = [Trees(repo,args["root"]).prepare(base,n) for n in ("one","two")]
    for work,value in ((first,"a"),(second,"b")):
        (work/"owned.py").write_text(value)
        git(work,"commit","-am",value)
    old = git(first,"rev-parse","HEAD")
    one = preview_import(cards.db,"upstream",old,**args)
    cards.decide(one,1,2,"reject","reject")
    tip = git(second,"rev-parse","HEAD")
    other = preview_import(cards.db,"upstream",tip,**args)
    card = cards.get(other)
    assert "history_changed" in card["blockers"] and not card["checks"]["ok"]
    assert card["start"] == old and card["tip"] == tip
    assert cards.decide(other,1,2,"accept","cannot_merge") == "unchecked"
    assert cards.decide(other,1,2,"skip_history","skip") == "rejected"
    assert git(repo,"rev-parse","HEAD") == base
    cards.decide(one,1,3,"comment","note","earlier")
    (second/"unrelated.py").write_text("ok=1")
    git(second,"add","unrelated.py")
    git(second,"commit","-m","independent")
    later = preview_import(cards.db,"upstream",git(second,"rev-parse","HEAD"),**args)
    assert cards.get(later)["paths"] == ["unrelated.py"]
    assert cards.get(later)["checks"]["ok"]
    assert cards.decide(later,1,2,"skip_history","wrong") == "unchecked"
    (second/"owned.py").write_text("modified")
    git(second,"commit","-am","revisit excluded file")
    overlap = preview_import(cards.db,"upstream",git(second,"rev-parse","HEAD"),**args)
    assert one in cards.get(overlap)["blocked_by"]
    assert not cards.get(overlap)["checks"]["ok"]
    # A later merge can bring the local branch into rewritten upstream history.
    # It must not move the explicit comparison boundary back onto the local branch.
    git(second,"checkout","--detach",tip)
    (repo/"local.py").write_text("value=1")
    git(repo,"add","local.py")
    git(repo,"commit","-m","local")
    args["active"] = git(repo,"rev-parse","HEAD")
    git(second,"merge","--no-ff","-m","include local",args["active"])
    (second/"another.py").write_text("ok=1")
    git(second,"add","another.py")
    git(second,"commit","-m","another independent change")
    merged = preview_import(cards.db,"upstream",git(second,"rev-parse","HEAD"),**args)
    assert cards.get(merged)["start"] == tip
    assert cards.get(merged)["paths"] == ["another.py"]
    assert cards.get(merged)["checks"]["ok"]
