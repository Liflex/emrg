import json
import os
import tempfile
from pathlib import Path

import pytest

from emrg.session import Session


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
