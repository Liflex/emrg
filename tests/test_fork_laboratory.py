import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from emrg.fork import laboratory
from emrg.fork.initiative import Queue
from emrg.fork.laboratory import Lab, card_policy
from emrg.fork.trials import freeze_trial
from emrg.sandbox.contract import SandboxUnavailableError


class Lease:
    def __init__(self):
        self.active = True
        self.job = dict(id="repair", lease="lease-1", generation=3, kind="defect")

    def valid(self, job):
        return self.active and job == self.job


def git(repo, *args, data=None):
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.check_output(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "core.autocrlf=false", "-c", "commit.gpgSign=false", *args],
        cwd=repo, env=env, input=data,
    )


def repository(root, files):
    root.mkdir()
    git(root, "init", "-q")
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    git(root, "add", "--", ".")
    git(root, "commit", "-qm", "Synthetic base")
    return git(root, "rev-parse", "HEAD").decode().strip()


def trial(base, job_id="repair"):
    pins = dict(revision=base, solver="s1", developer="d1", evaluator="e1",
                instructions="i1", model="m1", reasoning="low", environment="appcontainer")
    return freeze_trial(dict(id=job_id, kind="defect", rollback=base, selection="external-db",
                             min_gain=1, repeats=2,
                             limits=dict(attempts=1, seconds=20, calls=1, tokens=1000),
                             cases=[dict(id="pending", family="restart", split="hidden", role="target",
                                         route="direct", expected={"state": "open"})]), pins)


@pytest.fixture
def solution(tmp_path):
    repo = tmp_path / "repo"
    base = repository(repo, {"solver.py": "old\r\nkeep\n", "private.py": "undisclosed\n",
                             "tests/test_solver.py": "assert True\n"})
    queue = Lease()
    return repo, base, queue, Lab(repo, tmp_path / "lab", queue)


def authorize(solution, *, policy=lambda: card_policy([]), checks=None, **overrides):
    _, base, queue, lab = solution
    spec = dict(base=base, plan=trial(base), goal=dict(kind="defect", effect="restore the receipt"),
                sources=["solver.py"], editable=["solver.py"], checks=checks, policy=policy)
    spec.update(overrides)
    return lab.authorize(queue.job, **spec)


def replace(lab, job, old="old", new="fixed", path="solver.py"):
    return lab.step(job, dict(op="replace", path=path, old=old, new=new))


def test_changes_use_git_blob_and_seal_only_exact_revision(solution, monkeypatch):
    repo, base, queue, lab = solution
    job = queue.job
    (repo / "solver.py").write_text("owner work", encoding="utf-8")
    git(repo, "add", "--", "solver.py")
    refs = git(repo, "show-ref")
    index = (repo / ".git/index").read_bytes()
    assert authorize(solution, checks={"fixed": ([sys.executable], 2)})["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    assert lab.step(job, {"op": "read", "path": "solver.py"})["text"] == "old\r\nkeep\n"
    assert replace(lab, job)["status"] == "ok"
    assert replace(lab, job, "keep", "still")["status"] == "ok"
    result = lab.step(job, {"op": "changes"})
    assert result["changes"] == [dict(path="solver.py", old="old\r\nkeep\n", new="fixed\r\nstill\n",
                                      operation="replace")]
    assert lab.step(job, {"op": "seal", "revision": result["revision"]})["status"] == "blocked"

    def sandbox(argv, work, timeout):
        assert argv == [sys.executable] and timeout == 2
        assert sorted(path.name for path in work.iterdir()) == ["solver.py"]
        assert (work / "solver.py").read_bytes() == b"fixed\r\nstill\n"
        return subprocess.CompletedProcess(argv, 0, b"ignored", b"ignored")

    monkeypatch.setattr(laboratory, "run_isolated", sandbox)
    assert lab.step(job, {"op": "run", "name": "fixed"})["status"] == "ok"
    assert lab.seal(job, revision="stale")["status"] == "blocked"
    sealed = lab.seal(job, revision=result["revision"])
    assert sealed["status"] == "ok" and sealed["tree"] != base
    commit = sealed["commit"]
    assert git(repo, "show", f"{commit}:solver.py") == b"fixed\r\nstill\n"
    assert git(repo, "show", f"{commit}:private.py") == b"undisclosed\n"
    assert git(repo, "rev-parse", f"{commit}^").decode().strip() == base
    assert git(repo, "rev-parse", "HEAD").decode().strip() == base
    assert git(repo, "show-ref") == refs
    assert (repo / ".git/index").read_bytes() == index
    assert (repo / "solver.py").read_text(encoding="utf-8") == "owner work"


def test_only_current_controller_scope_and_policy(solution):
    _, base, queue, lab = solution
    job = queue.job
    assert lab.step(job, {"op": "open"})["status"] == "blocked"
    bad_plan = dict(trial(base), job="another")
    assert authorize(solution, plan=bad_plan)["status"] == "blocked"
    assert authorize(solution, sources=["solver.py", "tests/test_solver.py"],
                     editable=["tests/test_solver.py"])["status"] == "blocked"
    policy = dict(excluded=[".github/workflows/omitted.yml"],
                  rejected=[dict(path=".github/workflows/rejected.yml", old="old\n", new="rejected-feature\n")])
    assert authorize(solution, policy=lambda: policy)["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    for path in ("../solver.py", "SOLVER.py", "solver.py:stream", "private.py", ".git/config"):
        assert lab.step(job, {"op": "read", "path": path})["status"] == "blocked"
        assert replace(lab, job, path=path)["status"] == "blocked"
    assert replace(lab, job, old="absent")["status"] == "blocked"
    assert replace(lab, job, new="rejected-feature")["status"] == "blocked"
    assert replace(lab, job, new="memory personalization")["status"] == "blocked"
    assert replace(lab, job)["status"] == "ok"
    policy["excluded"] = ["solver.py"]
    assert lab.step(job, {"op": "changes"})["status"] == "blocked"
    policy["excluded"] = []
    queue.active = False
    assert lab.step(job, {"op": "changes"})["status"] == "blocked"


def test_no_host_fallback(solution, monkeypatch):
    repo, _, queue, lab = solution
    job = queue.job
    assert authorize(solution, checks={"smoke": ([sys.executable, "-B"], 2)})["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    assert replace(lab, job)["status"] == "ok"
    calls = []

    def unavailable(argv, workspace, timeout):
        calls.append(tuple(argv))
        raise SandboxUnavailableError("fork", f"private detail: {repo}")

    monkeypatch.setattr(laboratory, "run_isolated", unavailable)
    assert lab.step(job, {"op": "run", "name": "smoke", "argv": ["outside"]})["status"] == "blocked"
    assert calls == []
    result = lab.step(job, {"op": "run", "name": "smoke"})
    assert result == {"status": "blocked", "reason": "isolation_unavailable"}
    assert calls == [(sys.executable, "-B")]
    revision = lab.step(job, {"op": "changes"})["revision"]
    assert lab.seal(job, revision=revision)["status"] == "blocked"


def test_stale_queue_during_policy_check_discards_read(tmp_path):
    repo = tmp_path / "repo"
    base = repository(repo, {"solver.py": "old\n"})
    queue = Queue(tmp_path / "control", "fixture")
    queue.configure("auto", ["defect"], ["synthetic / model"], "v", 0)
    queue.submit("defect", "repair", ["synthetic-source"])
    job = queue.claim(300, 1)
    lab = Lab(repo, tmp_path / "lab", queue)
    stop_on_check = False

    def policy():
        if stop_on_check:
            queue.stop()
        return card_policy([])

    assert lab.authorize(job, base=base, plan=trial(base, job["id"]), sources=["solver.py"],
                         editable=["solver.py"], goal=dict(kind="defect", effect="restore the receipt"),
                         policy=policy)["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    stop_on_check = True
    assert lab.step(job, {"op": "read", "path": "solver.py"}) == {"status": "blocked", "reason": "stale_job"}


def test_revisions_distinguish_modes_after_move_and_create(solution, monkeypatch):
    repo, _, queue, lab = solution
    git(repo, "update-index", "--chmod=+x", "solver.py")
    git(repo, "commit", "-qm", "Executable fixture")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    job = queue.job
    monkeypatch.setattr(laboratory, "permits", lambda *_: True)
    assert authorize((repo, base, queue, lab), editable=["solver.py", "moved.py"], verdict={})["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    content = "old\r\nkeep\n"
    assert lab.step(job, dict(op="move", path="solver.py", to="moved.py", old=content))["status"] == "ok"
    moved = lab.step(job, {"op": "changes"})
    assert lab.step(job, dict(op="delete", path="moved.py", old=content))["status"] == "ok"
    assert lab.step(job, dict(op="create", path="moved.py", text=content))["status"] == "ok"
    created = lab.step(job, {"op": "changes"})
    assert all(result["status"] == "ok" for result in (moved, created))
    assert moved["revision"] != created["revision"]


def test_refuses_link_entries_and_a_replaced_base(solution):
    repo, _, queue, lab = solution
    job = queue.job
    assert authorize(solution)["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    link = git(repo, "hash-object", "-w", "--stdin", data=b"../synthetic-private").decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{link},linked.py")
    git(repo, "commit", "-qm", "Add synthetic link")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    assert lab.step(job, {"op": "changes"}) == {"status": "blocked", "reason": "stale_base"}
    other = Lab(repo, lab.root, queue)
    assert authorize((repo, base, queue, other), sources=["solver.py", "linked.py"]) == {
        "status": "blocked", "reason": "unsafe_source",
    }


def test_card_policy_keeps_prior_omissions_and_rejections():
    policy = card_policy([
        dict(source="upstream", state="applied", paths=["solver.py"], excluded=["one.py"]),
        dict(source="upstream", state="cancelled", paths=["two.py"], excluded=["three.py"]),
        dict(source="initiative", state="rejected", paths=["four.py"]),
        dict(source="initiative", state="review", paths=["solver.py"]),
    ])
    assert set(policy["excluded"]) == {"one.py", "two.py", "three.py", "four.py"}


@pytest.mark.skipif(os.name != "nt", reason="Windows AppContainer")
def test_real_named_run_returns_only_status(solution):
    _, _, queue, lab = solution
    cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
    assert authorize(solution, checks={"source-present": ([str(cmd), "/d", "/c", "type", "solver.py"], 10)})[
        "status"] == "ok"
    opened = lab.step(queue.job, {"op": "open"})
    assert lab.step(queue.job, {"op": "run", "name": "source-present"}) == {
        "status": "ok", "revision": opened["revision"], "returncode": 0,
    }


@pytest.mark.skipif(os.name != "nt", reason="Windows AppContainer")
def test_real_isolation_external_notes_databases(tmp_path):
    repo = tmp_path / "repo"
    notes = "emrg/fork/notes.py"
    source_paths = ["emrg/__init__.py", "emrg/fork/__init__.py", "emrg/fork/state.py", notes]
    files = {path: Path(path).read_text(encoding="utf-8") for path in source_paths}
    base = repository(repo, files)
    queue = Lease()
    lab = Lab(repo, tmp_path / "lab", queue)
    job = queue.job
    assert authorize((repo, base, queue, lab), sources=source_paths, editable=[notes])["status"] == "ok"
    assert lab.step(job, {"op": "open"})["status"] == "ok"
    assert replace(lab, job, '"clarify" if clarify else "open"',
                   '"open" if clarify else "clarify"', notes)["status"] == "ok"
    private = tmp_path / "synthetic-private"
    private.write_bytes(b"outside")
    harness = f'''
from pathlib import Path
import subprocess
import sys
outside = Path({str(private)!r})
for operation in (outside.read_bytes, lambda: outside.write_bytes(b"wrong")):
    try:
        operation()
    except PermissionError:
        pass
    else:
        raise AssertionError("outside access")
assert subprocess.run([sys.executable, "-I", "-S", "-B", "-c",
                       "from pathlib import Path; Path(" + repr(str(outside)) + ").read_bytes()"],
                      capture_output=True).returncode == 1
assert not (Path.cwd() / "src" / ".git").exists()
sys.path.insert(0, str(Path.cwd() / "src"))
from emrg.fork.notes import Notes
Notes(Path("fixture"), "test").put("project", "request", "owner", "Synthetic note")
'''
    database = "fixture/test/notes.sqlite3"
    receipts = "fixture/test/note-receipts.sqlite3"
    for baseline, expected in ((True, "open"), (False, "clarify")):
        result = lab.evaluate(job, harness, python_root=Path(sys.base_prefix), baseline=baseline,
                              artifacts=(database, receipts))
        assert result["status"] == "ok", result
        assert result["revision"] == (base if baseline else lab.step(job, {"op": "changes"})["revision"])
        for artifact, table in ((database, "notes"), (receipts, "receipts")):
            with sqlite3.connect(":memory:") as db:
                db.deserialize(result["artifacts"][artifact])
                assert db.execute(f"SELECT state FROM {table}").fetchall() == [(expected,)]
    assert private.read_bytes() == b"outside"
