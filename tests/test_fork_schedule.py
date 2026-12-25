from emrg.fork.state import open_state
from emrg.fork.schedule import Schedule


def test_opt_in_and_skip_missed_slots(tmp_path):
    db=open_state(tmp_path,"one")
    s=Schedule(db)
    assert s.due(10) is None
    data=dict(feedback="help",paths=["sample.py"],kind="feedback",dialog="main",secret="skip")
    s.save(data,10)
    assert s.due(11) is None
    task=Schedule(db).due(10+86400*5)
    assert task["feedback"]=="help" and "secret" not in task
    assert Schedule(db).due(10+86400*5) is None
    s.clear()
    assert Schedule(db).due(10+86400*6) is None
