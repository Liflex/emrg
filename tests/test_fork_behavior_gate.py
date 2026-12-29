import ast
import asyncio
from io import BytesIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
import sys
from zipfile import ZipFile

import pytest

from emrg.fork.bundles import fingerprint
from emrg.fork.cards import Cards
from emrg.fork.evolution import cycle, inspect_change
from emrg.fork.instance import Runtime
from emrg.fork.probe import _outcome, _sealed_paths
from emrg.fork.state import open_state
from emrg.fork.trees import git, git_bytes, read


_OWNER_GUARD = "_ALTERNATIVE_TARGET.match(tail)"
_PERSONA = "emrg/fork/persona_context.py"
_CHECKS = "emrg/fork/self_checks.py"
_TURN_CHECKS = "emrg/fork/turn_checks.py"
_OBSERVATIONS = "emrg/fork/observations.py"
_SESSION = "emrg/session.py"


@pytest.fixture(scope="module")
def source():
    root = Path(__file__).resolve().parents[1]
    return git_bytes(root, "archive", "--format=zip", "HEAD", "emrg", "bootstrap", "modules")


@pytest.fixture
def desktop(tmp_path, source, monkeypatch):
    repo = tmp_path / "r"
    with ZipFile(BytesIO(source)) as archive:
        archive.extractall(repo, [n for n in archive.namelist() if not n.startswith("emrg/gui/")])
    git(repo, "init")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Synthetic Desktop source")
    base = git(repo, "rev-parse", "HEAD")
    # Keep both the disposable probe and its redirected stdio in the test evidence tree.
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    with open_state(tmp_path / "state", "one") as db:
        yield repo, base, db
    db.close()


def _edit(path, old, new):
    return dict(path=path, old=old, new=new)


def _order(desktop, edits):
    repo, base, db = desktop
    task = dict(kind="order", repo=repo, root=repo.parent / "trees", base=base, modules={},
                context=dict(feedback="Synthetic repair"), paths=[edit["path"] for edit in edits],
                edits=edits)
    return Cards(db).get(asyncio.run(cycle(db, task)))


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
def test_baseline_and_persona_regression_require_owner_decision(desktop):
    repo, base, db = desktop
    good = _order(desktop, [_edit(_PERSONA, _OWNER_GUARD, "(" + _OWNER_GUARD + ")")])
    assert good["checks"]["startup"] is True
    assert good["checks"].get("behavior") is True
    assert good["checks"]["ok"] is True
    assert good["state"] == "review"
    assert git(repo, "rev-parse", "HEAD") == base

    bad = _order(desktop, [_edit(_PERSONA, _OWNER_GUARD, "False")])
    assert bad["checks"]["startup"] is True
    assert bad["checks"].get("behavior") is False
    assert bad["checks"]["ok"] is False
    assert Cards(db).decide(bad["id"], bad["rev"], bad["version"], "accept", "blocked") == "unchecked"
    assert git(repo, "rev-parse", "HEAD") == base


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
def test_frozen_fixtures_run_on_revision_and_same_candidate_recheck(desktop):
    repo, base, db = desktop
    evaluate = "async def _evaluate(check):"
    fake = evaluate + "\n    return None\n\n\nasync def _unused_evaluate(check):"
    card = _order(desktop, [
        _edit(_PERSONA, _OWNER_GUARD, "(" + _OWNER_GUARD + ")"),
        _edit(_CHECKS, evaluate, evaluate + "  # synthetic fixture edit"),
    ])
    assert card["checks"]["behavior"] is True
    cards = Cards(db)
    cid = card["id"]
    assert cards.decide(cid, card["rev"], card["version"], "revise", "revise", "Synthetic") == "editing"

    async def propose(_prompt):
        return json.dumps(dict(summary="Synthetic revision", files={
            _PERSONA: read(repo / _PERSONA).replace(_OWNER_GUARD, "False"),
            _CHECKS: read(repo / _CHECKS).replace(evaluate, fake),
        }))

    assert asyncio.run(cycle(db, dict(
        kind="revise", repo=repo, root=repo.parent / "trees", base=base, modules={},
        context=dict(feedback="Synthetic repair"), id=cid, operation="revise",
        paths=[_PERSONA, _CHECKS], propose=propose,
    ))) == cid
    revision = cards.get(cid)
    assert revision["rev"] == card["rev"] + 1
    assert revision["bundle"]["commit"] != card["bundle"]["commit"]
    assert revision["checks"]["startup"] is True
    assert revision["checks"]["behavior"] is False
    assert cards.decide(cid, revision["rev"], revision["version"], "accept", "blocked") == "unchecked"

    # Simulate the existing module invalidation path, then use the real recheck entry point.
    with db:
        revision.update(checks={}, blockers=["modules_changed"])
        cards.save(revision, "modules_changed")
    assert cards.decide(cid, revision["rev"], revision["version"], "recheck", "recheck") == "rechecking"
    runtime = SimpleNamespace(cards=cards, db=db, modules=SimpleNamespace(active=dict),
                              journal=SimpleNamespace(current=lambda: {"bundle": base}))
    asyncio.run(Runtime.recheck(runtime, cards.get(cid)))
    rechecked = cards.get(cid)
    assert rechecked["bundle"]["digest"] == revision["bundle"]["digest"]
    assert rechecked["checks"]["startup"] is True
    assert rechecked["checks"]["behavior"] is False
    assert rechecked["state"] == "review"
    assert cards.decide(cid, rechecked["rev"], rechecked["version"], "accept", "blocked-again") == "unchecked"


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
def test_server_subdirectory_and_erased_check_contract(desktop):
    repo, _, _ = desktop
    source = read(repo / _OBSERVATIONS)
    statements = ast.parse(source).body
    manifest, = (node for node in statements if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == "SELF_CHECKS"
                         for target in node.targets))
    old = ast.get_source_segment(source, manifest)
    empty_manifest = "SELF_CHECKS = ()"
    card = _order(desktop, [
        _edit("emrg/server/subdir/synthetic.py", "", "VALUE = 1\n"),
        _edit(_OBSERVATIONS, old, empty_manifest),
    ])
    edited = git_bytes(repo, "show", f"{card['bundle']['commit']}:{_OBSERVATIONS}")
    compile(edited, _OBSERVATIONS, "exec")
    erased = ast.parse(edited).body[statements.index(manifest)]
    assert ast.literal_eval(erased.value) == ()
    assert card["checks"]["startup"] is True
    assert card["checks"]["behavior"] is False
    assert card["checks"]["ok"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
@pytest.mark.parametrize("broken", [_CHECKS, _TURN_CHECKS])
def test_candidate_checks_must_remain_available(desktop, broken):
    repo, _, db = desktop
    if broken == _CHECKS:
        old = "async def _evaluate(check):"
        new = old + '\n    if check == "usage_24h":\n        return "unavailable"'
    else:
        old, new = read(repo / broken), "# Synthetic empty helper\n"
    card = _order(desktop, [_edit(broken, old, new)])
    assert card["checks"]["startup"] is True
    assert card["checks"]["behavior"] is False
    assert card["checks"]["ok"] is False
    assert Cards(db).decide(card["id"], card["rev"], card["version"], "accept", "blocked") == "unchecked"


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
def test_session_settings_control_passes_behavior_and_waits_for_owner(desktop):
    repo, base, _ = desktop
    source = read(repo / _SESSION)
    helper, = (node for node in ast.parse(source).body
               if isinstance(node, ast.FunctionDef) and node.name == "_merge_meta_settings")
    original = ast.get_source_segment(source, helper)
    good = _order(desktop, [_edit(_SESSION, original, original + "\n# Synthetic control")])
    assert good["checks"]["startup"] is True
    assert good["checks"]["behavior"] is True
    assert good["checks"]["ok"] is True
    assert good["state"] == "review"
    assert git(repo, "rev-parse", "HEAD") == base


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
@pytest.mark.parametrize(("old", "new", "hide_failure"), [
    ("merged = meta.copy()", "merged = {}", False),
    ("merged.pop(key, None)", "continue", False),
    ("updates = dict(changes or {})", 'updates = {"message_count": self._message_count, **(changes or {})}', True),
], ids=["preserve", "reset", "stale_count"])
def test_session_settings_mutation_blocks_proposal(desktop, monkeypatch, old, new, hide_failure):
    from emrg.fork import probe

    repo, base, db = desktop
    observed = []

    def outcome(result, expected):
        observed.extend(result.stdout.splitlines())
        return _outcome(result, expected)

    monkeypatch.setattr(probe, "_outcome", outcome)
    edits = [_edit(_SESSION, old, new)]
    if hide_failure:
        # A proposed check that always passes cannot override the frozen fixture.
        evaluate = "async def _evaluate(check):"
        bypass = '    if check == "session_settings":\n        return None'
        edits.append(_edit(_CHECKS, evaluate, evaluate + "\n" + bypass))
    bad = _order(desktop, edits)
    assert bad["checks"]["startup"] is True
    assert bad["checks"]["behavior"] is False
    assert bad["checks"]["ok"] is False
    assert [line for line in observed if line.endswith(b":failed")] == [b"session_settings:failed"]
    assert b"task_replay:ok" in observed
    assert Cards(db).decide(bad["id"], bad["rev"], bad["version"], "accept", "blocked") == "unchecked"
    assert git(repo, "rev-parse", "HEAD") == base


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows AppContainer")
@pytest.mark.parametrize("fault", ["id-only", "lost-original"])
def test_history_rewind_gate_rejects_archive_regressions(desktop, monkeypatch, fault):
    from emrg.fork import probe

    repo, base, db = desktop
    observed = []

    def outcome(result, expected):
        observed.append(result.stdout.splitlines())
        return _outcome(result, expected)

    monkeypatch.setattr(probe, "_outcome", outcome)
    match = "any(parsed == row and _record_digest(parsed) == _record_digest(row) for row in standing)"
    good = _order(desktop, [_edit(_SESSION, match, f"({match})")])
    assert good["checks"]["startup"] is True
    assert good["checks"]["behavior"] is True
    assert good["checks"]["ok"] is True
    assert good["state"] == "review"
    assert b"history_rewind:ok" in observed[-1]

    if fault == "id-only":
        mutation = _edit(_SESSION, match, "any(parsed.get('compact_id') == row.get('compact_id') for row in standing)")
    else:
        mutation = _edit(_SESSION, "archive_summary = self._summary_for_archive(summary, summaries)",
                         "archive_summary = summary")
    evaluate = "async def _evaluate(check):"
    bypass = evaluate + '\n    if check == "history_rewind":\n        return None'
    bad = _order(desktop, [mutation, _edit(_CHECKS, evaluate, bypass)])
    assert bad["checks"]["startup"] is True
    assert bad["checks"]["behavior"] is False
    assert bad["checks"]["ok"] is False
    assert [line for line in observed[-1] if line.endswith(b":failed")] == [b"history_rewind:failed"]
    assert b"session_settings:ok" in observed[-1]
    assert Cards(db).decide(bad["id"], bad["rev"], bad["version"], "accept", "blocked") == "unchecked"
    assert git(repo, "rev-parse", "HEAD") == base


def test_session_only_change_requires_behavior_probe(desktop, monkeypatch):
    repo, base, _ = desktop
    with (repo / _SESSION).open("a", encoding="utf-8") as file:
        file.write("\n# Synthetic session edit\n")
    git(repo, "add", _SESSION)
    git(repo, "commit", "-m", "Synthetic session edit")
    monkeypatch.setattr("emrg.fork.evolution.behavior_probe", lambda *_: (True, False))
    assert inspect_change(repo, base, {}, [_SESSION])["checks"]["behavior"] is False


def test_runtime_subdirectory_is_required_but_unrelated_python_is_not(desktop, monkeypatch):
    repo, base, _ = desktop
    path = "emrg/server/subdir/synthetic.py"
    (repo / path).parent.mkdir()
    (repo / path).write_text("VALUE = 1")
    git(repo, "add", path)
    git(repo, "commit", "-m", "Nested runtime edit")
    monkeypatch.setattr("emrg.fork.evolution.behavior_probe", lambda *_: (True, False))
    assert inspect_change(repo, base, {}, [path])["checks"]["behavior"] is False
    base = git(repo, "rev-parse", "HEAD")
    (repo / "unrelated.py").write_text("VALUE = 1")
    git(repo, "add", "unrelated.py")
    git(repo, "commit", "-m", "Unrelated edit")
    monkeypatch.setattr("emrg.fork.evolution.probe", lambda _: True)
    assert "behavior" not in inspect_change(repo, base, {})["checks"]


def test_conditional_edit_cannot_reuse_old_policy_to_pass_behavior(desktop, monkeypatch):
    repo, base, db = desktop
    monkeypatch.setattr("emrg.fork.evolution.behavior_probe", lambda *_: (True, True))
    legacy = _order(desktop, [
        _edit(_PERSONA, _OWNER_GUARD, "False"),
        _edit("unrelated.py", "", "VALUE = 1\n"),
    ])
    legacy["checks"].pop("behavior")
    legacy["bundle"]["policy"]["checks"].remove("behavior")
    legacy["bundle"].pop("digest")
    legacy["bundle"]["digest"] = fingerprint(legacy["bundle"])
    cards = Cards(db)
    with db:
        cards.save(legacy, "legacy_fixture")
    cid = legacy["id"]
    assert cards.decide(cid, legacy["rev"], legacy["version"], "condition", "condition",
                        "Synthetic omission", {"omit": ["unrelated.py"]}) == "checking"

    monkeypatch.setattr("emrg.fork.evolution.behavior_probe", lambda *_: (True, False))
    assert asyncio.run(cycle(db, dict(
        kind="condition", repo=repo, root=repo.parent / "trees", base=base, modules={},
        context=dict(feedback="Synthetic repair"), id=cid, operation="condition",
        paths=[_PERSONA, "unrelated.py"],
    ))) == cid
    revised = cards.get(cid)
    assert revised["state"] == "review"
    assert revised["checks"]["behavior"] is False
    assert revised["checks"]["ok"] is False
    assert cards.decide(cid, revised["rev"], revised["version"], "accept", "blocked") == "unchecked"


@pytest.mark.parametrize("output", [
    b"ready\n", b"a:ok\nready\n", b"a:ok\nb:unavailable\nready\n",
    b"a:ok\nb:ok\nc:ok\nready\n", b"a:ok\nb:ok\nb:ok\nready\n",
    b"a:ok\nb:ok\nready\nextra\n",
])
def test_partial_or_unexpected_output_fails(output):
    assert _outcome(CompletedProcess([], 0, output), ("a", "b"))[1] is False


def test_only_complete_successful_probe_passes():
    output = b"a:ok\nb:ok\nready\n"
    assert _outcome(CompletedProcess([], 0, output), ("a", "b")) == (True, True)
    assert _outcome(CompletedProcess([], 1, output), ("a", "b")) == (False, False)


def test_probe_copies_nested_runtime_sources():
    runtime = "emrg/server/gui/nested/runtime.py"
    assert list(_sealed_paths([runtime, "emrg/gui/runtime.py"])) == [Path(runtime)]
