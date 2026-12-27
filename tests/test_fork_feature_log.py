import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from emrg.fork.cards import Cards
from emrg.fork import feature_log
from emrg.fork.feature_log import handle_feature_log


COMMIT = "a" * 40
OTHER = "b" * 40


@pytest.fixture
def stand(tmp_path, monkeypatch):
    translations = {lang: dict(title=f"Committed {lang}", summary="Public summary", verify="Public test")
                    for lang in ("en", "ru", "zh")}
    committed = json.dumps(dict(version=1, features=[
        dict(id="deferred-requests", origin="fork", area="core", revision="4dbdaa5a", text=translations),
    ]))

    def git(repo, *args):
        assert repo == Path(feature_log.__file__).resolve().parents[2]
        assert args == ("--no-lazy-fetch", "cat-file", "blob", f"{COMMIT}:docs/fork-features.json")
        return committed

    monkeypatch.setattr(feature_log, "git", git)
    with sqlite3.connect(tmp_path / "controller.sqlite3") as db:
        active = {"generation": 4, "phase": "running", "bundle": COMMIT}
        runtime = SimpleNamespace(cards=Cards(db), generation=4, observation_revision=COMMIT,
                                  journal=SimpleNamespace(current=lambda: active),
                                  window_busy=lambda: False,
                                  activity=SimpleNamespace(draining=False))
        def send(action="list", **kwargs):
            return handle_feature_log(runtime, {
                "desktop": True, "window_generation": 4, "generation": 4,
                "action": action, **kwargs,
            })
        yield runtime, send


def transition(cards, cid, state, **fields):
    card = cards.get(cid)
    card.update(state=state, **fields)
    with cards.db:
        cards.save(card, state)


def test_real_delivery_states_and_reversion(stand):
    runtime, send = stand
    cards = runtime.cards
    initiative = cards.create("initiative", "base", "Private initiative", state="review",
                              paths=["modules/version-summary/panel.json"])
    upstream = cards.create("upstream", "base", "Private upstream", state="committed",
                            paths=["emrg/fork/foo.py"], bundle={"commit": "a" * 40})
    rejected = cards.create("order", "base", "Private rejected", state="rejected")

    def entries():
        return {entry["id"]: entry for entry in send()["local"]}

    assert entries()[f"card:{initiative}"]["status"] == "pending"
    ready = entries()[f"card:{upstream}"]
    assert ready["status"] == "pending"
    assert ready["revision"] is None
    assert ready["history"] == []
    assert f"card:{rejected}" not in entries()

    transition(cards, upstream, "applied", applications=1)
    transition(cards, initiative, "applied", applications=1, bundle={"commit": "b" * 40})
    assert entries()[f"card:{upstream}"]["status"] == "shipped"
    assert entries()[f"card:{upstream}"]["origin"] == "upstream"
    assert entries()[f"card:{initiative}"]["area"] == "module"
    assert entries()[f"card:{initiative}"]["origin"] == "fork"
    transition(cards, upstream, "rolled_back")
    reverted = entries()[f"card:{upstream}"]
    assert reverted["status"] == "reverted"
    assert reverted["revision"] == "a" * 40
    assert [event["status"] for event in reverted["history"]] == ["shipped", "reverted"]


def test_local_fields_are_projected_and_never_used_for_the_draft(stand, monkeypatch):
    runtime, send = stand
    private = r"C:\private\personal@example.invalid"
    cid = runtime.cards.create("initiative", "base", f"Summary {private}", state="applied",
                               comments=[private], diff=private, dialog=private, permissions=[private],
                               paths=[private], proof={"text": private}, evidence={"note": private},
                               bundle={"root": private, "commit": "c" * 40}, applications=1)
    key = f"card:{cid}"
    entry, = send()["local"]
    assert entry["summary"] == f"Summary {private}"
    assert private not in json.dumps({**entry, "summary": ""}, ensure_ascii=False)
    def reject_full_card_read():
        pytest.fail("A draft must not load private card bodies")

    with monkeypatch.context() as patch:
        patch.setattr(runtime.cards, "all", reject_full_card_read)
        for locale in ("en", "ru", "zh"):
            reply = send("draft", id=key, lang=locale, expected_revision=entry["draft_revision"])
            assert reply["status"] == "ok"
            assert reply["draft"]
            assert all(value not in reply["draft"] for value in (private, cid, "c" * 40, "Summary"))

    # Initiative revocation retains the installation identity but scrubs the old text.
    runtime.cards.db.execute("DELETE FROM events WHERE cid=?", (cid,))
    transition(runtime.cards, cid, "applied", summary=f"Never display {private}", redacted=True,
               installed_commit="c" * 40, bundle=None)
    entry, = send()["local"]
    assert entry["summary"] is None and entry["revision"] == "c" * 40
    assert entry["status"] == "shipped"
    assert private not in json.dumps(send(), ensure_ascii=False)


def test_curated_catalog_uses_all_languages_and_no_revision_in_draft(stand):
    _, send = stand
    reply = send()
    assert reply["catalog_version"] == 1
    item = next(item for item in reply["catalog"] if item["id"] == "catalog:deferred-requests")
    assert item["status"] == "shipped"
    assert item["revision"] == "4dbdaa5a"
    assert item["draft_revision"] == COMMIT
    for lang in ("en", "ru", "zh"):
        description = item["text"][lang]
        assert all(description[key] for key in ("title", "summary", "verify"))
        draft = send("draft", id=item["id"], lang=lang, expected_revision=item["draft_revision"])["draft"]
        assert description["title"] in draft and item["revision"] not in draft


def test_draft_rejects_stale_active_catalog_or_changed_local_card(stand):
    runtime, send = stand
    cid = runtime.cards.create("order", "base", "Pending fixture", state="review")
    listed = send()
    item, = listed["catalog"]
    card, = listed["local"]
    assert send("draft", id=item["id"], lang="ru") == {"status": "invalid"}
    runtime.journal.current()["bundle"] = OTHER
    assert send("draft", id=item["id"], lang="ru", expected_revision=item["draft_revision"]) == {"status": "stale"}
    runtime.observation_revision = OTHER
    assert send("draft", id=item["id"], lang="ru", expected_revision=item["draft_revision"]) == {"status": "stale"}
    runtime.journal.current()["bundle"] = COMMIT
    runtime.observation_revision = COMMIT
    transition(runtime.cards, cid, "applied")
    assert send("draft", id=card["id"], lang="en", expected_revision=card["draft_revision"]) == {"status": "stale"}


def test_invalid_catalog_keeps_the_local_journal_available(stand, tmp_path, monkeypatch):
    runtime, send = stand
    invalid = tmp_path / "fork-features.json"
    invalid.write_text('{"version": 1, "features": [{"id": "incomplete"}]}', encoding="utf-8")
    monkeypatch.setattr(feature_log, "git", lambda *_: invalid.read_text(encoding="utf-8"))
    runtime.cards.create("order", "base", "Pending fixture", state="review")
    reply = send()
    assert reply["catalog"] == [] and reply["catalog_version"] is None
    assert reply["local"][0]["status"] == "pending"


def test_shortlist_is_idempotent_persistent_and_accepts_only_existing_entries(stand):
    runtime, send = stand
    cid = runtime.cards.create("feedback", "base", "Local improvement", state="waiting")
    key = f"card:{cid}"
    assert send("shortlist", id=key, selected=1) == {"status": "invalid"}
    assert send("shortlist", id="card:missing", selected=True) == {"status": "not_found"}
    assert send("shortlist", id=key, selected=True)["local"][0]["shortlisted"] is True
    assert send("shortlist", id=key, selected=True)["local"][0]["shortlisted"] is True
    db_path = Path(runtime.cards.db.execute("PRAGMA database_list").fetchone()[2])
    with sqlite3.connect(db_path) as db:
        other = SimpleNamespace(**{**vars(runtime), "cards": Cards(db)})
        assert handle_feature_log(other, {
            "desktop": True, "window_generation": 4, "generation": 4, "action": "list",
        })["local"][0]["shortlisted"] is True
    assert send("shortlist", id=key, selected=False)["local"][0]["shortlisted"] is False


def test_handler_requires_matching_desktop_and_running_generation(stand):
    runtime, send = stand
    assert send(desktop=False) == {"status": "denied"}
    assert send(desktop=1) == {"status": "denied"}
    assert send(window_generation=True) == {"status": "stale"}
    assert send(window_generation=3) == {"status": "stale"}
    assert send(generation=3) == {"status": "stale"}
    assert send(generation=4.0) == {"status": "stale"}
    assert send(action=[]) == {"status": "invalid"}
    runtime.journal.current()["phase"] = "restoring"
    assert send() == {"status": "stale"}
    runtime.journal.current()["phase"] = "running"
    runtime.activity.draining = True
    assert send() == {"status": "busy"}
