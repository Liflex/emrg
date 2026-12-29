import json
import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from emrg.session import Session


@pytest.mark.parametrize("operation", ["tier", "append"])
def test_load_does_not_hold_meta_open_while_parsing(tmp_path, monkeypatch, operation):
    session = Session.create(tmp_path)
    session.set_sandbox("workspace-write")
    parsing = threading.Event()
    release = threading.Event()
    main = threading.current_thread()
    loads = json.loads

    def pause_parse(data, *args, **kwargs):
        if threading.current_thread() is not main:
            parsing.set()
            assert release.wait(5)
        return loads(data, *args, **kwargs)

    monkeypatch.setattr(json, "loads", pause_parse)
    with ThreadPoolExecutor(1) as pool:
        reader = pool.submit(Session.load, session.session_id, tmp_path)
        try:
            assert parsing.wait(5)
            if operation == "tier":
                session.set_sandbox("read-only")
            else:
                session.append_message({"role": "user", "content": "fixture"})
        finally:
            release.set()
        reader.result(timeout=5)

    reopened = Session.load(session.session_id, tmp_path)
    if operation == "tier":
        assert reopened.sandbox == "read-only"
    else:
        assert reopened.message_count == 1
        assert len(session._history_path.read_bytes().splitlines()) == 1
    assert not list(session.dir_path.glob(".meta-*"))


@pytest.mark.parametrize("bare", [False, True])
def test_setting_from_stale_instance_preserves_history_metadata(tmp_path, bare):
    owner = Session.create(tmp_path)
    stale = (Session if bare else Session.load)(owner.session_id, tmp_path)
    owner.append_message({"role": "user", "content": "fixture"})
    before = json.loads(owner._meta_path.read_bytes())
    stale.set_model("fixture-model")
    assert json.loads(owner._meta_path.read_bytes()) == {**before, "model": "fixture-model"}


@pytest.mark.parametrize("archive_only", [False, True])
def test_reopen_and_create_with_id_refuse_missing_meta_with_history(tmp_path, archive_only):
    owner = Session.create(tmp_path)
    owner.set_sandbox("read-only")
    owner.append_message({"role": "user", "content": "fixture"})
    owner._meta_path.unlink()
    if archive_only:
        owner._history_path.unlink()
    for reopen in (Session.load, Session.create_with_id):
        with pytest.raises(OSError, match="session metadata is missing"):
            reopen(owner.session_id, tmp_path)
    with pytest.raises(OSError, match="session metadata is missing"):
        Session(owner.session_id, tmp_path).set_model("fixture-model")
    assert not owner._meta_path.exists()


def test_create_with_existing_id_loads_persisted_state(tmp_path):
    owner = Session.create(tmp_path)
    owner.set_sandbox("read-only")
    owner.set_sandbox_roots([str(tmp_path)])
    owner.set_model("fixture-model")
    owner.append_message({"role": "user", "content": "fixture"})
    original = owner._meta_path.read_bytes()
    reopened = Session.create_with_id(owner.session_id, tmp_path)
    assert reopened.sandbox == "read-only"
    assert reopened.sandbox_grants == owner.sandbox_grants
    assert reopened.model == "fixture-model"
    assert reopened.message_count == 1
    assert reopened._meta_path.read_bytes() == original


def test_direct_session_can_append_and_stale_append_increments_disk_count(tmp_path):
    session = Session("synthetic", tmp_path)
    session.append_message({"role": "user", "content": "fixture"})
    stale = Session.load(session.session_id, tmp_path)
    session.append_message({"role": "assistant", "content": "fixture"})
    stale.append_message({"role": "user", "content": "fixture"})
    assert stale.message_count == Session.load(session.session_id, tmp_path).message_count == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement sharing")
@pytest.mark.parametrize("release_on_retry", [False, True])
def test_meta_replace_bounds_retries_for_a_windows_reader(tmp_path, monkeypatch, release_on_retry):
    session = Session.create(tmp_path)
    session.set_sandbox("read-only")
    meta = session._meta_path
    original = meta.read_bytes()
    replace = os.replace
    attempts = 0

    with meta.open("rb") as reader:
        def watch_replace(source, destination):
            nonlocal attempts
            attempts += 1
            try:
                replace(source, destination)
            except PermissionError:
                if release_on_retry:
                    reader.close()
                raise

        monkeypatch.setattr(os, "replace", watch_replace)
        if release_on_retry:
            session.set_sandbox("workspace-write")
            assert attempts == 2
            assert Session.load(session.session_id, tmp_path).sandbox == "workspace-write"
        else:
            with pytest.raises(OSError, match="cannot save session metadata"):
                session.set_sandbox("workspace-write")
            assert attempts > 1
            assert session.sandbox == "read-only"
            assert meta.read_bytes() == original
    assert not list(session.dir_path.glob(".meta-*"))


def test_meta_retry_revalidates_original_revision(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    newer = {**json.loads(session._meta_path.read_bytes()), "sandbox": "read-only"}
    attempts = 0

    def replace_conflict(source, destination):
        nonlocal attempts
        attempts += 1
        Path(destination).write_text(json.dumps(newer), encoding="utf-8")
        blocked = PermissionError("fixture sharing violation")
        blocked.winerror = 32
        raise blocked

    monkeypatch.setattr(os, "replace", replace_conflict)
    with pytest.raises(OSError, match="session metadata changed before save"):
        session.set_sandbox("workspace-write")
    assert attempts == 1
    assert session.sandbox is None
    assert json.loads(session._meta_path.read_bytes()) == newer
    assert not list(session.dir_path.glob(".meta-*"))


@pytest.mark.parametrize("corrupt", [b'{"sandbox":', b'[]', b'{}', b'\xff'])
def test_corrupt_meta_keeps_live_history_but_refuses_setting_and_reload(tmp_path, corrupt):
    session = Session.create(tmp_path)
    session.set_sandbox("read-only")
    meta = session.dir_path / "meta.json"
    meta.write_bytes(corrupt)

    session.append_message({"role": "user", "content": "fixture"})
    history = session.dir_path / "history.jsonl"
    assert json.loads(history.read_text(encoding="utf-8"))["content"] == "fixture"
    assert session.title == session.session_id
    with pytest.raises(OSError, match="session metadata"):
        session.set_sandbox("workspace-write")
    assert session.sandbox == "read-only"
    assert meta.read_bytes() == corrupt
    with pytest.raises(OSError, match="session metadata"):
        Session.load(session.session_id, tmp_path)


def test_stale_session_append_preserves_persisted_downgrade(tmp_path):
    owner = Session.create(tmp_path)
    owner.set_sandbox("workspace-write")
    stale = Session.load(owner.session_id, tmp_path)
    owner.set_sandbox("read-only")

    stale.append_message({"role": "assistant", "content": "fixture"})

    assert Session.load(owner.session_id, tmp_path).sandbox == "read-only"


def test_failed_replace_leaves_previous_settings_and_can_retry(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    session.set_sandbox("read-only")
    meta = session.dir_path / "meta.json"
    original = meta.read_bytes()

    def reject_replace(source, destination):
        assert Path(source).parent == meta.parent
        assert Path(destination) == meta
        assert meta.read_bytes() == original
        assert json.loads(Path(source).read_bytes())["sandbox"] == "workspace-write"
        raise PermissionError("fixture access denied")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", reject_replace)
        with pytest.raises(OSError, match="^cannot save session metadata$"):
            session.set_sandbox("workspace-write")

    assert not list(meta.parent.glob(".meta-*"))
    assert meta.read_bytes() == original
    assert session.sandbox == "read-only"
    assert Session.load(session.session_id, tmp_path).sandbox == "read-only"
    session.set_sandbox("workspace-write")
    assert Session.load(session.session_id, tmp_path).sandbox == "workspace-write"


def test_denied_metadata_read_keeps_history_and_rejects_settings(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    meta = session.dir_path / "meta.json"
    original = meta.read_bytes()
    actual_open = os.open

    def deny_meta(path, *args, **kwargs):
        if Path(path) == meta:
            raise PermissionError("fixture access denied")
        return actual_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", deny_meta)
    session.append_message({"role": "user", "content": "fixture"})
    assert session.message_count == 1
    with pytest.raises(OSError, match="^cannot read session metadata$"):
        session.set_model("fixture-model")
    assert session.model is None
    assert meta.read_bytes() == original


def test_change_during_save_preserves_the_new_on_disk_bytes(tmp_path, monkeypatch):
    session = Session.create(tmp_path)
    session.set_sandbox("read-only")
    meta = session.dir_path / "meta.json"
    damaged = b'{"sandbox":'
    actual_tempfile = tempfile.NamedTemporaryFile

    def damage_before_staging(*args, **kwargs):
        meta.write_bytes(damaged)
        return actual_tempfile(*args, **kwargs)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", damage_before_staging)
    with pytest.raises(OSError, match="session metadata changed before save"):
        session.set_sandbox("workspace-write")
    assert meta.read_bytes() == damaged
    assert session.sandbox == "read-only"


@pytest.mark.parametrize("kind", ["directory", "hardlink", "symlink"])
def test_metadata_refuses_non_regular_or_linked_targets(tmp_path, kind):
    session = Session.create(tmp_path)
    meta = session.dir_path / "meta.json"
    target = tmp_path / "fixture.json"
    meta.replace(target)
    original = target.read_bytes()
    if kind == "directory":
        meta.mkdir()
    elif kind == "hardlink":
        os.link(target, meta)
    else:
        try:
            meta.symlink_to(target)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            pytest.skip("Windows does not grant symlink creation")

    with pytest.raises(OSError, match="session metadata"):
        session.rename("fixture")
    with pytest.raises(OSError, match="session metadata"):
        Session.load(session.session_id, tmp_path)
    assert target.read_bytes() == original
