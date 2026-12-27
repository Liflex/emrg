import json
import pytest
from bootstrap.launch import settings, exclusive, address, protection_paths, selected


def test_unknown_format(tmp_path):
    record = tmp_path / "install.json"
    before = json.dumps(dict(format=99))
    record.write_text(before)
    with pytest.raises(ValueError):
        settings(tmp_path)
    assert record.read_text()==before


def test_recover_one_controller(tmp_path):
    assert address(tmp_path) != address(tmp_path/"second")
    with exclusive(tmp_path):
        with pytest.raises(OSError):
            with exclusive(tmp_path):
                pass
    with exclusive(tmp_path):
        pass
    assert selected(tmp_path,{"repo":"fake","initial":"1"*40}) == ("fake",1)

def test_seal_detects_early_changes(tmp_path):
    from bootstrap.launch import seal, verify_installation
    cfg=dict(repo=str(tmp_path/"repo"),gui=str(tmp_path/"repo/emrg/gui"))
    for rel in ("repo/emrg/gui/renderer/dist/fork.html","repo/emrg/fork/instance.py",
                "repo/emrg/gui/node_modules/electron/dist/electron.exe","venv/Lib/version.py"):
        f=tmp_path/rel
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text("before")
    cfg["seal"]=seal(tmp_path,cfg)
    verify_installation(tmp_path,cfg)
    for rel in ("repo/emrg/gui/renderer/dist/fork.html","repo/emrg/fork/instance.py",
                "repo/emrg/gui/node_modules/electron/dist/electron.exe","venv/Lib/version.py"):
        f=tmp_path/rel
        f.write_text("after")
        with pytest.raises(ValueError):
            verify_installation(tmp_path,cfg)
        f.write_text("before")


def test_investigator_and_local_data_policy_are_protected():
    paths = ("investigate", "initiative_cases", "initiative_models", "initiative_research",
             "initiative_archive", "persona", "persona_files", "knowledge", "knowledge_adapters")
    assert all(protection_paths([f"emrg/fork/{name}.py"]) for name in paths)
    assert protection_paths(["emrg/fork/notes.py"])  # No path-only exception.


def test_decision_paths_and_new_runtime_paths_are_protected():
    for path in (
        "emrg/config.py", "EMRG/SERVER/inbox.py", "emrg/gui/nav-policy.js",
        "emrg/gui/renderer/src/components/ApprovalDialog.tsx", "emrg/fork/new_service.py",
        "bootstrap./owner_client.py", "EMRG\\gui\\main.js", "script.ps1:payload",
        "EMRG~1/launcher.py", "docs/new-config.toml", "requirements-dev.txt", "docs/aux.md",
    ):
        assert protection_paths([path]), path
    assert not protection_paths(["docs/example.md"])
