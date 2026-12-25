import pytest
from bootstrap.launch import source_checkout
from emrg.fork.trees import git, Trees
from tests.test_fork_trees import repository


def test_source_in_place_and_rollback(tmp_path):
    repo,initial=repository(tmp_path)
    branch=git(repo,"branch","--show-current")
    work=Trees(repo,tmp_path/"trees").prepare(initial,"demo")
    (work/"owned.py").write_text("value=2")
    git(work,"commit","-am","local")
    target=git(work,"rev-parse","HEAD")
    (repo/"other.py").write_text("owner edits")
    with pytest.raises(ValueError):
        source_checkout(repo,initial,target,2)
    assert (repo/"other.py").read_text()=="owner edits"
    (repo/"other.py").write_text("original")
    source_checkout(repo,initial,target,2)
    assert (repo/"owned.py").read_text()=="value=2"
    assert git(repo,"rev-parse",branch)==initial
    source_checkout(repo,target,initial,3)
    assert (repo/"owned.py").read_text()=="original"
    assert git(repo,"rev-parse","HEAD")==initial

def test_reload_waits_and_adopts_local_commit(tmp_path):
    import asyncio
    from emrg.fork.activity import Activity
    from emrg.fork.delivery import Delivery
    from emrg.fork.state import open_state
    repo,initial=repository(tmp_path)
    d=Delivery(open_state(tmp_path,"one"),Activity(),repo,initial,lambda:{})
    d.source=True
    token=d.activity.enter("chat")
    (repo/"other.py").write_text("mine")
    git(repo,"commit","-am","owner")
    assert d.reload_source(1)=="draining"
    assert d.journal.current()["bundle"]==initial
    d.activity.leave(token)
    assert d.reload_source(1)=="restoring"
    d.ready(2)
    assert d.journal.current()["bundle"]==git(repo,"rev-parse","HEAD")
    assert d.journal.current()["previous"]==initial


def controller(tmp_path):
    import json
    from emrg.fork.instance import Runtime
    repo, initial = repository(tmp_path)
    (tmp_path / "install.json").write_text(json.dumps(dict(
        format=1, repo=str(repo), initial=initial, source=True)))
    return Runtime(tmp_path, 1)


@pytest.mark.parametrize("first,second", [("reload_source","rollback"), ("rollback","reload_source")])
def test_switch_requests_do_not_overwrite_each_other(tmp_path, first, second):
    import asyncio
    runtime = controller(tmp_path)
    with runtime.db:
        runtime.db.execute("UPDATE active SET previous=?", ("a"*40,))
    active = runtime.journal.current()
    ticket = runtime.activity.enter("terminal")
    assert runtime.handle(dict(active, op=first))["status"] == "ok"
    assert runtime.handle(dict(active, op=second))["status"] == "busy"
    assert asyncio.run(runtime.tick()) == "draining"
    assert runtime.handle(dict(active, op=second))["status"] == "busy"
    assert runtime.pending_switch == ("reload_source" if first == "reload_source" else active["previous"])
    runtime.activity.leave(ticket)
    runtime.db.close()


def test_clear_background_does_not_fall_back_to_chat(tmp_path):
    from tests.test_fork_native import models
    from emrg.fork.instance import Runtime
    runtime = controller(tmp_path)
    models(runtime.profiles)
    for scope in ("background", "chat/two"):
        assert runtime.handle(dict(op="select", scope=scope, clear=True))["status"] == "ok"
    with pytest.raises(ValueError):
        runtime.handle(dict(op="select", scope="default", clear=True))
    runtime.db.close()
    reopened = Runtime(tmp_path, 1)
    with pytest.raises(ValueError, match="needs_model"):
        reopened.profiles.choice("background")
    assert reopened.profiles.choice("chat/two")["id"] == "alpha"
    reopened.journal.enqueue("test", "one", "private-cli")
    assert "private-cli" not in str(reopened.handle(dict(op="snapshot", desktop=True)))
    assert reopened.handle(dict(op="badge")) == dict(status="ok", count=0, generation=1)
    assert reopened.handle(dict(op="select", scope="chat/two", clear=True, desktop=True,
                                window_generation=0))["status"] == "stale"
    reopened.schedule.save(dict(kind="feedback", paths=["demo.py"], feedback="example", dialog="d"), 0)
    import asyncio
    asyncio.run(reopened.tick())
    assert reopened.schedule.current()["due"] == 86400
    assert "private-cli" in str(reopened.handle(dict(op="snapshot")))
    reopened.db.close()


def test_window_lease_pauses_new_work_until_ack_or_expiry(tmp_path, monkeypatch):
    import asyncio
    import time
    runtime = controller(tmp_path)
    active = runtime.journal.current()
    req = dict(op="window_reserve", desktop=True, generation=1, bundle=active["bundle"])
    assert runtime.handle(req)["status"] == "stale"
    req["expires"] = int(time.time()*1000)+8000
    assert runtime.handle(dict(req, bundle="a"*40))["status"] == "stale"
    assert runtime.handle(dict(req, desktop=False))["status"] == "stale"
    job = runtime.activity.enter("terminal")
    assert runtime.handle(req)["status"] == "busy"
    runtime.activity.leave(job)
    ticket = runtime.handle(req)["ticket"]
    assert runtime.handle(req)["status"] == "busy"
    assert runtime.handle(dict(op="reload_source", generation=1))["status"] == "busy"
    assert runtime.handle(dict(op="can_send", sid="one"))["status"] == "busy"
    assert runtime.handle(dict(op="snapshot"))["draining"]
    assert asyncio.run(runtime.tick()) == "draining"
    with pytest.raises(ValueError):
        runtime.activity.enter("chat")
    release = dict(req, op="window_release", ticket=ticket)
    assert runtime.handle(dict(release, op="window_validate"))["status"] == "ok"
    assert runtime.activity.draining
    assert runtime.handle(dict(release, ticket="older"))["status"] == "stale"
    assert runtime.handle(release)["status"] == "ok"
    assert not runtime.activity.draining
    assert runtime.handle(req)["ticket"] != ticket
    assert runtime.handle(release)["status"] == "stale"
    with monkeypatch.context() as m:
        now = time.monotonic()
        m.setattr(time, "monotonic", lambda: now+91)
        assert not runtime.window_busy()
        assert runtime.handle(dict(release, op="window_validate"))["status"] == "stale"
    assert not runtime.activity.draining
    runtime.db.close()
