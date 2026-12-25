import pytest
from emrg.fork.state import open_state
from emrg.fork.bundles import prepare_bundle, verify_bundle
from emrg.fork.conditions import resolve_condition
from emrg.fork.cards import Cards
from tests.test_fork_trees import repository


@pytest.mark.parametrize("case", ["ok","missing","failed","outside"])
def test_conditional_revision(tmp_path,case):
    repo, base = repository(tmp_path)
    ui = repo / "ui.js"
    ui.write_text("A")
    bundle = prepare_bundle(repo,{},{"base":base,"checks":["syntax"]})
    cards = Cards(open_state(tmp_path, "one"))
    cid = cards.create("local",base,"summary")
    cards.review(cid,1,bundle=bundle,checks={"ok":True},paths=["owned.py","other.py"],
                 diff="A",changes={"owned.py":"x","other.py":"y"})
    cards.decide(cid,1,2,"condition","ok","omit other",{"omit":["other.py"]})
    child = dict(bundle=bundle,paths=["owned.py"],diff="B",
                 changes={"owned.py":"x" if case!="outside" else "new"})
    checks = {} if case=="missing" else {"syntax":case!="failed"}
    result = resolve_condition(cards.db,cid,child,checks)
    assert result == ("waiting" if case=="ok" else "review")
    assert cards.get(cid)["rev"] == 2
    if case!="ok":
        assert resolve_condition(cards.db,cid,child,{"syntax":True}) == "review"
    ui.write_text("B")
    assert not verify_bundle(bundle)
