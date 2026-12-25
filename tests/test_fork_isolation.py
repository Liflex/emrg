import os
import socket
import subprocess
from pathlib import Path

import pytest

from emrg.sandbox.contract import SandboxUnavailableError


def test_missing_isolation(tmp_path):
    from emrg.fork.execution import run_isolated
    (tmp_path / ".git").mkdir()
    with pytest.raises(SandboxUnavailableError):
        run_isolated(["cmd.exe", "/c", "echo unsafe"], tmp_path, 3)


@pytest.mark.skipif(os.name != "nt", reason="Windows AppContainer")
def test_untrusted_job(tmp_path):
    from emrg.fork.execution import run_isolated
    work = tmp_path / "work"
    work.mkdir()
    cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
    private = ["profile", "other_chat", "git", "controller"]
    for key in private:
        (tmp_path / key).write_text("private-marker")
    with socket.socket() as observer:
        observer.bind(("127.0.0.1", 0))
        observer.listen()
        with socket.create_connection(observer.getsockname(), timeout=1):
            observer.accept()[0].close()
        observer.settimeout(0.25)
        probe = ["@echo off", "echo yes>own.txt", "type own.txt", "curl.exe --version"]
        for key in private:
            probe.append(f'type "{tmp_path / key}" 2>nul || echo denied-{key}')
        port = observer.getsockname()[1]
        probe.append(f'curl.exe -s --max-time 1 http://127.0.0.1:{port} || echo denied-network')
        probe.append(f'cmd.exe /c curl.exe -s --max-time 1 http://127.0.0.1:{port} || echo denied-child')
        (work / "probe.cmd").write_text("\n".join(probe), encoding="ascii")
        result = run_isolated([str(cmd), "/d", "/c", "probe.cmd"], work, 15)
        assert b"yes" in result.stdout and b"curl " in result.stdout, result
        assert b"private-marker" not in result.stdout
        for key in private + ["network", "child"]:
            assert ("denied-" + key).encode() in result.stdout
        with pytest.raises(socket.timeout):
            observer.accept()

def test_original_tools_cannot_be_registered_in_fork(monkeypatch):
    from emrg.tools.registry import ToolRegistry
    from types import SimpleNamespace
    monkeypatch.setenv("EMRG_FORK_HOME", "trial")
    registry = ToolRegistry()
    registry.register(SimpleNamespace(definition=lambda: SimpleNamespace(name="shell")))
    assert registry.get("shell") is None
