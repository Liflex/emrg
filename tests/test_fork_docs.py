from pathlib import Path
import re
import pytest


def commands(text):
    return set(re.findall(r"^\| `(/[a-z]+)`",text,flags=re.M))


def test_language_links_and_workflow():
    main = Path("README.md").read_text(encoding="utf8")
    original = "https://github.com/argszero/emrg/blob/master/README.md"
    assert re.fullmatch(r"# \[EMRG[^]]*\]\(" + re.escape(original) + r"\)", main.splitlines()[0])
    assert main.index('id="ru"') < main.index("## Русский") < main.index('id="en"') < main.index("## English")
    for path in ("README.md", "README.ru.md", "README.cn.md"):
        text = Path(path).read_text(encoding="utf8")
        for link in re.findall(r"\]\(([^)]+)\)", text):
            if link.startswith("https://"):
                continue
            name, _, anchor = link.partition("#")
            target = Path(name or path)
            assert target.is_file(), link
            if anchor:
                assert f'id="{anchor}"' in target.read_text(encoding="utf8"), link
    workflow=Path(".github/workflows/build-release.yml").read_text(encoding="utf8")
    assert not re.search(r"^  push:",workflow,re.M)


def test_reference():
    text=Path("docs/fork-reference.md").read_text(encoding="utf8")
    source=Path("emrg/fork/client.py").read_text(encoding="utf8")
    actual=set(re.findall(r'"/([a-z]+)(?: |")',source))
    assert {"/"+cmd for cmd in actual} == commands(text)
    assert commands(text.replace("/changes","")) != commands(text)
