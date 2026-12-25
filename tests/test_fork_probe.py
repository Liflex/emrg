import sys
import pytest
from emrg.fork.probe import probe
from pathlib import Path


@pytest.mark.skipif(sys.platform!="win32",reason="AppContainer")
def test_real_probe(tmp_path):
    assert probe(Path.cwd())
    (tmp_path/"broken.py").write_text("raise SyntaxError(")
    assert not probe(tmp_path)
