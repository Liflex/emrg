from emrg.fork.trees import Trees, git
import pytest


def repository(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init")
    for name in ("owned.py", "other.py"):
        (repo / name).write_text("original")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    return repo, git(repo, "rev-parse","HEAD")


def test_dirty_checkout(tmp_path):
    repo, base = repository(tmp_path)
    trees = Trees(repo,tmp_path / "trees")
    (repo / "owned.py").write_text("staged")
    git(repo,"add","owned.py")
    (repo / "owned.py").write_text("unstaged")
    (repo / "extra").write_text("extra")
    work = trees.prepare(base,"proposal")
    (work / "owned.py").write_text("new")
    (work / "other.py").write_text("unrelated")
    tip = trees.capture(work, ["owned.py"], {"owned.py": "original"})
    assert git(work,"diff","--name-only",base,tip) == "owned.py"
    assert trees.sync(tip) == "deferred"
    assert git(repo,"show",":owned.py") == "staged"
    assert (repo / "owned.py").read_text() == "unstaged"
    assert (repo / "extra").read_text() == "extra"
    with pytest.raises(ValueError):
        trees.order("owned.py","different","replacement")
    trees.order("owned.py","unstaged","new")
    assert git(repo,"show",":owned.py") == "staged"
    with pytest.raises(ValueError):
        trees.order("../bad",None,"bad")
