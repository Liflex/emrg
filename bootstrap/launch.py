"""Stable Windows launcher. This copy lives beside install.json, outside Git."""
from contextlib import contextmanager, closing
from hashlib import sha256
from functools import lru_cache
import importlib.util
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


def protection_paths(paths):
    return stable_authority().protection_paths(paths)


@lru_cache(maxsize=1)
def stable_authority():
    # -I omits the script directory; resolve only the installed sibling.
    path = Path(__file__).resolve().with_name("authority.py")
    if not path.is_file() or path.is_symlink() or path.resolve() != path:
        raise PermissionError("Installed authority unavailable")
    spec = importlib.util.spec_from_file_location("_emrg_stable_authority", path)
    if spec is None or spec.loader is None:
        raise PermissionError("Installed authority unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def initiative_marker(db, generation):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='initiative_launch'").fetchone():
        row = db.execute("SELECT body FROM initiative_launch WHERE generation=?", (generation,)).fetchone()
        if row:
            marker = json.loads(row[0])
            if (not isinstance(marker, dict) or marker.get("kind") not in ("forward", "rollback", "recovery")
                    or any(not isinstance(marker.get(key), str) for key in ("previous", "target", "branch"))):
                raise PermissionError("Invalid initiative source selection")
            return marker
    return None


def initiative_source_preflight(root, repo, generation, phase, previous, target, marker):
    authority = stable_authority()
    protected = False
    if marker:
        if (marker["target"] != target or marker["previous"] != previous
                or marker["kind"] not in {"forward", "rollback", "recovery"}):
            raise PermissionError("Stale initiative source selection")
        head, clean = authority._source_identity(repo)
        # A refused launch can recover with the prior clean tree still in place.
        if marker["kind"] != "recovery" or head != target:
            base, candidate = (previous, target) if marker["kind"] == "forward" else (target, previous)
            protected = authority.protected_transition(repo, base, candidate, initiative=True)
    authority.preflight_source(root, repo, generation, target=target, previous=previous,
                               protected=protected, boundary=None)
    if marker:
        if phase == "restoring" and marker["kind"] == "forward":
            authority.Authority(root).require_current(marker.get("authority_revision"))
        branch = authority._git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip().decode("utf-8")
        if (not clean or head not in (previous, target)
                or phase == "running" and head != target
                or phase == "restoring" and head == previous and marker["branch"] not in ("", branch)
                or head == target and marker["kind"] == "forward"
                and branch != initiative_branch(generation, target)):
            raise PermissionError("Initiative source checkout changed")


def initiative_branch(generation, target):
    return f"liflex/run-{generation}-{target[:8]}-initiative"


def seal(root,cfg):
    gui = Path(cfg["gui"])
    return fingerprint([manifest(Path(cfg["repo"]),prepared=True),
                        manifest(gui/"node_modules/electron/dist"),manifest(root/"venv")])


def verify_installation(root,cfg):
    if cfg.get("source"):
        launcher = Path(__file__).resolve()
        stable = launcher == root.resolve() / "launch.py"
        if not stable and Path(cfg["repo"]).resolve() != launcher.parents[1]:
            raise ValueError("Unexpected source checkout")
        return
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
        if cfg.get("source") and body.get("manual") and sha==body["commit"] and body["root"]==cfg["repo"]:
            return cfg["repo"],generation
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


def record_launch_failure(root):
    local = root.resolve() / "local"
    observed, control = local / "observations.sqlite3", local / "control.sqlite3"
    try:
        if any(not path.is_file() or path.resolve() != path for path in (observed, control)):
            return
        with closing(sqlite3.connect(observed.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            mode = db.execute("SELECT mode FROM settings WHERE id=1").fetchone()
        if mode not in [("local",), ("auto",)]:
            return
        with closing(sqlite3.connect(control.as_uri() + "?mode=rw", uri=True, timeout=1)) as db, db:
            version, = db.execute("SELECT bundle FROM active WHERE id=1").fetchone() or ("unknown",)
            db.execute("CREATE TABLE IF NOT EXISTS launcher_failures ("
                       "id TEXT PRIMARY KEY, version TEXT NOT NULL, recorded INTEGER NOT NULL)")
            db.execute("INSERT INTO launcher_failures VALUES (?,?,?)", (uuid4().hex, version, int(time.time())))
            db.execute("DELETE FROM launcher_failures WHERE rowid NOT IN ("
                       "SELECT rowid FROM launcher_failures ORDER BY rowid DESC LIMIT 128)")
    except (OSError, sqlite3.Error, ValueError):
        # Diagnostics must not prevent recovery even if local storage is unavailable.
        pass


def restore(root):
    with closing(sqlite3.connect(root/"local"/"control.sqlite3")) as db,db:
        db.execute("BEGIN IMMEDIATE")
        # Keep the exact failed checkout across crashes. previous must remain
        # empty after recovery so another startup failure cannot toggle versions.
        db.execute("CREATE TABLE IF NOT EXISTS recovery_source("
                   "generation INTEGER PRIMARY KEY, failed TEXT NOT NULL)")
        row = db.execute("SELECT generation,bundle,previous FROM active "
                         "WHERE phase='restoring' AND previous IS NOT NULL").fetchone()
        if row:
            generation, failed, previous = row
            if (root / "authority" / "decisions.sqlite3").exists():
                authority = stable_authority().Authority(root)
                if authority.launch_binding(generation):
                    authority.bind_recovery(generation)
            if initiative_marker(db, generation):
                recovery = dict(kind="recovery", previous=failed, target=previous, branch="",
                                card=None, digest=None)
                db.execute("INSERT INTO initiative_launch VALUES (?,?)",
                           (generation + 1, json.dumps(recovery)))
        db.execute("INSERT OR REPLACE INTO recovery_source SELECT generation+1,bundle "
                   "FROM active WHERE phase='restoring' AND previous IS NOT NULL")
        changed = db.execute("UPDATE active SET bundle=previous,previous=NULL,"
            "generation=generation+1 WHERE phase='restoring' AND previous IS NOT NULL")
        return bool(changed.rowcount)


def source_checkout(repo, previous, target, generation, *, initiative=False, verified=False):
    """Only switch the explicit source folder, after an owner decision and drain."""
    authority = stable_authority() if initiative or verified else None
    endings = authority._line_endings(repo) if verified else ()

    def git(*args):
        if authority is not None:
            return authority._git(repo, *endings, *args).decode("utf-8").strip()
        try:
            return subprocess.check_output(
                ["git","-c","core.hooksPath=NUL",*args],cwd=repo,stderr=subprocess.PIPE,
                timeout=60,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)
            ).decode("utf8").strip()
        except subprocess.SubprocessError as e:
            raise ValueError("Source checkout unavailable") from e
    current = git("rev-parse","HEAD")
    if current == target:
        return
    if current != previous or git("status","--porcelain"):
        raise ValueError("Source folder has changed. Preserve local edits.")
    branch = (initiative_branch(generation, target) if initiative
              else f"liflex/run-{generation}-{target[:8]}-{uuid4().hex[:6]}")
    git("switch","--no-overwrite-ignore","-c",branch,target)
    if git("rev-parse","HEAD") != target:
        raise ValueError("Source switch failed")


def _select_source(root, repo, generation, db, *, checkout, failed_manual=None):
    authority = stable_authority()
    head = authority.source_head(repo)
    tables = ({name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
              if db is not None else set())

    def known(commit):
        return ("initiative_commits" in tables and db.execute(
            "SELECT 1 FROM initiative_commits WHERE sha=?", (commit,)).fetchone() is not None)

    row = (db.execute("SELECT phase,previous,bundle,generation FROM active WHERE id=1").fetchone()
           if "active" in tables else None)
    if row is None:
        if known(head):
            raise PermissionError("Initiative source has no committed selection")
        initiative_source_preflight(root, repo, generation, "running", None, None, None)
        return

    phase, previous, target, active_generation = row
    if active_generation != generation:
        raise ValueError("Stale source generation")
    if phase not in ("running", "restoring"):
        raise PermissionError("Invalid source generation phase")
    recovery = None
    if phase == "restoring" and previous is None and "recovery_source" in tables:
        recovery = db.execute("SELECT failed FROM recovery_source WHERE generation=?", (generation,)).fetchone()
        if recovery:
            previous = recovery[0]
    marker = initiative_marker(db, generation)
    version = (db.execute("SELECT body FROM versions WHERE sha=?", (target,)).fetchone()
               if "versions" in tables else None)
    bundle = json.loads(version[0]) if version else {}
    manual = verified_recovery = False
    if not marker:
        leaving_known_head = checkout and phase == "restoring" and head == previous and head != target
        if (bundle.get("policy", {}).get("initiative") or known(target)
                or (known(head) and not leaving_known_head)):
            raise PermissionError("Initiative source has no committed selection")
        manual = (phase == "restoring" and not recovery and bundle.get("manual") is True
                  and bundle.get("root") == str(repo) and bundle.get("commit") == head == target)
        verified_recovery = (recovery is not None and checkout and head == previous and not known(previous)
                             and failed_manual == (generation, previous, target))
        if (phase == "restoring" and previous and previous != target and not manual
                and authority.protected_transition(repo, previous, target)):
            if not (recovery and (head == target or verified_recovery)
                    and authority._source_identity(repo) == (head, True)):
                raise PermissionError("Protected source has no stable activation binding")
    elif marker["kind"] == "forward" and (not bundle.get("digest") or marker.get("digest") != bundle["digest"]):
        raise PermissionError("Initiative bundle changed")
    elif marker["kind"] == "recovery" and phase == "running":
        previous = marker["previous"]

    initiative_source_preflight(root, repo, generation, phase, previous, target, marker)
    if phase != "restoring":
        return
    if checkout:
        source_checkout(repo, previous, target, generation, initiative=bool(marker),
                        verified=verified_recovery)
        if marker:
            initiative_source_preflight(root, repo, generation, phase, previous, target, marker)
        if verified_recovery and authority._source_identity(repo) != (target, True):
            raise PermissionError("Restored source has changed. Preserve local edits.")
    elif head != target:
        raise PermissionError("Source checkout has not reached the selected revision")
    if manual and previous and previous != target and not known(previous):
        return previous, target


def _source_selection(root, cfg, generation, *, checkout, failed_manual=None):
    repo = Path(cfg["repo"]).resolve()
    dbfile = root/"local"/"control.sqlite3"
    if dbfile.exists():
        with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            manual = _select_source(root, repo, generation, db, checkout=checkout,
                                    failed_manual=failed_manual)
    else:
        manual = _select_source(root, repo, generation, None, checkout=checkout)
    return str(repo), manual


def select_source(root, cfg, generation, *, checkout=True):
    return _source_selection(root, cfg, generation, checkout=checkout)[0]


def run_source(root, repo, generation, expected_head=None):
    """The fresh Python process checks the checkout again before putting it on sys.path."""
    import runpy
    import site

    cfg = settings(root)
    if not cfg.get("source") or select_source(root, cfg, generation, checkout=False) != repo:
        raise PermissionError("Source launch selection changed")
    if expected_head and stable_authority()._source_identity(Path(repo)) != (expected_head, True):
        raise PermissionError("Source changed before controller import")
    site.main()  # Source children start with -S, including before any .pth processing.
    sys.argv[:] = [sys.argv[0], str(root), str(generation)]
    sys.path.insert(0, repo)
    runpy.run_module("emrg.fork", run_name="__main__")


def supervise(root,cfg):
    try:
        with exclusive(root):
            if (root / "authority" / "decisions.sqlite3").exists():
                stable_authority().Authority(root).prepare()
            failures = 0
            # Only this supervisor observed the prior child and the failed handoff.
            departed = failed_manual = None
            while True:
                handoff, departed = departed, None
                recovery, failed_manual = failed_manual, None
                try:
                    verify_installation(root,cfg)
                except (ValueError,OSError):
                    record_launch_failure(root)
                    raise
                try:
                    repo,gen = selected(root,cfg)
                    manual = observed_head = None
                    if cfg.get('source'):
                        repo, manual = _source_selection(root, cfg, gen, checkout=True,
                                                         failed_manual=recovery)
                        try:
                            head, clean = stable_authority()._source_identity(Path(repo))
                            if clean:
                                observed_head = head
                        except OSError:
                            pass  # This launch cannot establish an ordinary protected recovery basis.
                except (ValueError,OSError) as exc:
                    if not isinstance(exc, PermissionError):
                        record_launch_failure(root)
                    if restore(root):
                        continue
                    raise
                cmd = [cfg["python"],"-I","-B"]
                if cfg.get("source"):
                    cmd.append("-S")
                cmd.extend(["-X","pycache_prefix="+str(root/uuid4().hex),"-c"])
                if cfg.get("source"):
                    cmd.extend(["import runpy,sys; from pathlib import Path; "
                                "runpy.run_path(sys.argv[1])['run_source'](Path(sys.argv[2]),sys.argv[3],int(sys.argv[5]),sys.argv[4])",
                                str(Path(__file__).resolve()), str(root), repo, observed_head or "", str(gen)])
                else:
                    cmd.extend(["import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
                                "runpy.run_module('emrg.fork',run_name='__main__')",repo,str(root),str(gen)])
                try:
                    rc = subprocess.call(cmd,cwd=root,env=dict(os.environ,EMRG_FORK_HOME=str(root/"local")))
                except OSError:
                    record_launch_failure(root)
                    try:
                        if restore(root):
                            continue
                    except (sqlite3.Error, OSError):
                        pass
                    return 2
                if rc == 42:
                    if observed_head:
                        try:
                            running = stable_authority()._git(Path(repo), "rev-parse", "--verify", "--quiet",
                                                             "refs/emrg/running", allow_missing=True)
                        except OSError:
                            running = b""
                        if running.strip() == observed_head.encode("ascii"):
                            departed = (gen, observed_head)
                    continue
                if not rc:
                    return 0
                record_launch_failure(root)
                failures += 1
                if failures > 3:
                    return rc
                try:
                    if restore(root) and manual:
                        previous, target = manual
                        if observed_head == target and handoff == (gen - 1, previous):
                            failed_manual = (gen + 1, target, previous)
                except (sqlite3.Error, OSError):
                    return rc
                time.sleep(.4)
    except OSError:
        return 2


def ensure(root,cfg):
    try:
        return request(root,{"op":"ping"})
    except (OSError, EOFError):
        launcher = cfg.get("launcher",str(root/"launch.py"))
        subprocess.Popen([cfg["python"],"-I","-B","-S",launcher,"serve",str(root)],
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
                    if data.get("op") not in ("snapshot","badge","ping"):
                        break
                    time.sleep(.2)
            except (OSError,EOFError):
                reply = {"status":"reconnecting"}
            print(json.dumps(reply),flush=True)
        return 0
    ensure(root,cfg)
    verify_installation(root,cfg)
    source_repo = None
    if cfg.get("source") and client in ("gui", "cli"):
        _, generation = selected(root, cfg)
        source_repo = select_source(root, cfg, generation, checkout=False)
    if client == "gui":
        gui = Path(cfg["gui"]).resolve()
        if source_repo is not None and gui != Path(source_repo)/"emrg"/"gui":
            raise PermissionError("Desktop path differs from selected source")
        env = {k:v for k,v in os.environ.items()
               if k not in ("NODE_OPTIONS","ELECTRON_RUN_AS_NODE","NODE_PATH")}
        subprocess.Popen([str(gui/"node_modules/electron/dist/electron.exe"),
                          str(gui/"fork-main.js"),str(root)],cwd=gui,env=env)
        return 0
    if client == "cli":
        sys.path.insert(0,source_repo or cfg["repo"])
        from emrg.fork.client import cli
        return cli(lambda data:request(root,data))
    raise ValueError("Unknown client")


if __name__ == "__main__":
    root = Path(sys.argv[2]).resolve() if len(sys.argv)>2 else Path(__file__).resolve().parent
    mode = sys.argv[1] if len(sys.argv)>1 else "gui"
    try:
        sys.exit(launch(root,mode))
    except Exception as error:
        if mode=="gui" and os.name=="nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(error),"EMRG Liflex",16)
        raise
