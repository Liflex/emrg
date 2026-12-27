from types import SimpleNamespace

from emrg.fork.bundles import fingerprint
from emrg.fork.cards import Cards
from emrg.fork.initiative_archive import archive_options
from emrg.fork.initiative_cards import InitiativeCards
from emrg.fork.initiative_cases import NOTES
from emrg.fork.initiative import Queue
from emrg.fork.journal import Journal
from emrg.fork.state import open_state


def _card(number, quality, cost, resilience, *, topic="restore"):
    commit = f"{number:040x}"
    revision = f"{number:064x}"
    patch = {NOTES: f"{number:064x}"}
    proof = dict(ready=True, revision=revision)
    provenance = dict(evaluator="evaluator", comparison=f"{number + 1:064x}", review=fingerprint(proof),
                      control_cases=3, repeats=2)
    record = dict(id=commit, topic=topic, revision=revision, base="f" * 40, check_suite="frozen-plan",
                  paths=[NOTES], patch=fingerprint(patch), checks={"independent": True}, isolated=True,
                  allowed=True, quality=quality, cost=cost, resilience=resilience, provenance=provenance)
    return dict(id=str(number), rev=1, version=0, source="initiative", state="review", paths=[NOTES], changes=patch,
                bundle={"commit": commit, "policy": {"initiative": revision, "base": record["base"],
                                                          "proof": provenance["review"]}},
                proof=proof, checks={"independent": True}, evidence={"archive_candidate": record,
                                                                      "comparison": provenance["comparison"]})


def _options(rows, **changes):
    pinned = dict(base="f" * 40, paths=[NOTES], evaluator="evaluator", excluded=[], rejected=set())
    return archive_options("restore", rows, **{**pinned, **changes})


def test_archive_uses_checked_resilient_variants_and_owner_filters():
    cards = [_card(1, .9, 6, .6), _card(2, .5, 2, .7), _card(3, .7, 6, .9), _card(4, .6, 9, .8)]
    denied = _card(5, 1, 0, 1)
    denied["state"] = "rejected"
    fake = _card(6, 1, 0, 1)
    fake["proof"]["revision"] = "different revision"
    outside = _card(7, 1, 0, 1, topic="dependency")
    cards[0].update(checks={}, approved=False, blockers=["base_changed"])
    rows = [*cards, denied, fake, outside]
    selected = _options(rows)
    assert {row["id"] for row in selected} == {card["bundle"]["commit"] for card in cards[:3]}
    assert all(row["copy_only"] and row["recheck_required"] and row["provenance"]["repeats"] == 2 for row in selected)
    assert all(not {"approval", "owner_decision", "permissions", "source", "patch", "checks"} & row.keys()
               for row in selected)
    assert _options(rows, evaluator="changed") == _options(rows, excluded=["emrg/Fork"]) == []
    blocked = _options(rows, rejected={fingerprint(cards[0]["changes"])})
    assert cards[0]["bundle"]["commit"] not in {row["id"] for row in blocked}
    active = _options(rows, base=cards[0]["bundle"]["commit"])
    assert cards[0]["bundle"]["commit"] not in {row["id"] for row in active}


def test_archive_reads_persisted_card_and_follows_linked_redaction(tmp_path):
    row = _card(1, 1, 3, 1)
    db = open_state(tmp_path, "local")
    cards = Cards(db)
    with db:
        cards.save(row, "initiative_review")
    db.close()

    db = open_state(tmp_path, "local")
    try:
        cards = Cards(db)
        assert _options(cards.all())[0]["id"] == row["bundle"]["commit"]
        runtime = SimpleNamespace(cards=cards, db=db, journal=Journal(db), initiatives=Queue(tmp_path, "local"))
        lifecycle = InitiativeCards(runtime)
        with db:
            lifecycle._save(row["id"], {"context": {"sources": ["note:901:1"], "goal": "restore"}})
        assert lifecycle.revoke_basis(901)["redacted"]
        assert not _options(cards.all())
        assert "evidence" not in cards.get(row["id"])
        assert all("archive_candidate" not in event[0] for event in db.execute("SELECT snapshot FROM events"))
    finally:
        db.close()
