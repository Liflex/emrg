from concurrent.futures import ThreadPoolExecutor
import pytest
from emrg.fork.state import open_state
from emrg.fork.cards import Cards
from emrg.fork.control import Control


def test_racing_decisions(tmp_path):
    cards = Cards(open_state(tmp_path, "one"))
    cid = cards.create("local", "base", "summary")
    assert cards.decide(cid,1,1,"accept","early") == "unchecked"
    cards.review(cid, 1, diff="change", checks={"ok":True}, bundle={"digest":"test"})
    def accept(i):
        other = Cards(open_state(tmp_path, "one"))
        return other.decide(cid,1,2,"accept",str(i))
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(accept,[1,2]))
    assert sorted(results) == ["accepted", "stale"]
    assert results == [accept(1), accept(2)]
    with pytest.raises(ValueError):
        cards.decide(cid,1,2,"reject","1")
    assert cards.get(cid)["applications"] == 0
    assert cards.decide(cid,1,3,"cancel","3") == "cancelled"
    assert cards.decide(cid,1,4,"accept","4") == "closed"


def test_non_owner(tmp_path):
    ctl = Control(open_state(tmp_path, "one"))
    for peer in ("agent", "chat", "module"):
        assert ctl.dispatch(peer, {"op":"decide","action":"accept"})["status"] == "denied"

def test_owner_can_pause_before_commit(tmp_path):
    cards = Cards(open_state(tmp_path, "one"))
    cid = cards.create("local", "base", "summary")
    cards.review(cid,1,diff="change",checks={"ok":True},bundle={"digest":"test"})
    assert cards.decide(cid,1,2,"accept","one")=="accepted"
    assert cards.decide(cid,1,3,"defer","two")=="deferred"
    assert cards.decide(cid,1,3,"accept","three")=="stale"
    assert cards.decide(cid,1,4,"accept","four")=="accepted"
