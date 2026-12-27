import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ("launch.py", "authority.py", "owner_client.py")
POWERSHELL = ["pwsh.exe", "-NoProfile"]


@pytest.fixture
def stand(tmp_path):
    repo = tmp_path / "Исходники 日本"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull,
             "-c", "user.name=Installer fixture", "-c", "user.email=installer@example.test",
             *args], env=env, stderr=subprocess.PIPE, encoding="utf-8",
        ).strip()

    git("init")
    candidate = "raise RuntimeError('installer ran candidate code')\n"
    for path in [*(f"bootstrap/{name}" for name in BOOTSTRAP), "emrg/fork/instance.py"]:
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(candidate, encoding="ascii")
    index = repo / "emrg/gui/renderer/src/index.html"
    index.parent.mkdir(parents=True)
    index.write_text("<html></html>", encoding="ascii")
    git("add", ".")
    git("commit", "-m", "Synthetic installer source")
    return repo, git("rev-parse", "HEAD"), env


def build_fixtures(gui):
    for name in ("node_modules/electron/dist/electron.exe", "renderer/node_modules/vite/package.json",
                 "renderer/dist/index.html"):
        artifact = gui / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.touch()


def prepared_dependencies(tmp_path, env, root):
    # Exercise Prepare-Fork offline with a real empty venv and fixture build artifacts.
    # Fail before any dependency command if the stable files were copied too late.
    bin_dir = tmp_path / "offline-tools"
    bin_dir.mkdir()
    helper = bin_dir / "dependencies.py"
    helper.write_text(
        "import os, subprocess, sys\n"
        "from pathlib import Path\n"
        "root = Path(os.environ['TEST_INSTALL_ROOT'])\n"
        "trusted = Path(os.environ['TEST_BOOTSTRAP'])\n"
        "for name in ('launch.py', 'authority.py', 'owner_client.py'):\n"
        "    assert (root / name).read_bytes() == (trusted / name).read_bytes()\n"
        "if sys.argv[1] == 'uv':\n"
        "    subprocess.run([sys.executable, '-I', '-B', '-m', 'venv', '--without-pip', "
        "os.environ['UV_PROJECT_ENVIRONMENT']], check=True)\n"
        "else:\n"
        "    gui = root / 'source/emrg/gui'\n"
        "    for rel in ('node_modules/electron/dist/electron.exe', 'renderer/dist/index.html'):\n"
        "        path = gui / rel\n"
        "        path.parent.mkdir(parents=True, exist_ok=True)\n"
        "        path.touch()\n"
        "    if sys.argv[-1] == 'build' and os.environ.get('TEST_EDIT_BOOTSTRAP'):\n"
        "        (root / 'authority.py').write_bytes(b'# Edited by dependency preparation')\n",
        encoding="ascii",
    )
    for tool in ("uv", "npm"):
        (bin_dir / f"{tool}.cmd").write_text(
            f'@"%TEST_PYTHON%" -I -B -S "%TEST_DEPENDENCIES%" {tool} %*\n', encoding="ascii")
    return dict(env, PATH=os.pathsep.join((str(bin_dir), env["PATH"])),
                TEST_INSTALL_ROOT=str(root), TEST_BOOTSTRAP=str(ROOT / "bootstrap"),
                TEST_PYTHON=sys.executable, TEST_DEPENDENCIES=str(helper))


def run_script(name, args, env):
    return subprocess.run([*POWERSHELL, "-File", str(ROOT / "scripts" / name), *map(str, args)],
                          env=dict(env, PYTHONIOENCODING="utf-8"), capture_output=True,
                          encoding="utf-8", errors="replace", timeout=60)


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop")
@pytest.mark.parametrize("source", [False, True], ids=["prepared", "source"])
def test_shortcut_unicode(tmp_path, stand, source):
    repo, commit, env = stand
    desktop = tmp_path / "Рабочий стол 日本"
    desktop.mkdir()
    root = tmp_path / "Тест 日本 EMRG"
    args = ["-Root", root, "-Desktop", desktop]
    if source:
        script = "Enable-Source.ps1"
        args += ["-Repository", repo]
        subprocess.run([sys.executable, "-I", "-B", "-m", "venv", "--without-pip", str(repo / ".venv")],
                       env=env, capture_output=True, check=True, timeout=30)
        build_fixtures(repo / "emrg/gui")
        target = repo / ".venv/Scripts/pythonw.exe"
        arguments = f'-I -B -S "{root / "launch.py"}" gui "{root}"'
    else:
        script = "New-ForkShortcut.ps1"
        env = prepared_dependencies(tmp_path, env, root)
        prepare_args = ["-Root", root, "-Repository", repo, "-Commit", commit]
        prepared = run_script("Prepare-Fork.ps1", prepare_args, env)
        assert prepared.returncode == 0, prepared.stderr
        assert run_script("Prepare-Fork.ps1", prepare_args, env).returncode != 0
        target = root / "venv/Scripts/pythonw.exe"
        arguments = f'-I -B -S "{root / "launch.py"}" gui'

    result = run_script(script, args, env)
    assert result.returncode == 0, result.stderr
    link = desktop / "EMRG Liflex.lnk"
    before = link.read_bytes()
    result = subprocess.check_output([
        *POWERSHELL, "-Command",
        "$folder=(New-Object -ComObject Shell.Application).NameSpace($env:LINK_DIR);"
        "$s=$folder.ParseName('EMRG Liflex.lnk').GetLink;"
        "$s.Path;$s.WorkingDirectory;$s.Arguments"
    ], env=dict(env, LINK_DIR=str(desktop)), encoding="utf-8", timeout=15)
    assert result.splitlines() == [str(target), str(root), arguments]
    assert run_script(script, args, env).returncode != 0
    assert link.read_bytes() == before
    assert list(desktop.iterdir()) == [link]
    assert (root / "control.key").stat().st_size == 32

    installation = json.loads((root / "install.json").read_text(encoding="utf-8"))
    assert Path(installation["launcher"]) == root / "launch.py"
    assert installation["initial"] == commit
    assert installation.get("source", False) is source
    for name in BOOTSTRAP:
        assert (root / name).read_bytes() == (ROOT / "bootstrap" / name).read_bytes()
        assert (Path(installation["repo"]) / "bootstrap" / name).read_bytes() != (root / name).read_bytes()

    # Load the actual installed bootstrap and try a protected preflight before
    # selecting a source. No app, controller, candidate import or dialog runs.
    subprocess.run([installation["python"], "-I", "-B", "-S", "-c", """
import runpy
import sys
from pathlib import Path

root = Path(sys.argv[1])
launch = runpy.run_path(str(root / 'launch.py'))
cfg = launch['settings'](root)
launch['verify_installation'](root, cfg)
auth = launch['stable_authority']()
assert Path(auth.__file__).parent == root
try:
    auth.preflight_source(root, cfg['repo'], 2, protected=True)
except PermissionError as exc:
    assert 'stable activation binding' in str(exc)
else:
    raise AssertionError('protected preflight admitted without a boundary')
""", str(root)], env=env, cwd=repo, capture_output=True, check=True, timeout=15)


@pytest.mark.skipif(os.name != "nt", reason="Windows installer")
def test_prepare_refuses_bootstrap_changed_during_build(tmp_path, stand):
    repo, commit, env = stand
    root = tmp_path / "Изменение 日本"
    env = prepared_dependencies(tmp_path, env, root)
    env["TEST_EDIT_BOOTSTRAP"] = "1"
    result = run_script("Prepare-Fork.ps1", ["-Root", root, "-Repository", repo, "-Commit", commit], env)
    assert result.returncode != 0
    assert "Stable bootstrap changed during preparation" in result.stderr
    assert not (root / "install.json").exists()
    assert not (root / "control.key").exists()
