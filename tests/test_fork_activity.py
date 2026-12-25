from emrg.fork.activity import Activity
import pytest


def test_child_after_drain():
    activity = Activity()
    turn = activity.enter("turn")
    terminal = activity.enter("terminal")
    assert set(activity.drain()) == {turn,terminal}
    child = activity.enter("child",parent=turn)
    with pytest.raises(ValueError):
        activity.enter("cycle")
    activity.leave(turn)
    with pytest.raises(ValueError):
        activity.enter("child",parent=turn)
    assert child in activity.blockers()
    activity.leave(child)
    activity.leave(terminal)
    assert activity.drain()==[]
    activity.resume()
    assert activity.enter("cycle")
