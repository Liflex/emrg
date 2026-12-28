import asyncio
import subprocess

import pytest

from bootstrap.launch import source_checkout
from emrg.fork import imports
from emrg.fork.adaptation import adapt
from tests.test_fork_trees import repository
from emrg.fork.imports import preview_import, reconcile
from emrg.fork.cards import Cards
from emrg.fork.feature_log import handle_feature_log
from emrg.fork.instance import Runtime
from emrg.fork.trees import Trees, git
from emrg.fork.state import open_state
from emrg.fork.journal import Journal
from tests.test_fork_source import controller


@pytest.mark.parametrize("conflict", [False, True], ids=["preview", "adaptation"])
def test_range_after_skip_preserves_blob_and_allows_later_edit(tmp_path, conflict):
    rt = controller(tmp_path)
    git(rt.repo, "config", "--local", "core.whitespace", "cr-at-eol")
    base = rt.context()["base"]
    work = Trees(rt.repo, tmp_path / "original").prepare(base, "update")

    def commit(*paths):
        git(work, "add", "--", *paths)
        git(work, "commit", "-m", "Update " + ", ".join(paths))
        return git(work, "rev-parse", "HEAD")

    def preview(tip):
        ctx = rt.context()
        ctx["active"] = ctx.pop("base")
        return rt.cards.get(preview_import(rt.db, "upstream", tip, **ctx))

    def blob(revision):
        return subprocess.check_output(["git", "show", f"{revision}:z.md"], cwd=rt.repo)

    (work / "skip.md").write_bytes(b"skip\n")
    skipped = preview(commit("skip.md"))
    assert rt.cards.decide(skipped["id"], 1, 2, "reject", "skip") == "rejected"

    (work / "z.md").write_bytes(b"first\r\nlast\r\n")
    if conflict:
        (rt.repo / "owned.py").write_bytes(b"local")
        git(rt.repo, "commit", "-am", "Local change")
        rt.delivery.reload_source(1)
        rt.delivery.ready(2)
        rt.generation = 2
        (work / "owned.py").write_bytes(b"incoming")
        first = commit("owned.py", "z.md")
    else:
        first = commit("z.md")
    card = preview(first)
    if conflict:
        assert card["conflicts"] == ["owned.py"]
        result = asyncio.run(adapt(rt, dict(id=card["id"], version=card["version"],
                                            keep=["owned.py"], summary="Keep local")))
        assert result["status"] == "review" and not result["applied"]
        card = rt.cards.get(card["id"])
        assert card["excluded"] == ["owned.py"]
    assert card["checks"]["ok"] and card["paths"] == ["z.md"]
    assert blob(card["bundle"]["commit"]) == blob(first)
    assert rt.cards.decide(card["id"], card["rev"], card["version"], "accept", "accept") == "accepted"
    assert asyncio.run(rt.delivery.transition(card["id"], rt.generation)) == "restoring"
    active = rt.journal.current()
    source_checkout(rt.repo, active["previous"], active["bundle"], active["generation"])
    rt.db.close()
    rt = Runtime(tmp_path, active["generation"])
    rt.ready()
    assert not (rt.repo / "skip.md").exists()

    (work / "z.md").write_bytes(b"updated\r\nlast\r\n")
    second = commit("z.md")
    follow = preview(second)
    assert follow["start"] == first and not follow["conflicts"] and follow["checks"]["ok"]
    assert blob(follow["bundle"]["commit"]) == blob(second)
    rt.db.close()


@pytest.mark.parametrize("bounces,path,allowed,legacy", [
    (0, "one", True, None), (1, "one", False, None), (2, "one", True, None),
    (2, "other", True, None), (2, "skipped", False, None), (2, "omitted", False, None),
    (2, "one", True, "untouched"), (2, "skipped", False, "untouched"),
    (2, "omitted", False, "untouched"), (2, "one", True, "commented"),
])
def test_next_range_after_restoring_an_applied_upstream(tmp_path, monkeypatch, bounces, path, allowed, legacy):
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

    next_tip = commit("one", path) if legacy and path != "one" else commit(path)
    pending = preview(next_tip) if bounces == 2 and path == "one" and not legacy else None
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

    if legacy:
        # Persist an initial preview using the exclusion rule from the old controller.
        with monkeypatch.context() as old:
            old.setattr(imports, "_restored", lambda *_: False)
            stale = preview(next_tip)
        assert (stale["rev"], stale["version"], stale["state"]) == (1, 2, "review")
        assert not stale["checks"]["ok"] and applied["id"] in stale["blocked_by"]
        if legacy == "commented":
            previous = imports.upstream_cards(rt.cards)
            ctx = rt.context()
            ctx["active"] = ctx.pop("base")
            replacement = imports.build_preview(previous, next_tip, **ctx)
            assert replacement["inspected"]["checks"]["ok"]
            assert decide(stale, "comment") == "commented"
            stale_replacement = imports.record_preview(rt.cards, replacement, previous)
            assert rt.cards.get(stale_replacement)["state"] == "outdated"
            owner_card = rt.cards.get(stale["id"])
            assert owner_card["state"] == "review" and owner_card["comments"] == ["LOCAL-PRIVATE"]
        rt.db.close()
        rt = Runtime(tmp_path, gen)
        monkeypatch.setattr("emrg.fork.instance.refresh", lambda _: next_tip)
        before = rt.cards.all()
        asyncio.run(rt.upstream())
        if legacy == "commented" or path == "omitted":
            assert rt.cards.all() == before and rt.upstream_status == "unchanged"
        else:
            fresh = rt.cards.all()[0]
            assert rt.upstream_status == "new" and len(rt.cards.all()) == len(before) + 1
            assert fresh["id"] != stale["id"] and fresh["state"] == "review"
            assert fresh["checks"]["ok"] is allowed and fresh["applications"] == 0
            assert fresh["blocked_by"] == ([] if allowed else [skipped["id"]])
            assert rt.cards.get(stale["id"])["state"] == "outdated"
            assert decide(stale, "accept") == "stale"
            assert rt.cards.get(skipped["id"])["state"] == "rejected"
            assert rt.cards.get(applied["id"])["excluded"] == ["docs/omitted.md"]
        after = rt.cards.all()
        asyncio.run(rt.upstream())
        assert rt.cards.all() == after and rt.upstream_status == "unchanged"
        rt.db.close()
        return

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
