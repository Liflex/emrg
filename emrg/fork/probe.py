"""Start the candidate's Python controller imports inside a disposable AppContainer."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

_SCRIPT = """
from pathlib import Path
import sys
sys.path.insert(0,str(Path.cwd()/'src'))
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
    if os.name!="nt" or not (tree/"emrg/fork/instance.py").is_file():
        return False
    from emrg.sandbox.win32.appcontainer import execute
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
                     "jinja2","markupsafe","click"):
            if (packages/name).is_dir():
                shutil.copytree(packages/name,src/name,ignore=shutil.ignore_patterns("__pycache__"))
        for file in packages.glob("typing_extensions.py"):
            shutil.copyfile(file,src/file.name)
        for name in ("bootstrap","emrg","modules"):
            source = tree/name
            if not source.exists():
                continue
            for folder,dirs,files in os.walk(source):
                dirs[:] = [d for d in dirs if d not in ("gui","__pycache__","node_modules")]
                for file in files:
                    p = Path(folder)/file
                    if p.suffix not in (".py",".json",".md"):
                        continue
                    if p.resolve()!=p.absolute() or p.stat().st_nlink!=1:
                        return False
                    target = src/p.relative_to(tree)
                    target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(p,target)
        result = execute([str(job/"python.exe"),"-I","-B","-S","-c",_SCRIPT],job,25)
        return result.returncode==0 and result.stdout.strip()==b"ready"
