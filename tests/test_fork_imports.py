import asyncio

import pytest

from bootstrap.launch import source_checkout
from tests.test_fork_trees import repository
from emrg.fork.imports import preview_import, reconcile
from emrg.fork.cards import Cards
from emrg.fork.feature_log import handle_feature_log
from emrg.fork.instance import Runtime
from emrg.fork.trees import Trees, git
from emrg.fork.state import open_state
from emrg.fork.journal import Journal
from tests.test_fork_source import controller


@pytest.mark.parametrize("bounces,path,allowed", [
    (0, "one", True), (1, "one", False), (2, "one", True),
    (2, "other", True), (2, "skipped", False), (2, "omitted", False),
])
def test_next_range_after_restoring_an_applied_upstream(tmp_path, bounces, path, allowed):
    rt = controller(tmp_path)
    base = rt.context()["base"]
    work = Trees(rt.repo, tmp_path / "original").prepare(base, "update")

    def commit(*names):
        for name in names:
            file = work / "docs" / (name + ".md")
            file.parent.mkdir(exist_ok=True)
            file.write_text(f"{name}: {git(work, 'rev-parse', 'HEAD')}\n", encoding="utf-8")
            git(work, "add", file)
        git(work, "commit", "-m", "Update " + ", ".join(names))
        return git(work, "rev-parse", "HEAD")

    def preview(tip):
        ctx = rt.context()
        ctx["active"] = ctx.pop("base")
        return rt.cards.get(preview_import(rt.db, "upstream", tip, **ctx))

    def decide(card, action, rid=None):
        return rt.cards.decide(card["id"], card["rev"], card["version"], action,
                               rid or action + card["id"], comment="LOCAL-PRIVATE")

    def reopen_after_switch():
        nonlocal rt
        active = rt.journal.current()
        source_checkout(rt.repo, active["previous"], active["bundle"], active["generation"])
        rt.db.close()
        rt = Runtime(tmp_path, active["generation"])
        rt.ready()
        rt.db.close()
        rt = Runtime(tmp_path, active["generation"])
        assert git(rt.repo, "rev-parse", "HEAD") == active["bundle"]

    skipped = preview(commit("skipped"))
    assert decide(skipped, "reject") == "rejected"
    first = commit("one", "omitted")
    applied = preview(first)
    assert rt.cards.decide(applied["id"], applied["rev"], applied["version"],
                           "condition", "omit-path", comment="omit",
                           scope={"omit": ["docs/omitted.md"]}) == "checking"
    asyncio.run(rt.improve(dict(id=applied["id"], kind="condition", operation="omit-path",
                               paths=applied["paths"], feedback="omit")))
    applied = rt.cards.get(applied["id"])
    assert applied["excluded"] == ["docs/omitted.md"] and applied["state"] == "waiting"
    assert asyncio.run(rt.delivery.transition(applied["id"], 1)) == "restoring"
    target = rt.journal.current()["bundle"]
    reopen_after_switch()

    next_tip = commit(path)
    pending = preview(next_tip) if bounces == 2 and path == "one" else None
    if pending:
        assert decide(pending, "accept") == "accepted"
    for destination in (base, target)[:bounces]:
        assert asyncio.run(rt.delivery.rollback(destination, rt.generation)) == "restoring"
        reopen_after_switch()
    if pending:
        # A legacy card remains rolled_back after returning. An old receipt
        # cannot resurrect the separate pending application.
        assert rt.cards.get(applied["id"])["state"] == "rolled_back"
        assert decide(pending, "accept") == "accepted"
        assert decide(pending, "accept", "stale-request") == "stale"
        assert asyncio.run(rt.delivery.transition(pending["id"], rt.generation)) == "cancelled"
        assert rt.cards.get(pending["id"])["applications"] == 0

    gen = rt.generation
    entries = handle_feature_log(rt, dict(desktop=True, window_generation=gen, generation=gen, action="list"))["local"]
    assert "LOCAL-PRIVATE" not in repr(entries)
    entry = next(item for item in entries if item["revision"] == target)
    assert entry["upstream"]["active"] is (bounces != 1)
    assert entry["status"] == ("reverted" if bounces == 1 else "shipped")
    assert [event["status"] for event in entry["history"]] == ["shipped"] + ["reverted"] * bool(bounces)
    assert rt.cards.get(applied["id"])["applications"] == 1
    assert not (rt.repo / "docs/skipped.md").exists()
    assert not (rt.repo / "docs/omitted.md").exists()
    assert (rt.repo / "docs/one.md").exists() is (bounces != 1)

    follow = preview(next_tip)
    assert follow["start"] == first and not git(rt.repo, "status", "--porcelain")
    assert follow["checks"]["ok"] is allowed
    assert (applied["id"] in follow["blocked_by"]) is (bounces == 1 or path == "omitted")
    if path == "skipped":
        assert skipped["id"] in follow["blocked_by"]
    if pending:
        assert decide(follow, "accept") == "accepted"
        assert asyncio.run(rt.delivery.transition(follow["id"], rt.generation)) == "restoring"
        reopen_after_switch()
        descendant = preview(commit(path))
        assert descendant["checks"]["ok"] and not descendant["blocked_by"]
    rt.db.close()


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
