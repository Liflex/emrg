from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest

from emrg.fork.persona import Persona


ROUTE = "a" * 64
OTHER = "b" * 64
PROJECT = "registered-project-1"


def _edit(persona, name, text, project=PROJECT, **kwargs):
    if "expected_revision" not in kwargs:
        kwargs["expected_revision"] = persona.view(project)["documents"][name]["revision"]
    return persona.edit(project, name, text=text, reason="Синтетическая проверка", **kwargs)


def _active(persona):
    assert persona.configure(enabled=True, route_fingerprint=ROUTE, self_edit=True)["status"] == "ok"
    return persona.view(PROJECT, route_fingerprint=ROUTE)


def _agent(turn):
    return dict(source="agent", route_fingerprint=ROUTE,
                expected_generation=turn["settings"]["generation"],
                expected_snapshot=turn["snapshot"])


def test_off_and_exact_route_with_revocation(tmp_path):
    p = Persona(tmp_path, "local")
    local = p.view(PROJECT)
    assert local["status"] == "ok" and local["settings"]["enabled"] is False
    assert set(local["documents"]) == {"SOUL", "USER", "MEMORY", "TOOLS", "PROJECT"}
    assert "Кай" in local["documents"]["SOUL"]["text"]
    assert p.view(PROJECT, route_fingerprint=ROUTE) == {"status": "denied"}
    assert p.configure(enabled=True, route_fingerprint="provider credentials") == {"status": "invalid"}
    turn = _active(p)
    assert p.view(PROJECT, route_fingerprint=OTHER) == {"status": "denied"}
    assert p.view(PROJECT, route_fingerprint="") == {"status": "denied"}
    assert "reason" not in turn["documents"]["SOUL"]
    assert Persona(tmp_path, "second").authorize(ROUTE) is False
    assert Persona(tmp_path, "local").authorize(ROUTE, generation=turn["settings"]["generation"])
    p.configure(enabled=False)
    assert p.authorize(ROUTE) is False
    _active(p)
    assert p.authorize(ROUTE, generation=turn["settings"]["generation"]) is False
    assert p.configure(enabled=False, expected_generation=turn["settings"]["generation"]) == {
        "status": "stale"
    }


def test_concurrent_writers_and_request_retry(tmp_path):
    p = Persona(tmp_path, "local")
    base = p.view(PROJECT)["documents"]["SOUL"]["revision"]
    barrier = threading.Barrier(2)

    def write(number):
        barrier.wait(timeout=5)
        return Persona(tmp_path, "local").edit(
            PROJECT, "SOUL", text=f"# {number}", reason="Смена", expected_revision=base,
            request_id=f"request-{number}",
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(write, (0, 1)))
    assert {result["status"] for result in results} == {"ok", "stale"}
    winner = next(i for i, result in enumerate(results) if result["status"] == "ok")
    retry = dict(reason="Смена", expected_revision=base, request_id=f"request-{winner}")
    assert Persona(tmp_path, "local").edit(PROJECT, "SOUL", text=f"# {winner}", **retry) == results[winner]
    assert p.edit(PROJECT, "SOUL", text="other", **retry) == {"status": "conflict"}
    histories = p.history(PROJECT, "SOUL")["history"]
    assert len(histories) == 2 and histories[0]["reason"] == "Смена"


def test_agent_snapshot_tracks_all_files_and_user_needs_native_consent(tmp_path):
    p = Persona(tmp_path, "local")
    turn = _active(p)
    base = turn["documents"]["USER"]["revision"]
    args = dict(text="Синтетическое предпочтение", reason="Уточнение", expected_revision=base)
    assert p.edit(PROJECT, "USER", **args, **_agent(turn)) == {"status": "confirmation_required"}
    assert _edit(p, "MEMORY", "# Карта")["status"] == "ok"
    assert p.edit(PROJECT, "USER", **args, confirmed=True, **_agent(turn)) == {"status": "stale"}
    turn = p.view(PROJECT, route_fingerprint=ROUTE)
    assert p.edit(PROJECT, "USER", **args, confirmed=True, **_agent(turn))["status"] == "ok"
    turn = p.view(PROJECT, route_fingerprint=ROUTE)
    assert p.revert(PROJECT, "USER", reason="Откат", target_revision=base,
                    expected_revision=turn["documents"]["USER"]["revision"],
                    **_agent(turn)) == {"status": "confirmation_required"}
    p.configure(enabled=True, route_fingerprint=ROUTE, self_edit=False)
    turn = p.view(PROJECT, route_fingerprint=ROUTE)
    assert _edit(p, "SOUL", "# Новая редакция", **_agent(turn)) == {"status": "denied"}


def test_manual_markdown_reconciliation_is_explicit_and_versioned(tmp_path):
    p = Persona(tmp_path, "local")
    turn = _active(p)
    path = tmp_path / "local" / "persona" / "SOUL.md"
    base = turn["documents"]["SOUL"]["revision"]
    path.write_bytes(b"manual\r\n")
    assert p.view(PROJECT, route_fingerprint=ROUTE) == {"status": "conflict"}
    owner = p.view(PROJECT)["documents"]["SOUL"]
    assert owner["status"] == "external" and owner["external_text"] == "manual\n"
    assert _edit(p, "SOUL", "# From UI", expected_revision=base) == {"status": "conflict"}
    args = dict(expected_revision=base, reason="Ручная редакция", accept=True)
    path.write_text("changed again", encoding="utf-8")
    assert p.reconcile(PROJECT, "SOUL", **args,
                       expected_external=owner["external_revision"]) == {"status": "conflict"}
    owner = p.view(PROJECT)["documents"]["SOUL"]
    result = p.reconcile(PROJECT, "SOUL", **args, expected_external=owner["external_revision"])
    committed = p.view(PROJECT)["documents"]["SOUL"]
    assert result["revision"] == committed["revision"] != base
    assert committed["text"] == "changed again" and committed["source"] == "manual"


def test_revert_erase_purge_and_no_aba(tmp_path):
    p = Persona(tmp_path, "local")
    first = _edit(p, "MEMORY", "ERASURE_TEST_FIRST", request_id="first-edit")
    second = _edit(p, "MEMORY", "ERASURE_TEST_SECOND")
    reverted = p.revert(PROJECT, "MEMORY", reason="Откат", target_revision=first["revision"],
                        expected_revision=second["revision"])
    assert reverted["revision"] not in (first["revision"], second["revision"])
    assert p.view(PROJECT)["documents"]["MEMORY"]["text"] == "ERASURE_TEST_FIRST"
    erased = p.erase(PROJECT, "MEMORY", reason="Стереть", expected_revision=reverted["revision"])
    assert erased["status"] == "ok"
    p = Persona(tmp_path, "local")
    row = p.view(PROJECT)["documents"]["MEMORY"]
    assert row["text"] is None and row["revision"] == erased["revision"]
    assert p.revert(PROJECT, "MEMORY", reason="Откат", expected_revision=row["revision"],
                    target_revision=first["revision"]) == {"status": "missing"}
    assert _edit(p, "MEMORY", "ERASURE_TEST_FIRST", request_id="first-edit")["status"] == "stale"
    assert _edit(p, "MEMORY", "new", expected_revision=reverted["revision"]) == {"status": "stale"}
    assert all(b"ERASURE_TEST" not in file.read_bytes() for file in tmp_path.rglob("*") if file.is_file())
    assert _edit(p, "MEMORY", "new")["status"] == "ok"


def test_same_basename_project_isolation(tmp_path):
    from emrg.fork.intake import project_key

    left = project_key(tmp_path / "a" / "same")
    right = project_key(tmp_path / "b" / "same")
    p = Persona(tmp_path / "profile", "local")
    change = _edit(p, "PROJECT", "LEFT_ONLY", left)
    view = p.view(right)
    assert "LEFT_ONLY" not in repr(view)
    assert p.history(right, "PROJECT", change["revision"]) == {"status": "missing"}
    assert p.revert(right, "PROJECT", expected_revision=view["documents"]["PROJECT"]["revision"],
                    target_revision=change["revision"], reason="Cross-project") == {"status": "missing"}
    assert p.view("../same") == {"status": "invalid"}
    assert p.view(str(tmp_path / "a" / "same")) == {"status": "invalid"}
    assert p.view()["documents"].get("PROJECT") is None


def test_linked_document_and_git_tree_are_blocked(tmp_path):
    p = Persona(tmp_path / "profile", "local")
    snap = p.view(PROJECT)
    target = tmp_path / "outside.txt"
    target.write_bytes(b"OUTSIDE")
    path = tmp_path / "profile" / "local" / "persona" / "SOUL.md"
    path.unlink()
    os.link(target, path)
    assert p.view(PROJECT) == {"status": "blocked"}
    assert p.history(PROJECT, "SOUL") == {"status": "blocked"}
    assert p.edit(PROJECT, "SOUL", text="overwrite", reason="Linked path",
                  expected_revision=snap["documents"]["SOUL"]["revision"]) == {"status": "blocked"}
    assert target.read_bytes() == b"OUTSIDE"
    checkout = tmp_path / "source"
    checkout.mkdir()
    (checkout / ".git").write_text("gitdir: other", encoding="utf-8")
    assert Persona(checkout / "state", "local").view() == {"status": "blocked"}
    assert not (checkout / "state").exists()


def test_inherited_home_git_ignores_private_storage_and_blocks_indexed_paths(tmp_path, monkeypatch):
    from emrg.fork import persona_files
    from emrg.fork.knowledge import KnowledgeProxy

    home = tmp_path / "synthetic home"
    local = home / "AppData" / "Local"
    local.mkdir(parents=True)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(*args, repo=home):
        return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True,
                              capture_output=True, timeout=15).stdout

    git("init", "--quiet", "--template=")
    host_marker = Path.home() / ".git"
    original_info = persona_files._info

    def synthetic_info(path):
        # The default pytest temp can be under a separate, real home repository.
        return None if path == host_marker else original_info(path)

    monkeypatch.setattr(persona_files, "_info", synthetic_info)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    root = local / "EMRG данные"
    persona = Persona(root, "local")
    assert _edit(persona, "USER", "SYNTHETIC_PERSONA_PRIVATE")["status"] == "ok"
    _active(persona)
    projects = (PROJECT, "second-project")
    assert persona.view(projects[1])["status"] == "ok"  # seed both scopes before pinning
    turns = [persona.view(project, route_fingerprint=ROUTE) for project in projects]
    assert all(turn["status"] == "ok" for turn in turns)
    knowledge = KnowledgeProxy(root, "local")
    assert knowledge.configure(enabled=True, expected_generation="initial", request_id="enable")["status"] == "ok"
    assert knowledge.transfer("sqlite", expected_generation=knowledge.settings()["generation"],
                              request_id="transfer")["status"] == "ok"
    created = knowledge.put(PROJECT, subject="fixture", value="SYNTHETIC_KNOWLEDGE_PRIVATE",
                            reason="Synthetic", source="owner", request_id="put")
    assert created["status"] == "ok"
    journal = root / "local" / "persona" / "journal.json"
    database = root / "local" / "knowledge" / "records.sqlite3"
    git("check-ignore", "--", *(file.relative_to(home).as_posix() for file in (journal, database)))
    (home / "public.txt").write_text("Fixture", encoding="utf-8")
    git("add", ".")
    assert git("ls-files", "-z") == b"public.txt\0"

    restarted = Persona(root, "local")
    assert restarted.configure(enabled=True, route_fingerprint=OTHER)["status"] == "ok"
    for project, turn in zip(projects, turns):
        assert restarted.view(project, route_fingerprint=ROUTE,
                              expected_generation=turn["settings"]["generation"],
                              expected_snapshot=turn["snapshot"]) == {"status": "denied"}
    assert restarted.configure(enabled=True, route_fingerprint=ROUTE)["status"] == "ok"
    for project, turn in zip(projects, turns):
        assert restarted.view(project, route_fingerprint=ROUTE,
                              expected_generation=turn["settings"]["generation"],
                              expected_snapshot=turn["snapshot"]) == {"status": "stale"}

    guard = journal.parent / ".gitignore"
    original_guard = guard.read_bytes()
    guard.write_bytes(b"!*.json\n")
    assert restarted.view() == {"status": "blocked"}
    assert guard.read_bytes() == b"!*.json\n"
    guard.write_bytes(original_guard)

    for path in (journal, database):
        # Stage a harmless placeholder rather than placing private test records in Git.
        tracked = path.parent / "indexed-fixture"
        tracked.write_bytes(b"public fixture")
        git("add", "-f", "--", tracked.relative_to(home).as_posix())
        tracked.unlink()
    assert restarted.view() == {"status": "blocked"}
    assert knowledge.settings() == {"status": "blocked"}
    assert Persona(home / "ordinary-checkout-path", "local").view() == {"status": "blocked"}

    indexed_root = local / "indexed-before-first-open"
    indexed = indexed_root / "local" / "persona"
    indexed.mkdir(parents=True)
    placeholder = indexed / "indexed-fixture"
    placeholder.touch()
    git("add", "--", placeholder.relative_to(home).as_posix())
    placeholder.unlink()
    indexed.rmdir()
    assert Persona(indexed_root, "local").view() == {"status": "blocked"}
    assert not indexed.exists()

    linked_source = tmp_path / "separate source"
    linked_source.mkdir()
    git("init", "--quiet", "--template=", repo=linked_source)
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "Fixture", repo=linked_source)
    linked_checkout = local / "linked checkout"
    git("worktree", "add", "--detach", "--quiet", str(linked_checkout), repo=linked_source)
    nested = linked_checkout / "state"
    assert Persona(nested, "local").view() == {"status": "blocked"}
    assert KnowledgeProxy(nested, "local").settings() == {"status": "blocked"}
    assert not nested.exists()
    assert Persona(local / "independent-install", "local").view()["status"] == "ok"
    assert git("status", "--porcelain", repo=linked_checkout) == b""


def test_junction_or_symlink_parent_is_blocked(tmp_path):
    source = tmp_path / "outside"
    source.mkdir()
    link = tmp_path / "profile"
    if os.name == "nt":
        from _winapi import CreateJunction
        CreateJunction(str(source), str(link))
    else:
        link.symlink_to(source, target_is_directory=True)
    p = Persona(link, "local")
    assert p.view(PROJECT) == {"status": "blocked"}
    assert p.configure(enabled=True, route_fingerprint=ROUTE) == {"status": "blocked"}
    assert list(source.iterdir()) == []


def test_interrupted_markdown_publication_recovers_after_restart(tmp_path, monkeypatch):
    p = Persona(tmp_path, "local")
    base = p.view(PROJECT)["documents"]["SOUL"]["revision"]
    args = dict(expected_revision=base, reason="Recovery", text="# Durable", request_id="once")
    path = tmp_path / "local" / "persona" / "SOUL.md"
    original = path.read_bytes()
    from emrg.fork import persona_files
    real_replace = persona_files._replace
    with monkeypatch.context() as patch:
        def interrupt(source, target):
            if target == path:
                raise OSError("injected crash")
            return real_replace(source, target)
        patch.setattr(persona_files, "_replace", interrupt)
        assert p.edit(PROJECT, "SOUL", **args) == {"status": "blocked"}
    assert path.read_bytes() == original
    p = Persona(tmp_path, "local")
    recovered = p.view(PROJECT)["documents"]["SOUL"]
    assert recovered["text"] == "# Durable" and path.read_bytes() == b"# Durable"
    assert p.edit(PROJECT, "SOUL", **args) == {"status": "ok", "revision": recovered["revision"]}


def test_same_revision_journal_tamper_fails_closed(tmp_path):
    p = Persona(tmp_path, "local")
    _active(p)
    assert _edit(p, "SOUL", "original-body")["status"] == "ok"
    journal = tmp_path / "local" / "persona" / "journal.json"
    data = journal.read_bytes()
    assert b"original-body" in data
    journal.write_bytes(data.replace(b"original-body", b"modified-body"))
    assert p.view(PROJECT) == {"status": "blocked"}
    assert p.view(PROJECT, route_fingerprint=ROUTE) == {"status": "blocked"}
    assert p.authorize(ROUTE) is False


def test_erasure_revokes_snapshot_and_purges_derived_editions(tmp_path):
    p = Persona(tmp_path, "local")
    _active(p)
    sentinel = "ERASE_SOURCE_AND_COPIES"
    user = _edit(p, "USER", sentinel)
    keep = _edit(p, "PROJECT", "# Independent project goal", "other")["revision"]
    first = p.view(PROJECT, route_fingerprint=ROUTE)
    memory = _edit(p, "MEMORY", sentinel, **_agent(first), request_id="derived-memory")
    second = p.view(PROJECT, route_fingerprint=ROUTE)
    _edit(p, "PROJECT", sentinel, **_agent(second), request_id="derived-project")
    last = p.view(PROJECT, route_fingerprint=ROUTE)
    base = dict(expected_revision=user["revision"], expected_snapshot=last["snapshot"])
    preview = p.erase_preview(PROJECT, "USER", **base)
    assert preview["status"] == "ok"
    assert {row["document"] for row in preview["affected"] if row["removes_current"]} == {
        "USER", "MEMORY", "PROJECT"}
    assert p.erase(PROJECT, "USER", reason="Synthetic", **base) == {"status": "confirmation_required"}
    erased = p.erase(PROJECT, "USER", reason=f"Удалить {sentinel}", expected_erasure=preview["erasure"], **base)
    assert erased["status"] == "ok"
    assert p.view(PROJECT, route_fingerprint=ROUTE, expected_snapshot=last["snapshot"]) == {"status": "stale"}
    assert _edit(p, "SOUL", "dependent late edit", **_agent(last)) == {"status": "stale"}
    next_turn = p.view(PROJECT, route_fingerprint=ROUTE)
    for key in ("USER", "MEMORY", "PROJECT"):
        assert next_turn["documents"][key]["text"] is None
    assert p.history(PROJECT, "MEMORY", memory["revision"]) == {"status": "missing"}
    assert p.history("other", "PROJECT", keep)["entry"]["text"] == "# Independent project goal"
    assert all(sentinel.encode() not in item.read_bytes() for item in tmp_path.rglob("*") if item.is_file())


def test_erasure_preview_is_stale_after_dependencies_change_and_preserves_independent_editions(tmp_path):
    p = Persona(tmp_path, "local")
    _active(p)
    source = _edit(p, "SOUL", "Synthetic source")
    independent = _edit(p, "MEMORY", "Independent synthetic memory")
    viewed = p.view(PROJECT, route_fingerprint=ROUTE)
    base = dict(expected_revision=source["revision"], expected_snapshot=viewed["snapshot"])
    preview = p.erase_preview(PROJECT, "SOUL", **base)
    assert preview["status"] == "ok" and len(preview["affected"]) == 1
    dependent = _edit(p, "MEMORY", "Synthetic source", **_agent(viewed))
    assert p.erase(PROJECT, "SOUL", reason="Synthetic", expected_erasure=preview["erasure"], **base) == {
        "status": "stale"}
    tools_view = p.view(PROJECT, route_fingerprint=ROUTE)
    tools_derived = _edit(p, "TOOLS", "Synthetic source", **_agent(tools_view))
    tools_independent = _edit(p, "TOOLS", "Independent synthetic notes")
    base["expected_snapshot"] = p.view(PROJECT)["snapshot"]
    current = p.erase_preview(PROJECT, "SOUL", **base)
    affected = {row["document"]: (row["revisions"], row["removes_current"]) for row in current["affected"]}
    assert affected["MEMORY"] == ([dependent["revision"]], True)
    assert affected["TOOLS"] == ([tools_derived["revision"]], False)
    assert p.erase(PROJECT, "SOUL", reason="Synthetic", expected_erasure=current["erasure"], **base)["status"] == "ok"
    assert p.history(PROJECT, "MEMORY", independent["revision"])["entry"]["text"] == "Independent synthetic memory"
    tools = p.view(PROJECT)["documents"]["TOOLS"]
    assert (tools["revision"], tools["text"]) == (tools_independent["revision"], "Independent synthetic notes")


def test_erasure_cascade_cannot_cross_the_selected_project(tmp_path):
    p = Persona(tmp_path, "local")
    _active(p)
    source = _edit(p, "SOUL", "Synthetic source")
    other = p.view("another-project", route_fingerprint=ROUTE)
    dependent = _edit(p, "PROJECT", "Synthetic source", "another-project", **_agent(other))
    current = p.view(PROJECT)
    base = dict(expected_revision=source["revision"], expected_snapshot=current["snapshot"])
    assert p.erase_preview(PROJECT, "SOUL", **base) == {"status": "blocked"}
    assert p.erase(PROJECT, "SOUL", reason="Synthetic", **base) == {"status": "blocked"}
    assert p.view("another-project")["documents"]["PROJECT"]["revision"] == dependent["revision"]


def test_crash_before_commit_drops_uncommitted_scratch(tmp_path, monkeypatch):
    from emrg.fork import persona_files

    p = Persona(tmp_path, "local")
    base = p.view(PROJECT)["documents"]["SOUL"]["revision"]
    with monkeypatch.context() as patch:
        real_replace = persona_files._replace

        def interrupt(source, target):
            if target.name == "journal.json":
                raise OSError("injected crash before replacement")
            return real_replace(source, target)
        patch.setattr(persona_files, "_replace", interrupt)
        assert _edit(p, "SOUL", "UNCOMMITTED_WRITE", expected_revision=base) == {"status": "blocked"}
    p = Persona(tmp_path, "local")
    assert p.view(PROJECT)["documents"]["SOUL"]["revision"] == base
    assert all(b"UNCOMMITTED_WRITE" not in item.read_bytes() for item in tmp_path.rglob("*") if item.is_file())


def test_late_manual_save_is_not_overwritten_during_publication(tmp_path, monkeypatch):
    from emrg.fork import persona_files

    p = Persona(tmp_path, "local")
    turn = _active(p)
    path = tmp_path / "local" / "persona" / "SOUL.md"
    real_write = persona_files.write
    with monkeypatch.context() as patch:
        def editor_save(scratch, target, payload, **options):
            if target == path:
                path.write_bytes(b"manual-save")
            return real_write(scratch, target, payload, **options)
        patch.setattr(persona_files, "write", editor_save)
        result = _edit(p, "SOUL", "journal-save", expected_revision=turn["documents"]["SOUL"]["revision"])
    assert result["status"] == "ok"  # the journal was already committed
    assert path.read_bytes() == b"manual-save"
    assert p.view(PROJECT, route_fingerprint=ROUTE) == {"status": "conflict"}
    local = p.view(PROJECT)["documents"]["SOUL"]
    assert (local["text"], local["external_text"]) == ("journal-save", "manual-save")


def test_erasure_recovers_after_interrupted_unlink(tmp_path, monkeypatch):
    from emrg.fork import persona_files

    p = Persona(tmp_path, "local")
    base = _edit(p, "USER", "SYNTHETIC_TOMBSTONE_TEST")["revision"]
    args = dict(reason="Стереть", expected_revision=base, request_id="erase-once")
    path = tmp_path / "local" / "persona" / "USER.md"
    real_remove = persona_files.remove
    with monkeypatch.context() as patch:
        def interrupt(target, **options):
            if target == path:
                raise OSError("injected crash before unlink")
            return real_remove(target, **options)
        patch.setattr(persona_files, "remove", interrupt)
        assert p.erase(PROJECT, "USER", **args) == {"status": "blocked"}
    assert path.is_file()
    p = Persona(tmp_path, "local")
    current = p.view(PROJECT)["documents"]["USER"]
    assert current["text"] is None and not path.exists()
    assert p.erase(PROJECT, "USER", **args) == {"status": "ok", "revision": current["revision"]}
    assert all(b"SYNTHETIC_TOMBSTONE_TEST" not in file.read_bytes()
               for file in path.parent.rglob("*") if file.is_file())


def test_copied_journal_and_scope_pins_cannot_authorize_other_scopes(tmp_path):
    p = Persona(tmp_path, "local")
    turn = _active(p)
    another = "another-project"
    other = p.view(another, route_fingerprint=ROUTE)
    assert p.view(another, route_fingerprint=ROUTE, expected_snapshot=turn["snapshot"]) == {"status": "stale"}
    assert p.edit(another, "PROJECT", text="Wrong project", reason="Scope",
                  expected_revision=other["documents"]["PROJECT"]["revision"],
                  **_agent(turn)) == {"status": "stale"}
    shutil.copytree(tmp_path / "local" / "persona", tmp_path / "copied" / "persona")
    copy = Persona(tmp_path, "copied")
    assert copy.view(PROJECT) == {"status": "blocked"}
    assert copy.authorize(ROUTE) is False


def test_replaying_old_journal_cannot_restore_revoked_route(tmp_path):
    p = Persona(tmp_path, "local")
    _active(p)
    journal = tmp_path / "local" / "persona" / "journal.json"
    old = journal.read_bytes()
    assert p.configure(enabled=False)["status"] == "ok"
    current = journal.read_bytes()
    journal.write_bytes(old)
    assert Persona(tmp_path, "local").authorize(ROUTE) is False
    assert p.view(PROJECT) == {"status": "blocked"}
    journal.write_bytes(current)
    assert p.view(PROJECT)["settings"]["enabled"] is False


def test_process_death_after_journal_before_commit_ack(tmp_path):
    p = Persona(tmp_path, "local")
    base = p.view(PROJECT)["documents"]["SOUL"]["revision"]
    code = """
import os
import sys

sys.path.insert(0, sys.argv[1])
from emrg.fork import persona_files
from emrg.fork.persona import Persona

replace = persona_files._replace

def power_loss(source, target):
    replace(source, target)
    if target.name == "journal.json":
        os._exit(47)

persona_files._replace = power_loss
p = Persona(sys.argv[2], "local")
p.edit(sys.argv[3], "SOUL", expected_revision=sys.argv[4], reason="Process crash",
       text="Process survived as a receipt", request_id="process-crash")
"""
    checkout = Path(__file__).absolute().parents[1]
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, str(checkout), str(tmp_path), PROJECT, base],
        cwd=tmp_path, check=False, timeout=15,
    )
    assert child.returncode == 47
    p = Persona(tmp_path, "local")
    current = p.view(PROJECT)["documents"]["SOUL"]
    assert current["text"] == "Process survived as a receipt" and current["revision"] != base
    retry = p.edit(PROJECT, "SOUL", expected_revision=base, reason="Process crash",
                   text=current["text"], request_id="process-crash")
    assert retry == {"status": "ok", "revision": current["revision"]}


def test_missing_markdown_can_be_restored_or_explicitly_erased(tmp_path):
    p = Persona(tmp_path, "local")
    turn = _active(p)
    path = tmp_path / "local" / "persona" / "TOOLS.md"
    original = path.read_bytes()
    path.unlink()
    row = p.view(PROJECT)["documents"]["TOOLS"]
    assert row["status"] == "external" and row["external_revision"] == "missing"
    assert p.view(PROJECT, route_fingerprint=ROUTE) == {"status": "conflict"}
    args = dict(expected_revision=row["revision"], expected_external="missing", reason="Удалён файл")
    assert p.reconcile(PROJECT, "TOOLS", **args) == {"status": "invalid"}
    restored = p.reconcile(PROJECT, "TOOLS", **args, accept=False)
    assert restored["status"] == "ok" and path.read_bytes() == original
    assert p.view(PROJECT, route_fingerprint=ROUTE, expected_snapshot=turn["snapshot"]) == {"status": "stale"}
    path.unlink()
    assert p.erase(PROJECT, "TOOLS", expected_revision=restored["revision"],
                   expected_external="missing", reason="Стереть файл")["status"] == "ok"
