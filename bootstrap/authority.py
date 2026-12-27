"""Owner decisions and source bindings held by the stable Windows launcher."""

import ast
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
import ctypes as c
from hashlib import sha256
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
import tokenize


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TICKET = re.compile(r"[A-Za-z0-9_-]{43}")
_TTL = 300
_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS stopped (id INTEGER PRIMARY KEY CHECK(id=1));
CREATE TABLE IF NOT EXISTS stop_revision (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision>=0)
);
INSERT OR IGNORE INTO stop_revision SELECT 1, EXISTS(SELECT 1 FROM stopped);
CREATE TRIGGER IF NOT EXISTS record_stop AFTER INSERT ON stopped
BEGIN
    UPDATE stop_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY CHECK(id=1), seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS decision (
    rid TEXT PRIMARY KEY, seal TEXT NOT NULL, generation INTEGER NOT NULL,
    state TEXT NOT NULL, since REAL, expires REAL, ticket TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS binding (
    generation INTEGER PRIMARY KEY, repo TEXT NOT NULL,
    base TEXT NOT NULL, target TEXT NOT NULL, kind TEXT NOT NULL
);
"""


def _plain(path, *, missing=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing:
            return
        raise
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if path.is_symlink() or reparse or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
        raise PermissionError("Linked authority path")


def _scope(seal, generation, rid=None):
    if (type(generation) is not int or not 1 <= generation < 2**63 - 1
            or (rid is not None and (not isinstance(rid, str) or not _ID.fullmatch(rid)))
            or not isinstance(seal, dict)
            or seal.get("kind") not in ("candidate", "rollback", "protection", "bootstrap")
            or any(not isinstance(seal.get(k), str) or not _COMMIT.fullmatch(seal[k])
                   for k in ("base", "target"))
            or seal["base"] == seal["target"] or len(seal["base"]) != len(seal["target"])
            or not isinstance(seal.get("repo"), str) or not seal["repo"]
            or not Path(seal["repo"]).is_absolute()):
        raise ValueError("Invalid authority scope")
    body = json.dumps(seal, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(body) > 8192:
        raise ValueError("Authority scope is too large")
    return body


def _git(repo, *args, allow_missing=False, data=None):
    # Never refresh the index, run a worktree fsmonitor hook, or use an inherited
    # Git directory/config override. The stable process supplies the executable.
    search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute()
                             and not Path(p).resolve().is_relative_to(repo))
    executable = shutil.which("git.exe" if os.name == "nt" else "git", path=search)
    if not executable or Path(executable).resolve().is_relative_to(repo):
        raise PermissionError("Trusted Git executable unavailable")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            [executable, "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.untrackedCache=false", "-c", "core.hooksPath=" + os.devnull, *args],
            cwd=repo, env=env, input=data, capture_output=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("Source identity unavailable") from exc
    if result.returncode and not (allow_missing and result.returncode == 1):
        raise PermissionError("Source identity unavailable")
    return result.stdout


def _line_endings(repo):
    # Consult the installed Git's system defaults as data. Use ordinary local
    # config precedence and pass only built-in conversion options to Git.
    keys = r"^core\.(autocrlf|eol)$"
    values = _git(repo, "config", "--system", "--no-includes", "--null",
                  "--type=bool-or-str", "--get-regexp", keys, allow_missing=True)
    if not values:
        return []
    allowed = {b"core.autocrlf": {b"true", b"false", b"input"},
               b"core.eol": {b"lf", b"crlf", b"native"}}
    system = {}
    for entry in values.split(b"\0")[:-1]:
        name, _, value = entry.partition(b"\n")
        system[name] = value.lower()
    local = _git(repo, "config", "--null", "--name-only", "--get-regexp", keys,
                 allow_missing=True).split(b"\0")
    opts = []
    for name, value in system.items():
        if name not in local and value in allowed[name]:
            opts.extend(("-c", f"{name.decode()}={value.decode()}"))
    return opts


def _source_identity(repo):
    head = source_head(repo)
    if _git(repo, "config", "--name-only", "--get-regexp", r"^filter\.", allow_missing=True):
        raise PermissionError("Unsupported source repository configuration")
    files = _git(repo, "ls-files", "-v", "-z").split(b"\0")
    if any(entry[:1].islower() or entry.startswith(b"S ") for entry in files):
        raise PermissionError("Source index hides tracked changes")
    entries = _git(repo, "ls-files", "--stage", "-z").split(b"\0")[:-1]
    tracked = {}
    for entry in entries:
        metadata, name = entry.split(b"\t", 1)
        mode, digest, stage = metadata.split()
        if mode not in (b"100644", b"100755") or stage != b"0" or b"\n" in name:
            raise PermissionError("Unsupported tracked source entry")
        tracked[name] = digest
    endings = _line_endings(repo)
    if _git(repo, *endings, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none"):
        return head, False
    for name in tracked:
        path = repo / os.fsdecode(name)
        if path.resolve() != path:
            raise PermissionError("Linked source entry")
        _plain(path)
    # Status can trust a stale index stat cache. Rehash every tracked worktree
    # file with Git's built-in conversion rules before accepting the identity.
    hashes = _git(repo, *endings, "hash-object", "--stdin-paths", data=b"".join(n + b"\n" for n in tracked))
    return head, hashes.splitlines() == list(tracked.values())


def source_head(repo):
    top, _, raw_head = _git(repo, "rev-parse", "--show-toplevel", "--verify", "HEAD^{commit}").rstrip().rpartition(b"\n")
    head = raw_head.decode("ascii")
    if not top or Path(os.fsdecode(top.rstrip(b"\r"))).resolve() != repo or not _COMMIT.fullmatch(head):
        raise PermissionError("Source HEAD unavailable")
    return head


def _changed_paths(repo, base, target):
    names = _git(repo, "diff", "--name-only", "--no-renames", "--no-ext-diff", "--ignore-submodules=none",
                 "-z", base, target, "--")
    return [os.fsdecode(name) for name in names.split(b"\0") if name]


_INSTALL_DIRS = {"bootstrap", "scripts", "packaging"}
_PROTECTED_DIRS = _INSTALL_DIRS | {"emrg", "modules", "tests"}
_PASSIVE = {".md", ".rst"}
_OWNER_SOURCE = {".py", ".js", ".jsx", ".ts", ".tsx", ".css"}
_NOTES = "emrg/fork/notes.py"
_RU_DICT = "emrg/gui/renderer/src/lib/i18n-ru.ts"
_THEME_LABELS = {"settings.theme", "settings.themeLight", "settings.themeDark", "settings.themeSystem"}
_RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$"} | {
    prefix + digit for prefix in ("com", "lpt") for digit in "123456789¹²³"
}


def _path_parts(path):
    parts = path.casefold().split("/")
    if any(not part or part[:1] == "." or part.rstrip(" .") != part or part.split(".", 1)[0] in _RESERVED
           or any(c in '~\\:<>"|?*' or ord(c) < 32 for c in part) for part in parts):
        return ()
    return parts


def _protected_path(path, *, existing_owner_source=False):
    parts = _path_parts(path)
    if (not parts or parts[0] in _PROTECTED_DIRS
            or parts[-1] in {"agent.md", "agents.md", "setup.py", "conftest.py", "sitecustomize.py", "usercustomize.py"}):
        return True
    suffix = Path(parts[-1]).suffix
    return suffix not in _PASSIVE and not (existing_owner_source and suffix in _OWNER_SOURCE)


def protection_paths(paths):
    """Classify path names without granting content-dependent exceptions."""
    return any(map(_protected_path, paths))


def _reconcile_method(source):
    classes = [node for node in ast.parse(source).body
               if isinstance(node, ast.ClassDef) and node.name == "Notes"]
    if len(classes) != 1:
        raise ValueError("Missing unique Notes class")
    methods = [node for node in classes[0].body
               if isinstance(node, ast.FunctionDef) and node.name == "_reconcile"]
    if len(methods) != 1 or methods[0].decorator_list:
        raise ValueError("Missing undecorated Notes reconciliation method")
    method = methods[0]
    lines = source.split("\n")
    return method, (lines[:method.lineno - 1], lines[method.end_lineno:])


_RECEIPT_STATES = {"open", "clarify", "deferred", "prioritized", "cancelled", "forbidden",
                   "pending", "deleted", "missing"}
_RECEIPT_LITERALS = _RECEIPT_STATES | {
    "note_id", "state", "version", "project", "source", "text", "sid", "message", "fingerprint", "token",
    "put", "SELECT * FROM queue.notes WHERE id = ?", "UPDATE receipts SET state = ? WHERE token = ?",
}
_ATOMIC = (ast.Call, ast.Attribute, ast.Subscript)
_RECONCILE_NODES = (
    ast.If, ast.Return, ast.Assign, ast.Expr, ast.Pass, ast.IfExp, ast.BoolOp, ast.And, ast.Or,
    ast.UnaryOp, ast.Not, ast.Compare, ast.Eq, ast.NotEq, ast.Is, ast.IsNot, ast.In, ast.NotIn,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.Tuple, ast.Starred, *_ATOMIC,
)


def _receipt_effects(nodes):
    return Counter(ast.dump(node) for node in nodes if isinstance(node, ast.Expr) or (
        isinstance(node, ast.Assign) and not (len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "resolved")))


def _ordinary_notes_repair(repo, base, target):
    """Check Git blobs with the installed policy, without importing either revision."""
    try:
        old, new = [_git(repo, "show", f"{commit}:{_NOTES}").decode("utf-8")
                    for commit in (base, target)]
        before, old_context = _reconcile_method(old)
        after, new_context = _reconcile_method(new)
        if (old_context != new_context or ast.dump(before.args) != ast.dump(after.args)
                or ast.dump(before.returns or ast.Constant(None)) != ast.dump(after.returns or ast.Constant(None))
                or getattr(after, "type_params", ())):
            return False
        for source, method in ((old, before), (new, after)):
            snippet = "\n".join(source.split("\n")[method.lineno - 1:method.end_lineno])
            if (len(snippet.encode()) > 4000 or any(token.type == tokenize.COMMENT
                    for token in tokenize.generate_tokens(StringIO(snippet).readline))):
                return False
        compile(new.encode(), _NOTES, "exec")
        original_nodes, candidate_nodes = ([node for stmt in method.body for node in ast.walk(stmt)]
                                           for method in (before, after))
        atoms = {ast.dump(node) for node in original_nodes if isinstance(node, _ATOMIC)}
        names = {node.id for node in original_nodes if isinstance(node, ast.Name)}
        literals = {ast.dump(ast.Constant(value)) for value in (None, 1, True, False, *_RECEIPT_LITERALS)}
        if any(isinstance(node, ast.Constant) and ast.dump(node) not in literals for node in original_nodes):
            return False
        if any(not isinstance(node, _RECONCILE_NODES)
               or (isinstance(node, _ATOMIC) and ast.dump(node) not in atoms)
               or (isinstance(node, ast.Name) and node.id not in names)
               or (isinstance(node, ast.Constant) and ast.dump(node) not in literals)
               for node in candidate_nodes):
            return False
        old_calls, new_calls = (Counter(ast.dump(node) for node in nodes if isinstance(node, ast.Call))
                                for nodes in (original_nodes, candidate_nodes))
        return not (new_calls - old_calls) and _receipt_effects(original_nodes) == _receipt_effects(candidate_nodes)
    except (OSError, ValueError, SyntaxError, RecursionError, tokenize.TokenError):
        return False


def _theme_labels_only(repo, base, target):
    dictionaries = []
    try:
        for commit in (base, target):
            source = _git(repo, "show", f"{commit}:{_RU_DICT}").decode("utf-8")
            match = re.fullmatch(r"\s*export const RU_DICT: Record<string, string> = \{(.*)\};\s*", source, re.S)
            if not match:
                return False
            pairs = json.loads("{" + match[1].rstrip().removesuffix(",") + "}", object_pairs_hook=list)
            entries = dict(pairs)
            if len(entries) != len(pairs) or any(not isinstance(value, str) for value in entries.values()):
                return False
            dictionaries.append(entries)
    except (OSError, ValueError, RecursionError):
        return False
    before, after = dictionaries
    return before.keys() == after.keys() and all(
        value == before[key] or key in _THEME_LABELS and re.fullmatch(r"[А-Яа-яЁёA-Za-z0-9 .()–-]{1,80}", value)
        for key, value in after.items()
    )


def protected_transition(repo, base, target, *, initiative=False):
    """Classify the full tree change. Disabling rename detection checks both paths."""
    if not all(isinstance(sha, str) and _COMMIT.fullmatch(sha) for sha in (base, target)):
        raise ValueError("Expected exact source commits")
    repo = Path(repo).resolve()
    entries = iter(_git(repo, "diff", "--raw", "--no-renames", "--no-ext-diff", "--ignore-submodules=none",
                        "-z", base, target, "--").split(b"\0")[:-1])
    changes = [(os.fsdecode(name), header[1:].split()[:2]) for header, name in zip(entries, entries, strict=True)]
    if initiative and changes == [(_NOTES, [b"100644", b"100644"])]:
        return not _ordinary_notes_repair(repo, base, target)
    for path, (old_mode, new_mode) in changes:
        if not initiative and path == _RU_DICT and old_mode == new_mode == b"100644":
            if _theme_labels_only(repo, base, target):
                continue
        if ({old_mode, new_mode} - {b"100644", b"000000"}
                or _protected_path(path, existing_owner_source=not initiative and old_mode == new_mode == b"100644")):
            return True
    return False


def _allow_activation(seal):
    if seal["kind"] in ("protection", "bootstrap"):
        raise PermissionError("Protection updates require a separate installation")
    paths = _changed_paths(Path(seal["repo"]).resolve(), seal["base"], seal["target"])
    if not paths or any(not (parts := _path_parts(path)) or parts[0] in _INSTALL_DIRS
                        or parts[:2] == ["emrg", "sandbox"] for path in paths):
        raise PermissionError("Protection updates require a separate installation")


class Authority:
    def __init__(self, root, *, boundary=None, clock=time.time):
        self.root = Path(root).absolute()
        self.directory = self.root / "authority"
        self.database = self.directory / "decisions.sqlite3"
        self._boundary = boundary
        self._clock = clock

    def _qualified(self, *, recovery=False):
        return (isinstance(self._boundary, WindowsBoundary)
                and self._boundary.verify(self.root, recovery=recovery))

    def _layout(self):
        _plain(self.root)
        if self.root.resolve() != self.root:
            raise PermissionError("Unexpected authority root")
        _plain(self.directory, missing=True)
        for suffix in ("", "-journal", "-wal", "-shm"):
            _plain(self.database.with_name(self.database.name + suffix), missing=True)

    @contextmanager
    def _write(self):
        _require_owner(self.root)
        self._layout()
        self.directory.mkdir(exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript(_SCHEMA)
            yield db

    @contextmanager
    def _read(self):
        self._layout()
        if not self.database.exists():
            yield None
            return
        _require_owner(self.root)
        with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            yield db

    def stage(self, seal, generation, rid):
        body = _scope(seal, generation, rid)
        if rid is None:
            raise ValueError("Request ID required")
        with self._write() as db:
            if db.execute("SELECT 1 FROM stopped").fetchone():
                raise PermissionError("Independent authority is stopped")
            db.execute("INSERT OR IGNORE INTO decision VALUES (?,?,?,'pending',NULL,NULL,NULL)",
                       (rid, body, generation))
            if db.execute("SELECT seal,generation FROM decision WHERE rid=?", (rid,)).fetchone() != (
                    body, generation):
                raise ValueError("Request ID already has a different scope")

    def pending(self, rid=None):
        _require_owner(self.root)
        with self._read() as db:
            if db is None:
                return []
            rows = db.execute("SELECT rid,seal,generation FROM decision WHERE state='pending' "
                              "AND (? IS NULL OR rid=?) ORDER BY rowid", (rid, rid))
            return [dict(rid=key, seal=json.loads(body), generation=gen) for key, body, gen in rows]

    def _confirm(self, proposal):
        body = _scope(proposal["seal"], proposal["generation"], proposal["rid"])
        with self._write() as db:
            now = self._now(db)
            if now is None or db.execute("SELECT 1 FROM stopped").fetchone():
                return False
            return db.execute(
                "UPDATE decision SET state='confirmed',since=?,expires=? WHERE rid=? AND seal=? "
                "AND generation=? AND state='pending'",
                (now, now + _TTL, proposal["rid"], body, proposal["generation"]),
            ).rowcount == 1

    def _now(self, db):
        value = self._clock()
        if not math.isfinite(value) or value < 0:
            raise PermissionError("Authority clock unavailable")
        prior = db.execute("SELECT seen FROM clock WHERE id=1").fetchone()
        if prior and value < prior[0]:
            db.execute("UPDATE decision SET state='revoked',ticket=NULL "
                       "WHERE state IN ('confirmed','issued')")
            return None
        db.execute("INSERT OR REPLACE INTO clock VALUES(1,?)", (value,))
        db.execute("UPDATE decision SET state='expired',ticket=NULL WHERE expires<=? "
                   "AND state IN ('confirmed','issued')", (value,))
        return value

    def authorize(self, seal, generation, rid):
        body = _scope(seal, generation, rid)
        with self._write() as db:
            if not self._qualified():
                raise PermissionError("Independent OS boundary unavailable")
            _allow_activation(seal)
            token = token_urlsafe(32)
            now = self._now(db)
            issued = now is not None and not db.execute("SELECT 1 FROM stopped").fetchone() and db.execute(
                "UPDATE decision SET state='issued',ticket=? WHERE rid=? AND seal=? AND generation=? "
                "AND state='confirmed' AND since<=? AND expires>?",
                (sha256(token.encode()).hexdigest(), rid, body, generation, now, now),
            ).rowcount
        if not issued:
            raise PermissionError("Current owner confirmation required")
        return token

    def _use(self, db, ticket, seal, generation):
        body = _scope(seal, generation)
        if (not isinstance(ticket, str) or not _TICKET.fullmatch(ticket)
                or db.execute("SELECT 1 FROM stopped").fetchone() or not self._qualified()):
            return False
        now = self._now(db)
        if now is None:
            return False
        return db.execute(
            "UPDATE decision SET state='spent',ticket=NULL WHERE ticket=? AND seal=? AND generation=? "
            "AND state='issued' AND since<=? AND expires>?",
            (sha256(ticket.encode()).hexdigest(), body, generation, now, now),
        ).rowcount == 1

    def consume(self, ticket, seal, generation):
        with self._write() as db:
            return self._use(db, ticket, seal, generation)

    def stop(self):
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO stopped VALUES (1)")
            db.execute("UPDATE decision SET state='revoked',ticket=NULL "
                       "WHERE state IN ('pending','confirmed','issued')")

    def resume(self):
        with self._write() as db:
            if db.execute("DELETE FROM stopped WHERE id=1").rowcount:
                # Old stores could stage a request while stopped.
                db.execute("UPDATE decision SET state='revoked',ticket=NULL "
                           "WHERE state IN ('pending','confirmed','issued')")

    def stopped(self):
        return self.status()[1]

    @staticmethod
    def _status(db):
        stopped = bool(db.execute("SELECT 1 FROM stopped").fetchone())
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stop_revision'").fetchone():
            return int(stopped), stopped  # Migration seeds an existing pause as revision 1.
        row = db.execute("SELECT revision FROM stop_revision WHERE id=1").fetchone()
        if row is None or type(row[0]) is not int or row[0] < int(stopped):
            raise ValueError("Invalid independent Stop revision")
        return row[0], stopped

    def status(self):
        """Return the durable Stop revision and current pause from one snapshot."""
        with self._read() as db:
            if db is None:
                return 0, False
            db.execute("BEGIN")
            return self._status(db)

    def prepare(self):
        """Install the revision trigger before a legacy owner client can write."""
        with self._write():
            pass

    def require_current(self, revision):
        if type(revision) is not int or self.status() != (revision, False):
            raise PermissionError("Independent Stop revoked initiative startup")

    @contextmanager
    def activate(self, revision):
        # Serialize admission to the new generation with the independent Stop client.
        with self._write() as db:
            if type(revision) is not int or self._status(db) != (revision, False):
                raise PermissionError("Independent Stop revoked initiative startup")
            yield

    def commit_activation(self, seal, expected, ticket):
        _scope(seal, expected)
        error = None
        with self._write() as db:
            if not self._use(db, ticket, seal, expected):
                error = PermissionError("Activation ticket unavailable")
            else:
                try:
                    _allow_activation(seal)
                    repo = Path(seal["repo"]).resolve()
                    if _source_identity(repo) != (seal["base"], True):
                        raise PermissionError("Source no longer matches the clean base")
                    if db.execute("SELECT 1 FROM binding WHERE generation>=?", (expected + 1,)).fetchone():
                        raise PermissionError("Stale activation generation")
                    db.execute("INSERT INTO binding VALUES (?,?,?,?,?)",
                               (expected + 1, str(repo), seal["base"], seal["target"], seal["kind"]))
                except (OSError, ValueError) as exc:
                    error = exc
        if error:
            raise error
        return expected + 1

    def launch_binding(self, generation):
        with self._read() as db:
            return None if db is None else db.execute(
                "SELECT repo,base,target,kind FROM binding WHERE generation=?", (generation,)
            ).fetchone()

    def bind_recovery(self, failed_generation):
        with self._write() as db:
            if not self._qualified(recovery=True):
                raise PermissionError("Independent OS boundary unavailable")
            row = db.execute("SELECT repo,base,target,kind FROM binding WHERE generation=?",
                             (failed_generation,)).fetchone()
            if row is None or row[3] == "recovery":
                raise PermissionError("No recoverable activation binding")
            repo, base, target, _ = row
            recovery = (failed_generation + 1, repo, target, base, "recovery")
            db.execute("INSERT OR IGNORE INTO binding VALUES (?,?,?,?,?)", recovery)
            if db.execute("SELECT * FROM binding WHERE generation=?", recovery[:1]).fetchone() != recovery:
                raise PermissionError("Conflicting recovery binding")
        return failed_generation + 1


def preflight_source(root, repo, generation, *, target=None, previous=None, protected=False, boundary=None):
    """Check the stable binding before any protected checkout or code import."""
    authority = Authority(root, boundary=boundary)
    binding = authority.launch_binding(generation)
    if binding is None:
        if protected:
            raise PermissionError("Protected source has no stable activation binding")
        return
    if not authority._qualified(recovery=binding[3] == "recovery"):
        raise PermissionError("Independent OS boundary unavailable")
    repo = Path(repo).resolve()
    bound_repo, base, commit, _ = binding
    if repo != Path(bound_repo) or (previous, target) != (base, commit):
        raise PermissionError("Source transition does not match the stable binding")
    head, clean = _source_identity(repo)
    if head not in (base, commit) or not clean:
        raise PermissionError("Protected source has changed. Preserve local edits.")


_P = c.c_void_p
_D = c.c_uint32
_W = c.c_wchar_p


def _win(dll, name, result, *args):
    api = getattr(c.WinDLL(dll, use_last_error=True), name)
    api.argtypes, api.restype = args, result
    return api


def _checked(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value


def _close(handle):
    _win("kernel32", "CloseHandle", _D, _P)(handle)


@contextmanager
def _process_token(process, rights):
    token = _P()
    _checked(_win("advapi32", "OpenProcessToken", _D, _P, _D, _P)(process, rights, c.byref(token)))
    try:
        yield token
    finally:
        _close(token)


def _token_info(token, number):
    query = _win("advapi32", "GetTokenInformation", _D, _P, _D, _P, _D, _P)
    size = _D()
    query(token, number, None, 0, c.byref(size))
    _checked(size.value)
    buffer = c.create_string_buffer(size.value)
    _checked(query(token, number, buffer, size, c.byref(size)))
    return buffer


def _token_int(token, number):
    return _D.from_buffer(_token_info(token, number)).value


def _require_owner(root):
    """Use the effective Windows caller and the installed directory's owner SID."""
    if os.name != "nt":
        raise PermissionError("Windows owner identity unavailable")
    _plain(root)
    thread = _win("kernel32", "GetCurrentThread", _P)()
    impersonated = _P()
    if _win("advapi32", "OpenThreadToken", _D, _P, _D, _D, _P)(thread, 8, 1, c.byref(impersonated)):
        _close(impersonated)
        raise PermissionError("Owner operation cannot use an impersonated caller")
    if c.get_last_error() != 1008:  # ERROR_NO_TOKEN
        raise c.WinError(c.get_last_error())
    process = _win("kernel32", "GetCurrentProcess", _P)()
    with _process_token(process, 8) as token:
        active = _win("kernel32", "WTSGetActiveConsoleSessionId", _D)()
        if (_token_int(token, 29) or _win("advapi32", "IsTokenRestricted", _D, _P)(token)
                or active in (0, 0xFFFFFFFF) or _token_int(token, 12) != active):
            raise PermissionError("Independent local owner session required")
        user = _token_info(token, 1)
        sid = c.cast(user, c.POINTER(_P))[0]
        owner, descriptor = _P(), _P()
        get_security = _win("advapi32", "GetNamedSecurityInfoW", _D, _W, _D, _D,
                            _P, _P, _P, _P, _P)
        error = get_security(str(root), 1, 1, c.byref(owner), None, None, None, c.byref(descriptor))
        if error:
            raise c.WinError(error)
        try:
            if not owner or not _win("advapi32", "EqualSid", _D, _P, _P)(owner, sid):
                raise PermissionError("Caller does not own this installation")
        finally:
            _win("kernel32", "LocalFree", _P, _P)(descriptor)
    _plain(root / "install.json")
    with (root / "install.json").open(encoding="utf8") as content:
        if json.load(content).get("format") != 1:
            raise PermissionError("Unknown owner installation")


class WindowsBoundary:
    """Check real file-open denials under the stable launcher's isolated child token."""

    def __init__(self, process_id, recovery):
        if os.name != "nt" or type(process_id) is not int or process_id <= 0:
            raise PermissionError("Windows AppContainer unavailable")
        self.recovery = Path(recovery).absolute()
        self._token = _P()
        self._process = _checked(_win("kernel32", "OpenProcess", _P, _D, _D, _D)(
            0x101000, 0, process_id))  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        try:
            _checked(_win("advapi32", "OpenProcessToken", _D, _P, _D, _P)(
                self._process, 10, c.byref(self._token)))
        except OSError:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self._token:
            _close(self._token)
            self._token = _P()
        if self._process:
            _close(self._process)
            self._process = None

    def verify(self, root, *, recovery=False):
        if not self._process:
            return False
        status = _win("kernel32", "WaitForSingleObject", _D, _P, _D)(self._process, 0)
        if status != 258 and not (recovery and status == 0):
            return False
        protected = (root / "authority/decisions.sqlite3", root / "control.key",
                     root / "install.json", root / "launch.py", root / "authority.py",
                     root / "owner_client.py", self.recovery, Path(sys.executable),
                     Path(sys.base_prefix) / "Lib")
        rights = (1, 2, 4, 0x10000, 0x40000, 0x80000)  # data, DELETE, WRITE_DAC, WRITE_OWNER
        try:
            for path in protected:
                _plain(path)
            directories = {path.parent for path in protected} | {root.parent}
            directories.update(path for path in protected if path.is_dir())
            with ExitStack() as stack:
                if not _token_int(self._token, 29) or _token_int(self._token, 30):
                    return False
                duplicate = _P()
                _checked(_win("advapi32", "DuplicateToken", _D, _P, _D, _P)(self._token, 2, c.byref(duplicate)))
                stack.callback(_close, duplicate)
                _checked(_win("advapi32", "ImpersonateLoggedOnUser", _D, _P)(duplicate))
                stack.callback(self._revert)
                return (all(self._denied(path, access) for path in protected for access in rights)
                        and all(self._denied(path, access) for path in directories
                                for access in (2, 4, 0x40, *rights[3:])))
        except OSError:
            return False

    @staticmethod
    def _revert():
        if not _win("advapi32", "RevertToSelf", _D)():
            os._exit(2)  # Continuing under the child identity would be unsafe.

    @staticmethod
    def _denied(path, access):
        open_file = _win("kernel32", "CreateFileW", _P, _W, _D, _D, _P, _D, _D, _P)
        handle = open_file(str(path), access, 7, None, 3, 0x02200000, None)
        if handle == _P(-1).value:
            return c.get_last_error() == 5  # ERROR_ACCESS_DENIED
        _close(handle)
        return False
