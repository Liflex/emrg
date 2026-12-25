import asyncio
from tests.test_fork_delivery import setup_delivery


def test_late_rollback(tmp_path):
    d,cid = setup_delivery(tmp_path)
    original = d.journal.current()["bundle"]
    asyncio.run(d.transition(cid,1))
    d.ready(2)
    d.journal.enqueue("one","a","question")
    d.journal.receive("one",2)
    d.journal.start("one",2)
    d.journal.finish("one",2,"latest")
    assert asyncio.run(d.rollback(original,2)) == "restoring"
    d.ready(3)
    assert d.journal.current()["bundle"] == original
    assert d.db.execute("SELECT result FROM jobs").fetchone()[0] == "latest"
    d.db.execute("PRAGMA user_version=9")
    assert asyncio.run(d.rollback(d.journal.current()["previous"],3)) == "blocked"
    assert d.journal.current()["phase"] == "running"
