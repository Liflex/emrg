"""Exercise the public fork's ignore rules in an isolated synthetic Git checkout."""

import os
from pathlib import Path
import subprocess

import pytest


RULES = Path(__file__).resolve().parents[1] / ".gitignore"
PRIVATE_PATHS = (
    ".emrg/global/sessions_index.json",
    ".emrg.copy",
    ".emrg-verify",
    "nested/work/.emrg-scratch/trace.txt",
    ".opencode/session.txt",
    ".codex/config.toml",
    ".herdr/board.json",
    "nested/work/.opencode/session.txt",
    "nested/work/.codex/.env.example",
    "nested/work/.herdr",
    ".idea/workspace.xml",
    ".vscode/settings.json",
    ".vscode/launch.json",
    "nested/work/.idea/workspace.xml",
    "nested/work/.vscode/settings.json",
    "nested/work/.vscode/launch.json",
    "saved/EMRG Liflex/install.json",
    "install.json",
    "persona/record.md",
    "knowledge/record.json",
    "memory/record.md",
    "notes/record.md",
    "profile/record.toml",
    "profile.json",
    "profiles/record.toml",
    "profiles.json",
    "observations/record.json",
    "sessions/fixture/meta.json",
    "history/fixture.json",
    "logs/rotated.txt",
    "nested/install/local/persona/projects/demo/PROJECT.md",
    "nested/install/local/knowledge/journal.json",
    "nested/install/local/memory/record.md",
    "nested/install/local/notes/record.md",
    "nested/install/local/profile/route.json",
    "nested/install/local/profile.json",
    "nested/install/local/profiles/route.json",
    "nested/install/local/profiles.json",
    "nested/install/local/observations/record.json",
    "nested/install/local/projects/demo/.emrg/sessions/demo/meta.json",
    "nested/install/local/sessions/demo/meta.json",
    "nested/install/local/history/trace.txt",
    "nested/install/local/logs/rotated.txt",
    "SOUL.md",
    "USER.md",
    "TOOLS.md",
    "PROJECT.md",
    "MEMORY.md",
    "nested/trace/history.jsonl",
    "nested/trace/history.jsonl.2",
    "nested/trace/history.jsonl.merging",
    "nested/trace/history_260101.jsonl",
    "nested/trace/history/history_260101.jsonl.1",
    "nested/trace/history/history_260101.jsonl.merging",
    "nested/trace/chat-history.json",
    "nested/trace/chat_history.jsonl",
    "nested/trace/input_history.jsonl",
    "nested/trace/input_history.jsonl.tmp",
    "nested/credentials.json~",
    "nested/id_ed25519~",
    "nested/trace/inbox.jsonl",
    "nested/trace/scheduled-messages.jsonl",
    "nested/trace/rants.jsonl",
    "nested/trace/usage-ledger.jsonl",
    "nested/trace/usage-anchor.jsonl",
    "nested/trace/llm.jsonl",
    "nested/trace/llm.jsonl.2",
    "nested/trace/sessions_index.json",
    "nested/trace/session_index.json",
    "nested/trace/session-index.json",
    ".env",
    "nested/.env.production.local",
    "nested/.envrc",
    ".codex/.env.example",
    "nested/.git-credentials",
    "nested/.netrc",
    "nested/.ssh/custom-identity",
    "nested/.aws/credentials",
    "nested/auth.json",
    "nested/fixture.keys.json",
    "nested/credentials.json",
    "nested/credentials.yml",
    "nested/secrets.toml",
    "nested/id_ed25519",
    "nested/fixture.pem",
    "nested/fixture.p12",
    "nested/control.key",
    "nested/daemon.log",
    "nested/daemon.log.2",
    "nested/settings.json.bak-260101",
    *(
        f"nested/state{extension}{sidecar}"
        for extension in (".db", ".sqlite", ".sqlite3")
        for sidecar in ("", "-wal", "-shm", "-journal")
    ),
)
PUBLIC_PATHS = (
    ".env.example",
    "modules/demo/.env.example",
    "modules/demo/module.json",
    "modules/demo/persona/template.md",
    "modules/demo/profiles/fixture.yaml",
    "modules/demo/sessions/README.md",
    "modules/demo/install.json",
    "modules/example/memory/README.md",
    "modules/example/profile/README.md",
    "modules/example/profile.json",
    "modules/example/.idea/codeStyles/Project.xml",
    "modules/example/.vscode/extensions.json",
    "docs/guide.md",
    "docs/screenshots/example.png",
    "docs/notes/guide.md",
    "templates/PROJECT.md",
    "templates/config.yml",
    "tests/fixtures/generated/sample.jsonl",
    "tests/fixtures/generated/history_schema.jsonl",
    "emrg/session.py",
    "emrg/fork/observations.py",
    "emrg/fork/profiles.py",
)


@pytest.mark.parametrize(
    "paths, ignored",
    [(PRIVATE_PATHS, True), (PUBLIC_PATHS, False)],
    ids=["private-state", "public-files"],
)
def test_fork_public_file_visibility(tmp_path, paths, ignored):
    inherited = (
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "HOME", "USERPROFILE", "EMRG_FORK_HOME", "XDG_CONFIG_HOME", "APPDATA",
        "LOCALAPPDATA", "CODEX_HOME", "TEMP", "TMP",
    )
    env = {name: os.environ[name] for name in inherited if name in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    git = ["git", "-c", f"core.excludesFile={os.devnull}"]
    subprocess.run([*git, "init", "--quiet", "--template="], cwd=tmp_path, env=env, check=True)
    (tmp_path / ".gitignore").write_bytes(RULES.read_bytes())
    for path in paths:
        fixture = tmp_path / path
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_text("synthetic fixture\n", encoding="utf-8")

    result = subprocess.run(
        [*git, "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=tmp_path,
        env=env,
        input=b"".join(path.encode("utf-8") + b"\0" for path in paths),
        capture_output=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr.decode("utf-8", errors="replace")
    matched = set(result.stdout.decode("utf-8").split("\0")) - {""}
    assert matched == (set(paths) if ignored else set())
