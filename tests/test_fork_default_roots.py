from types import SimpleNamespace

import pytest

from emrg.sandbox import grants, roots
from emrg.sandbox.fence import file_refusal
from emrg.sandbox.policy import resolve_policy
from emrg.sandbox.win32 import registry
from emrg.server.daemon import EmrgServer
from emrg.tools import file_policy


@pytest.fixture
def synthetic_windows(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    temp = tmp_path / "temp"
    protect = tmp_path / "roaming" / "Microsoft" / "Protect"
    lark = tmp_path / "home" / ".lark-cli"
    for path in (workspace, temp, protect, lark):
        path.mkdir(parents=True)
    keys = (r"HKCU\Software\SyntheticLark", r"HKCU\Software\SyntheticLark\keychain")
    rows = (
        (grants.GRANT_DIRECTORY, str(lark)),
        (grants.GRANT_DIRECTORY, str(protect)),
        (grants.GRANT_REGISTRY, keys[0]),
        (grants.GRANT_REGISTRY, keys[1]),
    )
    monkeypatch.delenv("EMRG_FORK_HOME", raising=False)
    monkeypatch.setattr(grants, "platform_family", lambda platform=None: "win32")
    monkeypatch.setattr(grants, "DEFAULT_MANIFEST", {"win32": rows})
    monkeypatch.setattr(registry, "key_exists", keys.__contains__)
    monkeypatch.setattr(file_policy, "protected_paths", lambda: [])
    monkeypatch.setattr(roots, "_host_temp_spellings", lambda: [str(temp)])
    monkeypatch.setattr(roots, "_platform_temp_sources", lambda: [])
    return workspace, temp, protect, lark, rows


def test_fork_skips_manifest_before_expanding_targets(monkeypatch, tmp_path, synthetic_windows):
    monkeypatch.setenv("EMRG_FORK_HOME", str(tmp_path / "fork"))

    def unexpected_probe(_target):
        pytest.fail("fork inspected a compatibility target")

    with monkeypatch.context() as patch:
        patch.setattr(grants.os.path, "expanduser", unexpected_probe)
        patch.setattr(registry, "key_exists", unexpected_probe)
        assert grants.default_grants() == []
        assert grants.manifest_targets() == []


@pytest.mark.parametrize("fork", [False, True], ids=["original-cli", "liflex"])
def test_windows_defaults_reach_policy_and_context_only_in_original_cli(
    monkeypatch, tmp_path, synthetic_windows, fork,
):
    workspace, temp, protect, lark, rows = synthetic_windows
    if fork:
        monkeypatch.setenv("EMRG_FORK_HOME", str(tmp_path / "fork"))
    session = SimpleNamespace(
        cwd=workspace, session_id="synthetic", sandbox_grants=[], sandbox_withheld=[],
    )

    def policy(mode):
        return resolve_policy(
            mode=mode, workspace_root=str(workspace),
            extra_grants=session.sandbox_grants, withheld_roots=session.sandbox_withheld,
        )

    write_policy = policy("workspace-write")
    context = EmrgServer._writable_boundary_line(session)
    for kind, target in rows:
        canonical = roots.canonical_target(grants.RootGrant(kind, target))
        assert (repr(canonical) in context) is (not fork)
    for path in (workspace, temp):
        assert file_refusal(str(path / "synthetic.txt"), write_policy) is None
    for path in (protect, lark):
        assert (file_refusal(str(path / "synthetic.txt"), write_policy) is not None) is fork

    expected = [] if fork else [grants.RootGrant(kind, target, "default") for kind, target in rows]
    assert grants.default_grants() == expected
    assert grants.manifest_targets() == [grant.target for grant in expected]
    assert len(roots.granted_grants(write_policy)) == 2 + len(expected)

    session.sandbox_grants = [grants.RootGrant.from_path(str(protect))]
    assert file_refusal(str(protect / "synthetic.txt"), policy("workspace-write")) is None
    assert "(directory, session)" in EmrgServer._writable_boundary_line(session)

    session.sandbox = "read-only"
    assert roots.granted_grants(policy("read-only")) == []
    assert file_refusal(str(workspace / "synthetic.txt"), policy("read-only")) is not None
    assert EmrgServer._writable_boundary_line(session) == ""

    session.sandbox = "workspace-write"
    session.sandbox_grants = []
    session.sandbox_withheld = grants.manifest_targets() if not fork else []
    assert file_refusal(str(protect / "synthetic.txt"), policy("workspace-write")) is not None
    assert EmrgServer._writable_boundary_line(session) == ""
