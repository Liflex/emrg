import subprocess
import sys
import pytest


def test_tree_is_not_identity(tmp_path, monkeypatch):
    from emrg.fork.state import bind, chat_dir, open_state
    from emrg.session import session_dir
    root = tmp_path / "data"
    original = tmp_path / ".emrg"
    original.mkdir()
    (original / "profile").write_bytes(b"untouched")
    trees = [tmp_path / name for name in ("a", "b")]
    for tree in trees:
        tree.mkdir()
    db = open_state(root, "first")
    monkeypatch.setenv("EMRG_FORK_HOME", str(root / "first"))
    path = subprocess.check_output([sys.executable, "-c", "from emrg.home_layout import home_root;print(home_root())"], text=True)
    assert path.strip() == str(root / "first")
    bind(db, "work", trees[0])
    before = session_dir(trees[0], "s")
    bind(db, "work", trees[1])
    trees[0].rmdir()
    assert before == session_dir(trees[1], "s") == chat_dir(root, "first", "work", "s")
    assert before != chat_dir(root, "second", "work", "s")
    assert session_dir(tmp_path, "s") != before
    assert (original / "profile").read_bytes() == b"untouched"
    with pytest.raises(ValueError):
        bind(db, "other", trees[1])
    with pytest.raises(ValueError):
        chat_dir(root, "first", "..", "s")
    db.close()
