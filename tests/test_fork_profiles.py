import os
import pytest
from emrg.fork.state import open_state
from emrg.server import remote_config


def test_offline_first_start(tmp_path, monkeypatch, caplog):
    from emrg.fork.profiles import Profiles
    from emrg.fork.secrets import Vault
    import httpx
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r)))
    path = tmp_path / "test.toml"
    path.write_text('model="TEST_ONLY"')
    monkeypatch.setenv("EMRG_FORK_HOME", str(tmp_path / "one"))
    profiles = Profiles(open_state(tmp_path, "one"), Vault(tmp_path / "one" / "vault"))
    assert not profiles.list_public()
    assert remote_config.command_login_start(client=client)["error"] == "local_only"
    assert remote_config.migrate_local_config(client=client, path=path) is None
    assert path.read_text() == 'model="TEST_ONLY"'
    assert not calls
    assert profiles.save(dict(id="A",url="http://127.0.0.1:8000/v1",models=["a"]), None) == "A"
    assert "key_ref" not in repr(profiles.list_public())
    with pytest.raises(ValueError):
        profiles.save(dict(id="X",url="https://user:pw@example.org",models=["f"]), None)


@pytest.mark.skipif(os.name != "nt", reason="DPAPI")
def test_secret_binding(tmp_path, caplog):
    from emrg.fork.profiles import Profiles
    from emrg.fork.secrets import Vault
    vault = Vault(tmp_path / "vault")
    profiles = Profiles(open_state(tmp_path, "one"), vault)
    provider = dict(id="P", url="https://a.example/v1",models=["model"])
    profiles.save(provider, "TEST_ONLY")
    profiles.select("default", "P", "model")
    ref = profiles.choice("default")["key_ref"]
    assert Vault(tmp_path / "vault").get(ref) == "TEST_ONLY"
    assert b"TEST_ONLY" not in (tmp_path / "vault" / ref).read_bytes()
    assert "TEST_ONLY" not in repr(profiles.list_public()) + caplog.text
    with pytest.raises(ValueError):
        profiles.save(dict(provider, url="https://b.example/v1"), None)
