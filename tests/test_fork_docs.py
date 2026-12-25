from pathlib import Path
import re
import pytest


def commands(text):
    return set(re.findall(r"^\| `(/[a-z]+)`",text,flags=re.M))


def test_language_links_and_workflow():
    for path in ("README.md","README.ru.md"):
        text=Path(path).read_text(encoding="utf8")
        assert text.startswith("# EMRG")
        assert "https://github.com/argszero/emrg" in text
        for link in re.findall(r"\]\(([^)#]+)\)",text):
            assert link.startswith("https://") or Path(link).is_file()
    workflow=Path(".github/workflows/build-release.yml").read_text(encoding="utf8")
    assert not re.search(r"^  push:",workflow,re.M)


def test_reference():
    text=Path("docs/fork-reference.md").read_text(encoding="utf8")
    source=Path("emrg/fork/client.py").read_text(encoding="utf8")
    actual=set(re.findall(r'"/([a-z]+)(?: |")',source))
    assert {"/"+cmd for cmd in actual} == commands(text)
    assert commands(text.replace("/changes","")) != commands(text)
