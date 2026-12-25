"""End-to-end source handoff against a disposable Git repository."""
import asyncio

import pytest

from bootstrap.launch import restore, select_source
from emrg.fork.activity import Activity
from emrg.fork.delivery import Delivery
from emrg.fork.evolution import inspect_change
from emrg.fork.state import open_state
from emrg.fork.trees import Trees, git
from tests.test_fork_trees import repository


def candidate(tmp_path):
    repo, base = repository(tmp_path)
    delivery = Delivery(open_state(tmp_path, "local"), Activity(), repo, base, lambda: {})
    delivery.source = True
    work = Trees(repo, tmp_path / "trees").prepare(base, "review")
    (work / "owned.py").write_text("value=2")
    git(work, "commit", "-am", "local")
    cid = delivery.cards.create("local", base, "summary")
    delivery.cards.review(cid, 1, **inspect_change(work, base, {}))
    delivery.cards.decide(cid, 1, 2, "accept", "rid")
    return delivery, cid, {"source": True, "repo": str(repo), "initial": base}


def test_bad_start_returns_to_last_good_checkout(tmp_path):
    d, cid, cfg = candidate(tmp_path)
    assert asyncio.run(d.transition(cid, 1)) == "restoring"
    select_source(tmp_path, cfg, 2)
    assert git(d.repo, "rev-parse", "HEAD") != cfg["initial"]
    assert restore(tmp_path)
    select_source(tmp_path, cfg, 3)
    assert git(d.repo, "rev-parse", "HEAD") == cfg["initial"]
    d.ready(3)
    assert d.cards.get(cid)["state"] == "review"
    assert "startup_failed" in d.cards.get(cid)["blockers"]
    assert not d.journal.current()["previous"]
    assert not restore(tmp_path)


def test_auto_restore_never_overwrites_uncommitted_edits(tmp_path):
    d, cid, cfg = candidate(tmp_path)
    asyncio.run(d.transition(cid, 1))
    select_source(tmp_path, cfg, 2)
    path = d.repo / "owned.py"
    path.write_text("owner work")
    assert restore(tmp_path)
    with pytest.raises(ValueError):
        select_source(tmp_path, cfg, 3)
    assert path.read_text() == "owner work"
    assert not restore(tmp_path)
    path.write_text("value=2")
    select_source(tmp_path, cfg, 3)
    assert git(d.repo, "rev-parse", "HEAD") == cfg["initial"]
