import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop")
@pytest.mark.parametrize("source", [False, True], ids=["prepared", "source"])
def test_shortcut_unicode(tmp_path, source):
    desktop = tmp_path / "Рабочий стол 日本"
    desktop.mkdir()
    root = tmp_path / "Тест 日本 EMRG"
    if source:
        script = "scripts/Enable-Source.ps1"
        work = Path.cwd()
        target = work / ".venv" / "Scripts" / "pythonw.exe"
        arguments = f'-I -B "{work / "bootstrap" / "launch.py"}" gui "{root}"'
    else:
        script = "scripts/New-ForkShortcut.ps1"
        work = root
        target = root / "venv" / "Scripts" / "pythonw.exe"
        target.parent.mkdir(parents=True)
        target.touch()
        (root / "launch.py").touch()
        (root / "install.json").write_text('{"format":1}')
        arguments = f'-I -B "{root / "launch.py"}" gui'

    cmd = ["pwsh.exe", "-NoProfile", "-File", script,
           "-Root", str(root), "-Desktop", str(desktop)]
    subprocess.run(cmd, check=True)
    link = desktop / "EMRG Liflex.lnk"
    before = link.read_bytes()
    result = subprocess.check_output([
        "pwsh.exe", "-NoProfile", "-Command",
        "$folder=(New-Object -ComObject Shell.Application).NameSpace($env:LINK_DIR);"
        "$s=$folder.ParseName('EMRG Liflex.lnk').GetLink;"
        "$s.Path;$s.WorkingDirectory;$s.Arguments"
    ], env=dict(os.environ, LINK_DIR=str(desktop)), encoding="utf-8")
    assert result.splitlines() == [str(target), str(work), arguments]
    assert subprocess.run(cmd).returncode != 0
    assert link.read_bytes() == before
    assert list(desktop.iterdir()) == [link]
