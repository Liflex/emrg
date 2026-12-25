import json
from pathlib import Path
import pytest
from emrg.fork.state import open_state
from emrg.fork.cards import Cards
from emrg.fork.modules import Modules, catalog


def test_disable_between_accept_and_activate(tmp_path):
    db = open_state(tmp_path,"one")
    cards = Cards(db)
    modules = Modules(db,Path("modules"))
    mid = "version-summary"
    with pytest.raises(ValueError):
        with modules.acquire(mid):
            pass
    assert modules.set_enabled(mid, True, ["version.read"]) == "changed"
    cid = cards.create("local","base","summary",state="waiting")
    assert modules.set_enabled(mid, True, ["version.read"]) == "unchanged"
    assert cards.get(cid)["state"] == "waiting"
    with modules.acquire(mid) as call:
        modules.set_enabled(mid,False,[])
        assert call["version"] == "1.0.0"
        with pytest.raises(ValueError):
            with modules.acquire(mid):
                pass
    assert cards.get(cid)["state"] == "review"


def test_catalog_errors(tmp_path):
    assert catalog(tmp_path,1) == []
    for mid, dep in [("a","b"),("b","a"),("c","a")]:
        d = tmp_path / mid
        d.mkdir()
        (d/"module.json").write_text(json.dumps(dict(id=mid,version="1",api=[1,1],
            requires=[dep],permissions=[],kind="panel")))
    assert all(m["error"] for m in catalog(tmp_path,1))
