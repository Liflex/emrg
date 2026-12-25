"""Stable Windows launcher. This copy lives beside install.json, outside Git."""
from contextlib import contextmanager, closing
from hashlib import sha256
import json
from multiprocessing.connection import Client
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4


def settings(root):
    cfg = json.loads((root/"install.json").read_text(encoding="utf8"))
    if cfg.get("format") != 1:
        raise ValueError("Unsupported installation format")
    return cfg


def address(root):
    key = sha256(os.path.normcase(str(root.resolve())).encode()).hexdigest()[:32]
    return r"\\.\pipe\emrg-liflex-" + key


@contextmanager
def exclusive(root):
    import msvcrt
    with (root/"controller.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)


def manifest(tree, *, prepared=False):
    files = {}
    def on_error(error):
        raise error
    for folder,dirs,names in os.walk(tree,onerror=on_error):
        path = Path(folder)
        dirs[:] = [d for d in dirs if d not in ("__pycache__",".git",".pytest_cache")]
        if prepared and (path.name=="gui" or path.name=="renderer"):
            # npm build tools are not runtime inputs. Electron itself is sealed separately.
            dirs[:] = [d for d in dirs if d!="node_modules"]
        for entry in dirs+names:
            file = path/entry
            if file.is_symlink() or getattr(file,"is_junction",lambda:False)():
                raise ValueError("Linked runtime input")
        for name in names:
            if name==".git":
                continue
            file = path/name
            with file.open("rb") as stream:
                digest = sha256()
                for chunk in iter(lambda:stream.read(1024*1024),b""):
                    digest.update(chunk)
            files[file.relative_to(tree).as_posix()] = digest.hexdigest()
    return files


def fingerprint(record):
    return sha256(json.dumps(record,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def seal(root,cfg):
    gui = Path(cfg["gui"])
    return fingerprint([manifest(Path(cfg["repo"]),prepared=True),
                        manifest(gui/"node_modules/electron/dist"),manifest(root/"venv")])


def verify_installation(root,cfg):
    if cfg.get("seal") != seal(root,cfg):
        raise ValueError("Prepared installation changed. Restore the approved build.")


def selected(root,cfg):
    dbfile = root/"local"/"control.sqlite3"
    if not dbfile.exists():
        return cfg["repo"],1
    with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unsupported controller format")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "active" not in tables:
            return cfg["repo"],1
        row = db.execute("SELECT bundle,generation FROM active").fetchone()
        if not row or row[0]=="initial":
            return cfg["repo"],1
        sha,generation = row
        if sha == cfg["initial"]:
            return cfg["repo"],generation
        body = json.loads(db.execute("SELECT body FROM versions WHERE sha=?",(sha,)).fetchone()[0])
        if Path(body["root"]).resolve().parent != root/"trees" or sha != body["commit"]:
            raise ValueError("Unexpected version")
        digest = body.pop("digest")
        if fingerprint(body) != digest or manifest(Path(body["root"])) != body["files"]:
            raise ValueError("Version changed after review")
        return body["root"],generation


def request(root,data):
    with Client(address(root),family="AF_PIPE",authkey=(root/"control.key").read_bytes()) as pipe:
        pipe.send_bytes(json.dumps(data,ensure_ascii=False).encode())
        if not pipe.poll(120):
            raise TimeoutError("Controller not responding")
        return json.loads(pipe.recv_bytes(32_000_000))


def restore(root):
    with closing(sqlite3.connect(root/"local"/"control.sqlite3")) as db,db:
        db.execute("BEGIN IMMEDIATE")
        changed = db.execute("UPDATE active SET bundle=previous,previous=NULL,"
            "generation=generation+1 WHERE phase='restoring' AND previous IS NOT NULL")
        return bool(changed.rowcount)


def supervise(root,cfg):
    try:
        with exclusive(root):
            failures = 0
            while True:
                verify_installation(root,cfg)
                try:
                    repo,gen = selected(root,cfg)
                except (ValueError,OSError):
                    if restore(root):
                        continue
                    raise
                cmd = [cfg["python"],"-I","-B","-X","pycache_prefix="+str(root/uuid4().hex),
                       "-c","import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
                       "runpy.run_module('emrg.fork',run_name='__main__')",repo,str(root),str(gen)]
                rc = subprocess.call(cmd,cwd=root,env=dict(os.environ,EMRG_FORK_HOME=str(root/"local")))
                if rc == 42:
                    continue
                if not rc:
                    return 0
                failures += 1
                if failures > 3:
                    return rc
                try:
                    restore(root)
                except sqlite3.Error:
                    return rc
                time.sleep(.4)
    except OSError:
        return 2


def ensure(root,cfg):
    try:
        return request(root,{"op":"ping"})
    except (OSError, EOFError):
        subprocess.Popen([cfg["python"],"-I","-B",str(root/"launch.py"),"serve"],
                         cwd=root,creationflags=subprocess.CREATE_NO_WINDOW,
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for _ in range(400):
        time.sleep(.15)
        try:
            return request(root,{"op":"ping"})
        except (OSError, EOFError):
            continue
    raise RuntimeError("EMRG could not start. Check install.json and local state.")


def launch(root,client):
    cfg = settings(root)
    if client == "serve":
        return supervise(root,cfg)
    if client == "bridge":
        for line in sys.stdin.buffer:
            try:
                data = json.loads(line)
                for attempt in range(60):
                    try:
                        reply = request(root,data)
                        if reply.get("status") != "reconnecting":
                            break
                    except (OSError, EOFError):
                        reply = {"status":"reconnecting"}
                    if data.get("op") not in ("snapshot","send","decide","comment"):
                        break
                    time.sleep(.2)
            except (OSError,EOFError):
                reply = {"status":"reconnecting"}
            print(json.dumps(reply),flush=True)
        return 0
    ensure(root,cfg)
    verify_installation(root,cfg)
    if client == "gui":
        gui = Path(cfg["gui"])
        env = {k:v for k,v in os.environ.items()
               if k not in ("NODE_OPTIONS","ELECTRON_RUN_AS_NODE","NODE_PATH")}
        subprocess.Popen([str(gui/"node_modules/electron/dist/electron.exe"),
                          str(gui/"fork-main.js"),str(root)],cwd=gui,env=env)
        return 0
    if client == "cli":
        sys.path.insert(0,cfg["repo"])
        from emrg.fork.client import cli
        return cli(lambda data:request(root,data))
    raise ValueError("Unknown client")


if __name__ == "__main__":
    sys.exit(launch(Path(__file__).resolve().parent,sys.argv[1] if len(sys.argv)>1 else "gui"))
