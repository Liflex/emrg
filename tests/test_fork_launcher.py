import json
import pytest
from bootstrap.launch import settings, exclusive, address, selected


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
