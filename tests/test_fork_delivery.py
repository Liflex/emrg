import asyncio
import pytest
from bootstrap.launch import select_source
from emrg.fork.state import open_state
from emrg.fork.activity import Activity
from emrg.fork.evolution import inspect_change
from emrg.fork.imports import preview_import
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


def test_reviewed_nonprotected_upstream_change_keeps_ordinary_source_delivery(tmp_path):
    repo, base = repository(tmp_path)
    d = Delivery(open_state(tmp_path, "local"), Activity(), repo, base, lambda: {})
    d.source = True
    trees = tmp_path / "trees"
    work = Trees(repo, trees).prepare(base, "upstream")
    (work / "owned.py").write_text("value=2\n", encoding="utf-8")
    git(work, "commit", "-am", "Synthetic ordinary upstream update")
    tip = git(work, "rev-parse", "HEAD")
    cid = preview_import(d.db, "upstream", tip, repo=repo, root=trees, active=base, modules={})
    card = d.cards.get(cid)
    target = card["bundle"]["commit"]
    assert d.cards.decide(cid, card["rev"], card["version"], "accept", "owner") == "accepted"
    assert asyncio.run(d.transition(cid, 1)) == "restoring"
    select_source(tmp_path, dict(source=True, repo=str(repo), initial=base), 2)
    d.ready(2)
    assert git(repo, "rev-parse", "HEAD") == target


@pytest.mark.parametrize("path", ["emrg/agent.py", "emrg/gui/nav-policy.js", "new.py", "new.toml"])
def test_ordinary_owner_review_does_not_authorize_protected_paths(tmp_path, path):
    repo, base = repository(tmp_path)
    d = Delivery(open_state(tmp_path, "one"), Activity(), repo, base, lambda: {})
    d.source = True
    work = Trees(repo, tmp_path / "trees").prepare(base, "protected")
    file = work / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("value=2\n", encoding="utf-8")
    git(work, "add", "--", path)
    git(work, "commit", "-m", "Synthetic protected file")
    checks = inspect_change(work, base, {}, authorized=[path])
    checks["checks"]["ok"] = True  # Simulate otherwise valid owner review and checks.
    cid = d.cards.create("local", base, "owner-reviewed protected file")
    d.cards.review(cid, 1, **checks)
    assert d.cards.decide(cid, 1, 2, "accept", "owner") == "accepted"
    assert asyncio.run(d.transition(cid, 1)) == "blocked"
    assert d.cards.get(cid)["blockers"] == ["initiative_protection"]
    assert d.journal.current()["bundle"] == base
