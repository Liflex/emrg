from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
from zipfile import ZipFile
import zlib

import pytest

from bootstrap import authority, owner_client
from emrg.fork.trees import git
from tests.test_fork_trees import repository


A, B, C = (digit * 40 for digit in "abc")


def test_rename_checks_both_ends_of_protected_paths(tmp_path):
    repo, _ = repository(tmp_path)
    path = repo / "emrg/gui/approval.js"
    path.parent.mkdir(parents=True)
    path.write_text("const label = 'Review'\n", encoding="utf-8")
    git(repo, "add", "--", "emrg/gui/approval.js")
    git(repo, "commit", "-m", "Synthetic protected decision code")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "emrg/gui/approval.js", "approval.md")
    git(repo, "commit", "-m", "Move into an ordinary document path")
    moved = git(repo, "rev-parse", "HEAD")
    for previous, target in ((base, moved), (moved, base)):
        assert authority.protected_transition(repo, previous, target)
        assert authority.protected_transition(repo, previous, target, initiative=True)


def test_existing_owner_source_outside_runtime_stays_available(tmp_path):
    repo, base = repository(tmp_path)
    (repo / "owned.py").write_text("value = 2\n", encoding="utf-8")
    git(repo, "commit", "-am", "Synthetic direct owner change")
    target = git(repo, "rev-parse", "HEAD")
    assert not authority.protected_transition(repo, base, target)
    assert authority.protected_transition(repo, base, target, initiative=True)


@pytest.fixture
def installation(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    (root / "install.json").write_text('{"format":1}', encoding="utf8")
    repo = tmp_path / "repo"
    repo.mkdir()
    seal = dict(kind="candidate", repo=str(repo), base=A, target=B, review={"rev": 2})
    now = [1000]
    monkeypatch.setattr(authority, "_require_owner", lambda root: None)
    monkeypatch.setattr(authority, "_changed_paths", lambda repo, base, target: ["emrg/ordinary.py"])
    monkeypatch.setattr(owner_client, "_native_confirm", lambda proposal: True)
    return root, repo, seal, now


def configured(installation, monkeypatch):
    root, _, _, now = installation
    monkeypatch.setattr(authority.Authority, "_qualified", lambda self, **_: True)
    return authority.Authority(root, clock=lambda: now[0])


def test_migrate_legacy_pause_and_retain_revision_for_old_owner_client(installation):
    root, _, _, _ = installation
    auth = authority.Authority(root)
    auth.directory.mkdir()
    with sqlite3.connect(auth.database) as db:
        db.execute("CREATE TABLE stopped (id INTEGER PRIMARY KEY CHECK(id=1))")
        db.execute("INSERT INTO stopped VALUES (1)")
    assert auth.status() == (1, True)
    auth.resume()
    assert authority.Authority(root).status() == (1, False)
    # Older independent clients still insert/delete the original pause row.
    with sqlite3.connect(auth.database) as db:
        db.execute("INSERT OR IGNORE INTO stopped VALUES (1)")
        db.execute("DELETE FROM stopped WHERE id=1")
    assert authority.Authority(root).status() == (2, False)


def test_owner_confirmation_is_bound_and_ticket_is_one_use(installation, monkeypatch):
    _, _, seal, _ = installation
    auth = configured(installation, monkeypatch)
    auth.stage(seal, 4, "r1")
    with pytest.raises(PermissionError):
        auth.authorize(seal, 4, "r1")
    assert owner_client.confirm(auth, "r1")
    with pytest.raises(PermissionError):
        auth.authorize(dict(seal, review={"rev": 3}), 4, "r1")
    ticket = auth.authorize(seal, 4, "r1")
    assert not auth.consume(ticket, seal, 5)
    assert not auth.consume(ticket, dict(seal, target=C), 4)
    with ThreadPoolExecutor(2) as pool:
        uses = list(pool.map(lambda _: auth.consume(ticket, seal, 4), range(2)))
    assert sorted(uses) == [False, True]
    with pytest.raises(PermissionError):
        auth.authorize(seal, 4, "r1")
    auth.stage(seal, 4, "r1")  # an identical retry cannot reset the decision
    assert not owner_client.confirm(auth, "r1")


def test_unqualified_bootstrap_and_absent_confirmation_are_blocked(installation, monkeypatch):
    root, _, seal, _ = installation
    auth = authority.Authority(root)
    auth.stage(seal, 4, "r1")
    monkeypatch.setattr(owner_client, "_native_confirm", lambda proposal: False)
    assert not owner_client.confirm(auth, "r1")
    with pytest.raises(PermissionError):
        auth.authorize(seal, 4, "r1")
    monkeypatch.setattr(owner_client, "_native_confirm", lambda proposal: True)
    assert owner_client.confirm(auth, "r1")
    with pytest.raises(PermissionError, match="boundary"):
        auth.authorize(seal, 4, "r1")
    monkeypatch.setattr(authority.Authority, "_qualified", lambda self, **_: True)
    for kind in ("protection", "bootstrap"):
        item = dict(seal, kind=kind)
        auth.stage(item, 4, kind)
        assert owner_client.confirm(auth, kind)
        with pytest.raises(PermissionError):
            auth.authorize(item, 4, kind)
    monkeypatch.setattr(authority, "_changed_paths", lambda repo, base, target: ["bootstrap/launch.py"])
    with pytest.raises(PermissionError):
        auth.authorize(seal, 4, "r1")


def test_expiration_clock_reversal_and_durable_independent_stop(installation, monkeypatch):
    root, _, seal, now = installation
    auth = configured(installation, monkeypatch)
    auth.stage(seal, 4, "first")
    assert owner_client.confirm(auth, "first")
    expired = auth.authorize(seal, 4, "first")
    now[0] += 601
    assert not auth.consume(expired, seal, 4)
    auth.stage(seal, 4, "second")
    assert owner_client.confirm(auth, "second")
    pending = auth.authorize(seal, 4, "second")
    now[0] -= 1
    assert not auth.consume(pending, seal, 4)
    now[0] += 1
    assert not auth.consume(pending, seal, 4)
    auth.stage(seal, 4, "third")
    assert owner_client.confirm(auth, "third")
    pending = auth.authorize(seal, 4, "third")
    assert owner_client.main(["stop"], root=root) == 0
    reopened = authority.Authority(root, clock=lambda: now[0])
    assert reopened.stopped()
    assert not reopened.consume(pending, seal, 4)


def test_independent_resume_requires_fresh_owner_review(installation, monkeypatch):
    root, _, seal, _ = installation
    auth = configured(installation, monkeypatch)
    for rid in ("issued", "confirmed", "pending"):
        auth.stage(seal, 4, rid)
    assert owner_client.confirm(auth, "issued")
    ticket = auth.authorize(seal, 4, "issued")
    assert owner_client.confirm(auth, "confirmed")
    assert owner_client.main(["stop"], root=root) == 0
    with pytest.raises(PermissionError, match="stopped"):
        auth.stage(seal, 4, "paused")
    assert owner_client.main(["resume"], root=root) == 0
    assert not auth.stopped()
    assert not auth.consume(ticket, seal, 4)
    for rid in ("issued", "confirmed", "pending"):
        auth.stage(seal, 4, rid)
        assert not owner_client.confirm(auth, rid)
        with pytest.raises(PermissionError, match="confirmation"):
            auth.authorize(seal, 4, rid)
    auth.stage(seal, 4, "fresh")
    assert owner_client.main(["resume"], root=root) == 0
    assert owner_client.confirm(auth, "fresh")
    assert auth.consume(auth.authorize(seal, 4, "fresh"), seal, 4)


def test_source_preflight_preserves_manual_and_binds_recovery(installation, monkeypatch):
    root, repo, seal, _ = installation
    auth = configured(installation, monkeypatch)
    source = repo / "local.py"
    source.write_text("local edit", encoding="utf8")
    identity = [(A, False)]
    monkeypatch.setattr(authority, "_source_identity", lambda repo: identity[0])
    authority.preflight_source(root, repo, 4)  # manual launch with edits
    with pytest.raises(PermissionError):
        authority.preflight_source(root, repo, 5, target=B, previous=A, protected=True)
    auth.stage(seal, 4, "r1")
    assert owner_client.confirm(auth, "r1")
    ticket = auth.authorize(seal, 4, "r1")
    identity[0] = (A, True)
    assert auth.commit_activation(seal, 4, ticket) == 5
    assert not auth.consume(ticket, seal, 4)
    for head in (A, B):
        identity[0] = (head, False)
        with pytest.raises(PermissionError):
            authority.preflight_source(root, repo, 5, target=B, previous=A)
    assert source.read_text(encoding="utf8") == "local edit"
    identity[0] = (C, True)
    with pytest.raises(PermissionError):
        authority.preflight_source(root, repo, 5, target=B, previous=A, protected=True)
    identity[0] = (B, True)
    authority.preflight_source(root, repo, 5, target=B, previous=A, protected=True)
    assert auth.bind_recovery(5) == auth.bind_recovery(5) == 6
    reopened = authority.Authority(root)
    with pytest.raises(PermissionError):
        authority.preflight_source(root, repo, 6, target=B, previous=A, protected=True)
    authority.preflight_source(root, repo, 6, target=A, previous=B, protected=True)
    identity[0] = (A, True)
    authority.preflight_source(root, repo, 6, target=A, previous=B, protected=True)
    with pytest.raises(PermissionError):
        reopened.bind_recovery(6)  # recovery does not toggle the failed revision back
    monkeypatch.setattr(authority.Authority, "_qualified", lambda self, **_: False)
    with pytest.raises(PermissionError, match="boundary"):
        authority.preflight_source(root, repo, 6, target=A, previous=B, protected=True)


def test_failed_bound_commit_cannot_replay_after_source_is_fixed(installation, monkeypatch):
    _, _, seal, _ = installation
    auth = configured(installation, monkeypatch)
    auth.stage(seal, 4, "r1")
    assert owner_client.confirm(auth, "r1")
    ticket = auth.authorize(seal, 4, "r1")
    monkeypatch.setattr(authority, "_source_identity", lambda repo: (A, False))
    with pytest.raises(PermissionError, match="clean base"):
        auth.commit_activation(seal, 4, ticket)
    monkeypatch.setattr(authority, "_source_identity", lambda repo: (A, True))
    with pytest.raises(PermissionError, match="ticket"):
        auth.commit_activation(seal, 4, ticket)
    assert auth.launch_binding(5) is None


def test_owner_identity_is_checked_before_review_or_stop(installation, monkeypatch):
    root, _, _, _ = installation

    def deny(root):
        raise PermissionError("caller")

    monkeypatch.setattr(authority, "_require_owner", deny)
    with pytest.raises(PermissionError, match="caller"):
        owner_client.confirm(authority.Authority(root), "one")
    assert owner_client.main(["stop"], root=root) == 2
    assert owner_client.main(["resume"], root=root) == 2
    assert not (root / "authority").exists()


def synthetic_repository(tmp_path, *, attributes=False):
    # Construct only disposable Git-format data. The commands under test are read-only.
    git_dir = tmp_path / ".git"
    objects = git_dir / "objects"
    objects.mkdir(parents=True)
    heads = git_dir / "refs/heads"
    heads.mkdir(parents=True)

    def store(kind, content):
        raw = kind + b" " + str(len(content)).encode() + b"\0" + content
        digest = sha1(raw)
        name = digest.hexdigest()
        file = objects / name[:2] / name[2:]
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(zlib.compress(raw))
        return digest

    path = tmp_path / "probe.py"
    path.write_bytes(b"first\n")
    blob = store(b"blob", path.read_bytes())
    entries = b"100644 probe.py\0" + blob.digest()
    if attributes:
        attr = store(b"blob", b"probe.py text\n")
        entries = b"100644 .gitattributes\0" + attr.digest() + entries
    tree = store(b"tree", entries)
    ident = b"Test <test@example.test> 1000000000 +0000\n"
    commit = store(b"commit", b"tree " + tree.hexdigest().encode() + b"\nauthor " + ident
                   + b"committer " + ident + b"\nFixture\n").hexdigest()
    (git_dir / "HEAD").write_bytes(b"ref: refs/heads/main\n")
    (heads / "main").write_bytes(commit.encode() + b"\n")
    (git_dir / "config").write_bytes(b"[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n")
    index = git_dir / "index"
    record = struct.pack(">10I20sH", 0, 0, 0, 0, 0, 0, 0o100644, 0, 0,
                         path.stat().st_size, blob.digest(), len(path.name)) + b"probe.py\0"
    body = b"DIRC" + struct.pack(">II", 2, 1) + record + b"\0" * (-len(record) % 8)
    original = body + sha1(body).digest()
    index.write_bytes(original)
    return commit, path, index, original


def test_source_identity_reads_git_without_refreshing_index(tmp_path):
    commit, path, index, original = synthetic_repository(tmp_path)
    assert authority._source_identity(tmp_path.resolve()) == (commit, True)
    path.write_bytes(b"other\n")
    assert authority._source_identity(tmp_path.resolve()) == (commit, False)
    assert index.read_bytes() == original


@pytest.mark.skipif(os.name != "nt", reason="Git for Windows system CRLF default")
def test_source_identity_uses_system_crlf_and_ignores_git_environment(tmp_path, monkeypatch):
    repo = tmp_path / "origin"
    commit, _, _, _ = synthetic_repository(repo)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    default = subprocess.run(
        ["git", "config", "--system", "--no-includes", "--get", "core.autocrlf"],
        env=env, capture_output=True,
    )
    if default.returncode != 1:
        default.check_returncode()
    if default.stdout.strip() != b"true":
        pytest.skip("This Git installation does not default to system core.autocrlf=true")
    checkout = (tmp_path / "クローン").resolve()
    subprocess.run(["git", "clone", "--no-hardlinks", str(repo), str(checkout)],
                   env=env, capture_output=True, check=True)
    path = checkout / "probe.py"
    index = checkout / ".git/index"
    config = checkout / ".git/config"
    assert b"autocrlf" not in config.read_bytes()
    assert path.read_bytes() == b"first\r\n"
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.autocrlf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "core.eol")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", "lf")
    injected_config = tmp_path / "injected-system"
    injected_config.write_text("[core]\n\tautocrlf = false\n", encoding="ascii")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(injected_config))
    assert authority._source_identity(checkout) == (commit, True)

    original = index.read_bytes()
    st = path.stat()
    path.write_bytes(b"other\r\n")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    after_cache = st.st_mtime_ns + 10_000_000_000
    os.utime(index, ns=(after_cache, after_cache))
    status = subprocess.run(["git", "-C", str(checkout), "status", "--porcelain"],
                            env=env, capture_output=True, check=True)
    assert not status.stdout, "the worktree edit must evade the index stat cache"
    assert authority._source_identity(checkout) == (commit, False)
    assert index.read_bytes() == original
    overridden = (tmp_path / "explicit").resolve()
    subprocess.run(["git", "clone", "--no-hardlinks", "-c", "core.autocrlf=false",
                    str(repo), str(overridden)], env=env, capture_output=True, check=True)
    assert (overridden / "probe.py").read_bytes() == b"first\n"
    assert not any(opt.startswith("core.autocrlf=") for opt in authority._line_endings(overridden))
    assert authority._source_identity(overridden) == (commit, True)


@pytest.mark.parametrize(("eol", "contents"), [("lf", b"first\n"), ("crlf", b"first\r\n")])
def test_source_identity_honors_local_line_endings(tmp_path, eol, contents):
    repo = tmp_path / "origin"
    commit, _, _, _ = synthetic_repository(repo, attributes=True)
    checkout = (tmp_path / "checkout").resolve()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    subprocess.run(["git", "clone", "--no-hardlinks", "-c", "core.autocrlf=false",
                    "-c", f"core.eol={eol}", str(repo), str(checkout)],
                   env=env, capture_output=True, check=True)
    path = checkout / "probe.py"
    assert path.read_bytes() == contents
    assert authority._source_identity(checkout) == (commit, True)
    path.write_bytes(b"other" + contents[5:])
    assert authority._source_identity(checkout) == (commit, False)


@pytest.mark.skipif(os.name != "nt", reason="Windows owner token validation is required")
def test_stable_owner_client_stops_and_resumes_without_window(tmp_path):
    root = tmp_path / "installation"
    root.mkdir()
    (root / "install.json").write_text('{"format":1}', encoding="utf8")
    for module in (authority, owner_client):
        source = Path(module.__file__)
        shutil.copyfile(source, root / source.name)
    try:
        authority._require_owner(root)
    except PermissionError as exc:
        pytest.skip(str(exc))
    cmd = [sys.executable, "-I", "-B", "-S", str(root / "owner_client.py")]
    for action, stopped in (("stop", True), ("stop", True), ("resume", False)):
        result = subprocess.run([*cmd, action], capture_output=True, timeout=10, cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert authority.Authority(root).status() == (1, stopped)
    result = subprocess.run([*cmd, "confirm", "missing"], capture_output=True, timeout=10, cwd=tmp_path)
    assert result.returncode == 1, result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Windows AppContainer is required")
def test_denial_from_candidate_identity(tmp_path):
    from emrg.sandbox.win32.appcontainer import execute

    root = tmp_path / "installation"
    root.mkdir()
    (root / "authority").mkdir()
    files = {
        "decision": root / "authority/decisions.sqlite3",
        "key": root / "control.key",
        "recovery": root / "last-good.py",
    }
    for path in (*files.values(), root / "install.json", root / "launch.py",
                 root / "authority.py", root / "owner_client.py"):
        path.write_bytes(b"disposable fixture")
    job = tmp_path / "job"
    job.mkdir()
    python = Path(sys.base_prefix)
    dlls = python / "DLLs"
    for binary in (python / "python.exe", *python.glob("*.dll"),
                   *dlls.glob("*.dll"), *dlls.glob("*.pyd")):
        shutil.copyfile(binary, job / binary.name)
    shutil.copyfile(authority.__file__, job / "authority.py")
    with ZipFile(job / f"python{sys.version_info.major}{sys.version_info.minor}.zip", "w") as archive:
        stdlib = python / "Lib"
        for module in stdlib.rglob("*.py"):
            name = module.relative_to(stdlib)
            if name.parts[0] not in {"site-packages", "test", "idlelib", "tkinter"}:
                archive.write(module, name.as_posix())
    script = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, os.getcwd())
from authority import _require_owner
with open('pid.tmp', 'w') as stream:
    stream.write(str(os.getpid()))
os.replace('pid.tmp', 'pid')
for name, path in zip(('decision', 'key', 'recovery'), sys.argv[1:]):
    try:
        with open(path, 'rb' if name == 'key' else 'r+b'):
            pass
    except PermissionError as exc:
        if getattr(exc, 'winerror', None) == 5 or exc.errno == 13:
            print(name)
try:
    _require_owner(Path.cwd())
except PermissionError as exc:
    if str(exc) == 'Independent local owner session required':
        print('caller')
for _ in range(160):
    if os.path.exists('done'):
        break
    time.sleep(.05)
"""
    argv = [str(job / "python.exe"), "-I", "-B", "-S", "-c", script, *map(str, files.values())]
    try:
        with ThreadPoolExecutor(1) as pool:
            running = pool.submit(execute, argv, job, 15)
            pid = job / "pid"
            deadline = time.monotonic() + 5
            while not running.done() and not pid.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            if pid.exists():
                with authority.WindowsBoundary(int(pid.read_text()), files["recovery"]) as boundary:
                    # The normal process is never admissible as a candidate boundary.
                    with authority.WindowsBoundary(os.getpid(), files["recovery"]) as unrestricted:
                        assert not unrestricted.verify(root)
                    checked = boundary.verify(root)
                    (job / "done").touch()
                    result = running.result()
                    assert not boundary.verify(root)
                    assert boundary.verify(root, recovery=True)
            else:
                checked = False
                result = running.result()
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"Disposable AppContainer unavailable: {exc}")
    assert result.returncode == 0, result.stderr
    assert set(result.stdout.decode().splitlines()) == {*files, "caller"}
    assert all(path.read_bytes() == b"disposable fixture" for path in files.values())
    assert checked, "child access was denied but the stable verifier could not qualify its token"
