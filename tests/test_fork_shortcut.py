import os
from pathlib import Path
import subprocess
import pytest


@pytest.mark.skipif(os.name!="nt",reason="Windows desktop")
def test_shortcut_unicode(tmp_path):
    root = tmp_path/"Тест EMRG"
    scripts = root/"venv"/"Scripts"
    scripts.mkdir(parents=True)
    (scripts/"pythonw.exe").touch()
    (root/"launch.py").touch()
    (root/"install.json").write_text('{"format":1}')
    cmd = ["pwsh.exe","-NoProfile","-File","scripts/New-ForkShortcut.ps1",
           "-Root",str(root),"-Desktop",str(tmp_path)]
    subprocess.run(cmd,check=True)
    link = tmp_path/"EMRG Liflex.lnk"
    assert link.is_file()
    result = subprocess.check_output(["pwsh.exe","-NoProfile","-Command",
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK);"
        "$s.TargetPath;$s.Arguments"],env=dict(os.environ,LINK=str(link))).decode("utf8")
    assert str(scripts/"pythonw.exe") in result
    assert "launch.py" in result
    assert subprocess.run(cmd).returncode != 0
