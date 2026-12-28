import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from bootstrap.launch import select_source
from emrg.fork.activity import Activity
from emrg.fork.cards import Cards
from emrg.fork.delivery import Delivery
from emrg.fork import feature_log
from emrg.fork.feature_log import handle_feature_log
from emrg.fork.imports import preview_import, record_preview, upstream_cards
from emrg.fork.state import open_state
from emrg.fork.trees import Trees, git
from tests.test_fork_trees import repository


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
        assert args in [
            ("--no-lazy-fetch", "cat-file", "blob", f"{commit}:docs/fork-features.json")
            for commit in (COMMIT, OTHER)
        ]
        return committed

    monkeypatch.setattr(feature_log, "git", git)
    with sqlite3.connect(tmp_path / "controller.sqlite3") as db:
        db.row_factory = sqlite3.Row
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
    upstream = cards.create("upstream", OTHER, "Private upstream", state="committed",
                            paths=["emrg/fork/foo.py"], bundle={"commit": COMMIT},
                            checks={"ok": True}, agent_review="Адаптировать")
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
    runtime.journal.current()["bundle"] = OTHER
    runtime.observation_revision = OTHER
    reverted = entries()[f"card:{upstream}"]
    assert reverted["status"] == "reverted"
    assert reverted["revision"] == "a" * 40
    assert [event["status"] for event in reverted["history"]] == ["shipped", "reverted"]


def test_upstream_skip_decisions_survive_reopen_and_allow_no_community_actions(stand):
    runtime, send = stand
    cards = runtime.cards
    private = "PRIVATE-RECEIPT-ONLY"
    expected = {}
    skipped_card_ids = []
    for action, state, tip in (("reject", "rejected", "c" * 40),
                               ("cancel", "cancelled", "d" * 40),
                               ("skip_history", "rejected", "e" * 40)):
        conflict = ["history_changed"] if action == "skip_history" else []
        cid = record_preview(cards, dict(start=OTHER, tip=tip, base=COMMIT, blocked_by=[],
                             conflicts=conflict, work=f"C:/local/{private}",
                             inspected=dict(checks={"ok": not conflict}, paths=[f"emrg/{private}.py"],
                                            diff=private, bundle={"commit": "f" * 40, "root": private})),
                             upstream_cards(cards))
        card = cards.get(cid)
        skipped_card_ids.append(cid)
        key = f"card:{cid}"
        if action == "cancel":
            assert send("shortlist", id=key, selected=True)["status"] == "ok"
            assert cards.decide(cid, card["rev"], card["version"], "accept", "wait") == "accepted"
            card = cards.get(cid)
        assert cards.decide(cid, card["rev"], card["version"], action, action, private) == state
        at = cards.db.execute("SELECT at FROM events WHERE cid=? AND action=?", (cid, action)).fetchone()[0]
        expected[action] = dict(start=OTHER, tip=tip, decision=action, at=at, active=False)
        assert send("shortlist", id=key, selected=True) == {"status": "not_found"}
        for revision in (str(card["version"]), str(cards.get(cid)["version"])):
            assert send("draft", id=key, lang="ru", expected_revision=revision) == {"status": "not_found"}
        cards.decide(cid, card["rev"], cards.get(cid)["version"], "comment", f"note-{action}", private)

    unrelated = cards.create("order", COMMIT, private, state="review")
    assert cards.decide(unrelated, 1, 1, "reject", "unrelated") == "rejected"
    missing_application = cards.create("upstream", COMMIT, private, state="rolled_back", start=OTHER)
    transition(cards, missing_application, "rolled_back", bundle={"commit": "f" * 40})

    entries = send()["local"]
    assert {entry["upstream"]["decision"]: entry["upstream"] for entry in entries} == expected
    serialized = json.dumps(entries)
    assert len(entries) == 3
    assert all(value not in serialized for value in (private, *skipped_card_ids))
    for entry in entries:
        assert entry["status"] == "skipped"
        assert entry["revision"] is None and entry["summary"] is None and entry["history"] == []
        assert entry["shortlisted"] is False and "draft_revision" not in entry
        assert send("draft", id=entry["id"], lang="en", expected_revision="1") == {"status": "not_found"}
        assert send("shortlist", id=entry["id"], selected=True) == {"status": "not_found"}
        assert send("import", id=entry["id"]) == {"status": "invalid"}

    db_path = cards.db.execute("PRAGMA database_list").fetchone()[2]
    with sqlite3.connect(db_path) as db:
        reopened = SimpleNamespace(**{**vars(runtime), "cards": Cards(db)})
        assert handle_feature_log(reopened, {
            "desktop": True, "window_generation": 4, "generation": 4, "action": "list",
        })["local"] == entries


def test_upstream_merge_and_rollback_history_use_delivery_receipts(tmp_path):
    repo, base = repository(tmp_path)
    trees = tmp_path / "trees"
    install = dict(source=True, repo=str(repo), initial=base)
    db = open_state(tmp_path, "local")
    delivery = Delivery(db, Activity(), repo, base, lambda: {})
    delivery.source = True
    work = Trees(repo, trees).prepare(base, "upstream")
    (work / "owned.py").write_text("value=2\n", encoding="utf-8")
    git(work, "commit", "-am", "Synthetic upstream revision")
    tip = git(work, "rev-parse", "HEAD")
    cid = preview_import(db, "upstream", tip, repo=repo, root=trees, active=base, modules={})
    card = delivery.cards.get(cid)
    merge = card["bundle"]["commit"]
    assert merge not in (base, tip)

    def list_entries():
        active = delivery.journal.current()
        generation = active["generation"]
        runtime = SimpleNamespace(cards=delivery.cards, generation=generation, journal=delivery.journal,
                                  observation_revision=active["bundle"], activity=delivery.activity,
                                  window_busy=lambda: False)
        return handle_feature_log(runtime, {
            "desktop": True, "window_generation": generation, "generation": generation, "action": "list",
        })

    pending, = list_entries()["local"]
    assert pending["status"] == "pending" and "upstream" not in pending and pending["revision"] is None
    assert delivery.cards.decide(cid, card["rev"], card["version"], "accept", "owner") == "accepted"
    assert asyncio.run(delivery.transition(cid, 1)) == "restoring"
    assert delivery.cards.get(cid)["state"] == "committed"
    assert list_entries() == {"status": "stale"}
    select_source(tmp_path, install, 2)
    delivery.ready(2)
    applied, = list_entries()["local"]
    assert applied["status"] == "shipped"
    assert applied["revision"] == git(repo, "rev-parse", "HEAD") == merge
    assert applied["upstream"] == dict(start=base, tip=tip, decision="applied",
                                       at=applied["history"][0]["at"], active=True)

    for generation, target in enumerate((base, merge, base, merge), start=2):
        assert asyncio.run(delivery.rollback(target, generation)) == "restoring"
        select_source(tmp_path, install, generation + 1)
        delivery.ready(generation + 1)
        entry, = list_entries()["local"]
        assert entry["revision"] == merge
        assert entry["upstream"]["active"] is (target == merge)
        assert entry["status"] == ("shipped" if target == merge else "reverted")
        shipped, rolled_back = entry["history"]
        assert shipped == applied["history"][0]
        assert rolled_back["status"] == "reverted" and rolled_back["target_revision"] == base

    db.close()
    with open_state(tmp_path, "local") as reopened:
        delivery = Delivery(reopened, Activity(), repo, base, lambda: {})
        assert list_entries()["local"] == [entry]
    reopened.close()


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
