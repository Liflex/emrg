"""Exercise a candidate only inside a disposable AppContainer."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from .observations import SELF_CHECKS


def _freeze_checks():
    """Capture fixtures from the bootstrapped generation, never from a proposal."""
    root = Path(__file__).resolve().parent
    try:
        files = {"self_checks.py": (root / "self_checks.py").read_bytes()}
        optional = root / "turn_checks.py"
        if optional.exists():
            files[optional.name] = optional.read_bytes()
        return files
    except OSError:
        return {}


_FIXTURES = _freeze_checks()
_EXPECTED = tuple(SELF_CHECKS)
_SOURCE_DIRS = ("bootstrap", "emrg", "modules")
_IGNORED = ("gui", "__pycache__", "node_modules")
_SOURCE_SUFFIXES = (".py", ".json", ".md")

_SETUP = """
import os
from pathlib import Path
import sys
home = Path.cwd()/'home'
for key, directory in (
    ('USERPROFILE', home), ('APPDATA', home/'roaming'),
    ('LOCALAPPDATA', home/'local'), ('EMRG_FORK_HOME', home/'fork'),
):
    directory.mkdir(parents=True, exist_ok=True)
    os.environ[key] = str(directory)
sys.path.insert(0,str(Path.cwd()/'src'))
"""

_BEHAVIOR = """
import asyncio
from importlib.util import module_from_spec, spec_from_file_location

def frozen(name, filename):
    spec = spec_from_file_location(name, Path.cwd()/'fixtures'/filename)
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

async def evaluate(check):
    return [await check._evaluate(code) is None for code in expected]

def trusted_outcomes():
    turn_module = 'emrg.fork.turn_checks'
    previous = sys.modules.get(turn_module)
    try:
        if (Path.cwd()/'fixtures'/'turn_checks.py').is_file():
            frozen(turn_module, 'turn_checks.py')
        check = frozen('emrg.fork._probe_self_checks', 'self_checks.py')
        return asyncio.run(evaluate(check))
    except Exception:
        return [False] * len(expected)
    finally:
        if previous is None:
            sys.modules.pop(turn_module, None)
        else:
            sys.modules[turn_module] = previous

def candidate_outcomes():
    try:
        from emrg.fork.observations import SELF_CHECKS as proposed
        if isinstance(proposed, (tuple, list)) and all(code in proposed for code in expected):
            from emrg.fork import self_checks
            return asyncio.run(evaluate(self_checks))
    except Exception:
        pass
    return [False] * len(expected)

trusted = trusted_outcomes()
candidate = candidate_outcomes()
for code, trusted_ok, candidate_ok in zip(expected, trusted, candidate):
    outcome = 'ok' if trusted_ok and candidate_ok else 'failed'
    print(f'{code}:{outcome}')
"""

_STARTUP = """
from emrg.fork.instance import Runtime
from emrg.fork.state import open_state
from emrg.fork.journal import Journal
from emrg.fork.cards import Cards
from emrg.fork.modules import Modules
db=open_state(Path.cwd()/'scratch','one')
assert Journal(db).recover()['pending']==[]
assert Cards(db).all()==[]
assert not Modules(db,Path.cwd()/'src/modules').active()
db.close()
print('ready')
"""


def probe(tree):
    return _run(tree)[0]


def behavior_probe(tree, files):
    """Return separate startup and behavioral evidence for the sealed input files."""
    if not _FIXTURES or not _EXPECTED or len(set(_EXPECTED)) != len(_EXPECTED):
        return False, False
    return _run(tree, files)


def _source_paths(tree):
    for name in _SOURCE_DIRS:
        for folder, dirs, files in os.walk(tree / name):
            dirs[:] = [part for part in dirs if part not in _IGNORED]
            for name in files:
                path = Path(folder) / name
                if path.suffix in _SOURCE_SUFFIXES:
                    yield path.relative_to(tree)


def _sealed_paths(files):
    for name in files:
        path = Path(name)
        if (path.parts[0] in _SOURCE_DIRS and path.suffix in _SOURCE_SUFFIXES
                and path.parts[:2] != ("emrg", "gui")
                and not any(part in ("__pycache__", "node_modules") for part in path.parts[:-1])):
            yield path


def _outcome(result, expected=()):
    if result.returncode != 0:
        return False, False
    lines = result.stdout.splitlines()
    startup = bool(lines and lines[-1] == b"ready")
    if not expected:
        return lines == [b"ready"], False
    return startup, startup and lines[:-1] == [f"{code}:ok".encode("ascii") for code in expected]


def _run(tree, files=None):
    if os.name!="nt" or not (tree/"emrg/fork/instance.py").is_file():
        return False, False
    from emrg.sandbox.win32.appcontainer import execute
    try:
        return _run_windows(tree, files, execute)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False, False


def _run_windows(tree, files, execute):
    with tempfile.TemporaryDirectory(prefix="emrg-probe-") as tmp:
        job = Path(tmp)/"run"
        job.mkdir()
        python = Path(sys.base_prefix)
        for file in [python/"python.exe", *python.glob("*.dll")]:
            shutil.copyfile(file,job/file.name)
        for file in (python/"DLLs").iterdir():
            if file.suffix.lower() in (".dll",".pyd"):
                shutil.copyfile(file,job/file.name)
        stdlib = python/"Lib"
        with zipfile.ZipFile(job/f"python{sys.version_info.major}{sys.version_info.minor}.zip","w") as z:
            for file in stdlib.rglob("*.py"):
                rel = file.relative_to(stdlib)
                if rel.parts[0] not in ("site-packages","test","idlelib","tkinter"):
                    z.write(file,str(rel))
        src = job/"src"
        src.mkdir()
        packages = Path(sys.prefix)/"Lib"/"site-packages"
        for name in ("httpx","httpcore","h11","idna","certifi","anyio","sniffio","yaml",
                     "jinja2","markupsafe","click","websockets"):
            if (packages/name).is_dir():
                shutil.copytree(packages/name,src/name,ignore=shutil.ignore_patterns("__pycache__"))
        for file in packages.glob("typing_extensions.py"):
            shutil.copyfile(file,src/file.name)
        paths = _sealed_paths(files) if files is not None else _source_paths(tree)
        for relative in paths:
            path = tree / relative
            if path.resolve() != path.absolute() or path.stat().st_nlink != 1:
                return False, False
            source = path.read_bytes()
            if files is not None and sha256(source).hexdigest() != files[relative.as_posix()]:
                return False, False
            target = src / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source)
        script = _SETUP
        expected = ()
        if files is not None:
            fixtures = job / "fixtures"
            fixtures.mkdir()
            for name, source in _FIXTURES.items():
                (fixtures / name).write_bytes(source)
            expected = _EXPECTED
            script += f"expected = {expected!r}\n" + _BEHAVIOR
        result = execute([str(job/"python.exe"),"-I","-B","-S","-c",script + _STARTUP],job,25)
        return _outcome(result, expected)
