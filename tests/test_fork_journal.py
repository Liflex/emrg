import pytest
from emrg.fork.state import open_state


def test_restart_after_receive(tmp_path):
    from emrg.fork.journal import Journal
    db = open_state(tmp_path, "one")
    j = Journal(db)
    assert j.enqueue("r", "s", "текст") == "r"
    assert j.receive("r", 1)
    db.close()
    j = Journal(open_state(tmp_path, "one"))
    assert not j.receive("r", 1)
    assert j.recover()["jobs"] == ["r"]
    assert j.switch(1, "next") == 2
    with pytest.raises(ValueError):
        j.switch(1, "old")
    with pytest.raises(ValueError):
        j.enqueue("r", "s", "another")
    with pytest.raises(ValueError):
        j.start("r", 2)
    with j.db:
        j.db.execute("UPDATE active SET phase='running'")
    assert j.start("r", 2)
    assert j.recover()["inspect"] == ["r"]
    assert not j.start("r", 2)
    assert j.slot("a", "2026-01-01")
    assert not j.slot("a", "2026-01-01")


def test_unknown_version(tmp_path):
    db = open_state(tmp_path, "one")
    db.execute("pragma user_version=9")
    db.close()
    with pytest.raises(ValueError):
        open_state(tmp_path, "one")
