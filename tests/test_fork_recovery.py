"""End-to-end source handoff against a disposable Git repository."""
import asyncio
import json
from pathlib import Path
import runpy
import shutil
import sqlite3
import sys
import time

import pytest

from bootstrap import launch
from bootstrap.launch import restore, select_source
from emrg.fork import observations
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


def test_refused_protected_start_retains_the_clean_previous_checkout(tmp_path):
    d, _, cfg = candidate(tmp_path)
    work = Trees(d.repo, tmp_path / "trees").prepare(cfg["initial"], "legacy")
    (work / "new.toml").write_text("flag = true\n", encoding="utf-8")
    git(work, "add", "--", "new.toml")
    git(work, "commit", "-m", "Synthetic legacy protected selection")
    target = git(work, "rev-parse", "HEAD")
    d.journal.switch(1, target)
    with pytest.raises(PermissionError, match="stable activation binding"):
        select_source(tmp_path, cfg, 2)
    assert git(d.repo, "rev-parse", "HEAD") == cfg["initial"]
    assert restore(tmp_path)
    select_source(tmp_path, cfg, 3)
    d.ready(3)
    assert d.journal.current()["bundle"] == cfg["initial"]


def test_launcher_restores_if_process_cannot_start(tmp_path):
    delivery, cid, cfg = candidate(tmp_path)
    observations.configure(tmp_path, "local", int(time.time()))
    assert asyncio.run(delivery.transition(cid, 1)) == "restoring"
    failed = delivery.journal.current()["bundle"]
    bootstrap = Path(launch.__file__).parent
    for name in ("launch.py", "authority.py"):
        shutil.copyfile(bootstrap / name, tmp_path / name)
    supervise = runpy.run_path(str(tmp_path / "launch.py"))["supervise"]
    cfg["python"] = str(tmp_path / "missing-python.exe")
    assert supervise(tmp_path, cfg) == 2
    assert git(delivery.repo, "rev-parse", "HEAD") == cfg["initial"]
    assert delivery.journal.current()["generation"] == 3
    assert not restore(tmp_path)
    with sqlite3.connect(tmp_path / "local" / "control.sqlite3") as db:
        attempts = db.execute("SELECT version FROM launcher_failures ORDER BY rowid").fetchall()
    assert attempts == [(failed,), (cfg["initial"],)]


@pytest.mark.parametrize("interference", [None, "dirty", "wrong_head", "forged", "known", "pending"])
def test_failed_manual_protected_reload_returns_to_verified_running_tree(tmp_path, monkeypatch, interference):
    repo, _ = repository(tmp_path)
    entry = repo / "emrg/fork/__main__.py"
    entry.parent.mkdir(parents=True)
    for folder in (entry.parent.parent, entry.parent):
        (folder / "__init__.py").touch()
    good = (
        "import sys\nfrom pathlib import Path\n"
        "with (Path(sys.argv[1]) / 'synthetic-imports').open('a') as log:\n"
        "    log.write(sys.argv[2] + '\\n')\n"
    )
    entry.write_text(good, encoding="utf-8")
    git(repo, "add", "--", "emrg")
    git(repo, "commit", "-m", "Synthetic working controller")
    base = git(repo, "rev-parse", "HEAD")
    cfg = dict(format=1, source=True, repo=str(repo), python=sys.executable, initial=base)
    (tmp_path / "install.json").write_text(json.dumps(cfg), encoding="utf-8")
    for name in ("launch.py", "authority.py"):
        shutil.copyfile(Path(launch.__file__).with_name(name), tmp_path / name)
    supervise = runpy.run_path(str(tmp_path / "launch.py"))["supervise"]
    d = Delivery(open_state(tmp_path, "local"), Activity(), repo, base, lambda: {})
    d.source = True
    call = launch.subprocess.call
    attempts = []
    failed = unrelated = None

    def run_child(command, **kwargs):
        nonlocal failed, unrelated
        generation = int(command[-1])
        attempts.append(generation)
        result = call(command, **kwargs)
        if generation == 1:
            assert result == 0
            d.ready(1)
            if interference == "forged":
                work = Trees(repo, tmp_path / "trees").prepare(base, "unrelated")
                (work / "emrg/other.py").write_text("flag = True\n", encoding="utf-8")
                git(work, "add", "--", "emrg/other.py")
                git(work, "commit", "-m", "Unrelated protected tree")
                unrelated = git(work, "rev-parse", "HEAD")
            entry.write_text(good + "raise SystemExit(7)\n", encoding="utf-8")
            git(repo, "commit", "-am", "Synthetic failing protected controller")
            failed = git(repo, "rev-parse", "HEAD")
            assert d.reload_source(1) == "restoring"
            if interference == "pending":
                assert restore(tmp_path)
            return 42
        if generation == 2:
            assert result == 7
            if interference == "dirty":
                entry.write_text("# owner edit\n", encoding="utf-8")
            if interference == "wrong_head":
                git(repo, "commit", "--allow-empty", "-m", "Owner selected a different HEAD")
                unrelated = git(repo, "rev-parse", "HEAD")
            if interference == "forged":
                with d.db:
                    d.db.execute("UPDATE active SET previous=?", (unrelated,))
                    d.db.execute("INSERT INTO versions VALUES (?,?)", (
                        unrelated, json.dumps(dict(root=str(repo), commit=unrelated, manual=True))))
                git(repo, "update-ref", "refs/emrg/running", unrelated)
            if interference == "known":
                with d.db:
                    d.db.execute("INSERT INTO initiative_commits VALUES (?)", (failed,))
        if generation == 3:
            assert result == 0
            d.ready(3)
        return result

    monkeypatch.setattr(launch.subprocess, "call", run_child)
    if interference is None:
        assert supervise(tmp_path, cfg) == 0
        assert attempts == [1, 2, 3]
        assert (tmp_path / "synthetic-imports").read_text() == "1\n2\n3\n"
        assert git(repo, "rev-parse", "HEAD") == base
        git(repo, "switch", "--detach", failed)
        with d.db:
            d.db.execute("UPDATE active SET phase='restoring' WHERE generation=3")
        with pytest.raises(PermissionError, match="stable activation binding"):
            select_source(tmp_path, cfg, 3)
        assert git(repo, "rev-parse", "HEAD") == failed
    else:
        assert supervise(tmp_path, cfg) == 2
        assert attempts == ([1] if interference == "pending" else [1, 2])
        assert git(repo, "rev-parse", "HEAD") == (unrelated if interference == "wrong_head" else failed)
        if interference == "dirty":
            assert entry.read_text(encoding="utf-8") == "# owner edit\n"
    assert not restore(tmp_path)


def test_stable_supervisor_admits_only_selected_source_before_child_import(tmp_path):
    repo, _ = repository(tmp_path)
    package = repo / "emrg/fork"
    package.mkdir(parents=True)
    for folder in (package.parent, package):
        (folder / "__init__.py").touch()
    (package / "__main__.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "with (Path(sys.argv[1]) / 'synthetic-imports').open('a') as log:\n"
        "    log.write(sys.argv[2] + '\\n')\n", encoding="utf-8")
    git(repo, "add", "--", "emrg")
    git(repo, "commit", "-m", "Synthetic launcher entry point")
    base = git(repo, "rev-parse", "HEAD")
    cfg = dict(format=1, source=True, repo=str(repo), python=sys.executable, initial=base)
    (tmp_path / "install.json").write_text(json.dumps(cfg), encoding="utf-8")
    bootstrap = Path(launch.__file__).parent
    for name in ("launch.py", "authority.py"):
        shutil.copyfile(bootstrap / name, tmp_path / name)
    db = open_state(tmp_path, "local")
    Delivery(db, Activity(), repo, base, lambda: {})
    supervise = runpy.run_path(str(tmp_path / "launch.py"))["supervise"]
    assert supervise(tmp_path, cfg) == 0
    imports = tmp_path / "synthetic-imports"
    assert imports.read_text() == "1\n"
    git(repo, "commit", "--allow-empty", "-m", "Different synthetic HEAD")
    with db:
        db.execute("INSERT INTO initiative_commits VALUES (?)", (git(repo, "rev-parse", "HEAD"),))
    assert supervise(tmp_path, cfg) == 2
    assert imports.read_text() == "1\n"
