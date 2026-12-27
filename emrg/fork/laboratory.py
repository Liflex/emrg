"""Controller-owned source snapshots and disposable initiative trials."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path, PureWindowsPath
import math
import ntpath
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
from threading import Lock
import zipfile

from emrg.sandbox.contract import SandboxUnavailableError

from .bundles import fingerprint
from .cards import RESOLVED
from .council import permits
from .execution import run_isolated
from .precedents import classify
from .trees import commit_id


_FILE_LIMIT = 1024 * 1024
_SOURCE_LIMIT = 16 * _FILE_LIMIT
_RUN_LIMIT = 120
_ERRORS = (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError)
_ACTION_KEYS = {
    "open": {"op"}, "changes": {"op"}, "read": {"op", "path"}, "run": {"op", "name"},
    "create": {"op", "path", "text"}, "replace": {"op", "path", "old", "new"},
    "delete": {"op", "path", "old"}, "move": {"op", "path", "to", "old"},
}
_WINDOWS_RESERVED = getattr(ntpath, "isreserved", lambda part: PureWindowsPath(part).is_reserved())


class _Blocked(ValueError):
    pass


def _blocked(reason):
    return {"status": "blocked", "reason": str(reason)}


def _path(name):
    if not isinstance(name, str) or any(
        not part or part.startswith(".") or part.endswith((".", " "))
        or part.casefold() in {"__pycache__", "node_modules"}
        or _WINDOWS_RESERVED(part)
        or re.search(r'[\x00-\x1f<>:"\\|?*]', part)
        for part in name.split("/")
    ):
        raise _Blocked("invalid_path")
    return name


def _policy_path(name):
    # Historical Git decisions can cover names the laboratory can never export.
    if not isinstance(name, str) or "\0" in name or any(part in ("", ".", "..") for part in name.split("/")):
        raise _Blocked("invalid_policy_path")
    return name.casefold()


def _editable(name):
    parts = name.casefold().split("/")
    leaf = parts[-1]
    return ("tests" not in parts
            and not leaf.startswith("test_") and not leaf.endswith(("_test.py", ".lock"))
            and leaf not in {"conftest.py", "pyproject.toml", "package.json", "setup.py", "setup.cfg"})


def _text(value):
    if not isinstance(value, str) or "\0" in value or len(value.encode("utf-8")) > _FILE_LIMIT:
        raise _Blocked("invalid_text")
    return value


def _time_limit(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= _RUN_LIMIT:
        raise _Blocked("invalid_timeout")
    return value


def card_policy(cards):
    """Use current owner decisions, including omissions from already applied imports."""
    blocked = set()
    for card in cards:
        state = card["state"]
        if card["source"] == "upstream" and state in RESOLVED:
            blocked.update(card.get("excluded", ()))
            if state != "applied":
                blocked.update(card["paths"])
        elif state in {"rejected", "rolled_back"}:
            blocked.update(card["paths"])
    return {"excluded": sorted(blocked), "rejected": []}


def _lines(change):
    before = change["old"].splitlines()
    after = change["new"].splitlines()
    for operation, first, last, start, end in SequenceMatcher(None, before, after).get_opcodes():
        if operation != "equal":
            yield before[first:last], after[start:end]


def _reintroduces(changes, rejected):
    for patch in rejected:
        path = _policy_path(patch["path"])
        _text(patch["old"])
        _text(patch["new"])
        for removed, added in _lines(patch):
            snippet = "\n".join(added)
            for change in changes:
                before = "\n".join(change["old"].splitlines())
                after = "\n".join(change["new"].splitlines())
                if snippet.strip() and after.count(snippet) > before.count(snippet):
                    return True
                if change["path"].casefold() == path and (removed, added) in _lines(change):
                    return True
    return False


@dataclass(frozen=True)
class _File:
    mode: str
    text: str


@dataclass
class _Session:
    lease: tuple
    base: str
    plan: str
    goal: dict
    editable: set[str]
    original: dict[str, _File]
    policy: Callable[[], dict]
    research: bool
    checks: dict
    seconds: float
    files: dict[str, _File] | None = None
    tested: set[str] = field(default_factory=set)
    sealed: dict[str, dict] = field(default_factory=dict)

    def changes(self, files):
        result = []
        for name in sorted(self.original.keys() | files.keys()):
            old, new = self.original.get(name), files.get(name)
            if old != new:
                operation = "create" if old is None else "delete" if new is None else "replace"
                result.append({"path": name, "old": old.text if old else "", "new": new.text if new else "",
                               "operation": operation})
        return result

    def revision(self, files):
        changes = self.changes(files)
        if not changes:
            return self.base
        return fingerprint([self.base, self.plan, changes, {name: file.mode for name, file in files.items()}])


def _export(folder, files):
    folder.mkdir()
    for name, file in files.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(file.text.encode("utf-8"))


def _python_runtime(source, target):
    target.mkdir()
    for binary in [source / "python.exe", *source.glob("*.dll"),
                   *source.glob("DLLs/*.dll"), *source.glob("DLLs/*.pyd")]:
        shutil.copyfile(binary, target / binary.name)
    executable = target / "python.exe"
    dll = next((p for p in target.glob("python*.dll") if re.fullmatch(r"python3\d+t?\.dll", p.name)), None)
    if dll is None or not (source / "Lib/encodings/__init__.py").is_file():
        raise _Blocked("evaluator_runtime_unavailable")
    library = dll.stem + ".zip"
    (target / (dll.stem + "._pth")).write_text(f"{library}\n.\n", encoding="ascii")
    stdlib = source / "Lib"
    with zipfile.ZipFile(target / library, "w") as archive:
        for directory in stdlib.iterdir():
            if directory.name in {"site-packages", "test", "tkinter", "idlelib", "ensurepip", "__pycache__"}:
                continue
            files = directory.rglob("*.py") if directory.is_dir() else [directory]
            for file in files:
                if file.suffix == ".py":
                    archive.write(file, file.relative_to(stdlib).as_posix())
    return executable


def _artifact(root, name):
    target = root
    for part in _path(name).split("/"):
        target /= part
        info = target.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise _Blocked("unsafe_artifact")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _FILE_LIMIT:
        raise _Blocked("unsafe_artifact")
    with target.open("rb") as stream:
        data = stream.read(_FILE_LIMIT + 1)
    if len(data) > _FILE_LIMIT:
        raise _Blocked("unsafe_artifact")
    return data


class Lab:
    def __init__(self, repo: Path, root: Path, queue):
        self.repo = repo.resolve()
        self.root = root.resolve()
        if self.root.is_relative_to(self.repo) or self.repo.is_relative_to(self.root):
            raise ValueError("Laboratory root must be separate from the owner repository")
        self.queue = queue
        self._lock = Lock()
        self._session = None

    def _git(self, *args, data=None, index=None):
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                   GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0",
                   GIT_AUTHOR_NAME="EMRG Local", GIT_AUTHOR_EMAIL="local@localhost",
                   GIT_COMMITTER_NAME="EMRG Local", GIT_COMMITTER_EMAIL="local@localhost")
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        return subprocess.run(
            ["git", "-c", "commit.gpgSign=false", "-c", f"core.hooksPath={os.devnull}",
             "-c", "core.fsmonitor=false", "-c", "core.sparseCheckout=false", "--literal-pathspecs", *args],
            input=data, capture_output=True, check=True, timeout=30, cwd=self.repo, env=env,
        ).stdout

    def _lease(self, job):
        if not self.queue.valid(job):
            raise _Blocked("stale_job")
        return job["id"], job["generation"], job["lease"]

    def _head(self, base):
        if self._git("rev-parse", "--verify", "HEAD").decode("ascii").strip() != base:
            raise _Blocked("stale_base")

    def _sources(self, base, sources, editable):
        raw = self._git("ls-tree", "-rtz", "--full-tree", base)
        entries = {}
        names = {}
        for row in raw.split(b"\0")[:-1]:
            metadata, name = row.split(b"\t", 1)
            name = name.decode("utf-8", errors="surrogateescape")
            mode, _, oid = metadata.decode("ascii").split()
            entries[name] = mode, oid
            names.setdefault(name.casefold(), set()).add(name)
        scope = sources | editable
        for name in scope:
            parts = name.split("/")
            for i in range(len(parts)):
                prefix = "/".join(parts[:i + 1])
                aliases = names.setdefault(prefix.casefold(), set())
                aliases.add(prefix)
                if len(aliases) > 1:
                    raise _Blocked("ambiguous_path")
                if i < len(parts) - 1 and (prefix in scope or entries.get(prefix, ("040000",))[0] != "040000"):
                    raise _Blocked("unsafe_source")
            if name in editable - sources and name in entries:
                raise _Blocked("source_not_authorized")
        files = {}
        total = 0
        for name in sorted(sources):
            mode, oid = entries[name]
            if mode not in {"100644", "100755"}:
                raise _Blocked("unsafe_source")
            size = int(self._git("cat-file", "-s", oid))
            total += size
            if size > _FILE_LIMIT or total > _SOURCE_LIMIT:
                raise _Blocked("source_limit")
            files[name] = _File(mode, _text(self._git("cat-file", "blob", oid).decode("utf-8")))
        return files

    def _policy(self, session, files):
        policy = session.policy()
        excluded = [_policy_path(path) for path in policy["excluded"]]
        for name in session.original.keys() | session.editable:
            folded = name.casefold()
            if any(folded == path or folded.startswith(path + "/") or path.startswith(folded + "/")
                   for path in excluded):
                raise _Blocked("excluded_path")
        changes = session.changes(files)
        if _reintroduces(changes, policy["rejected"]):
            raise _Blocked("rejected_patch")
        if changes and classify(session.goal, changes) == "research" and not session.research:
            raise _Blocked("research_required")

    def authorize(self, job, *, base, sources, editable, goal, plan, policy, verdict=None, packet=None, checks=None):
        """Bind a live lease to a controller-vetted public source scope and frozen trial."""
        with self._lock:
            try:
                lease = self._lease(job)
                if self._session is not None and self._session.lease == lease:
                    raise _Blocked("already_authorized")
                base = commit_id(base)
                self._head(base)
                plan_id = plan["id"]
                if (plan["job"] != job["id"] or plan["baseline"]["revision"] != base
                        or plan_id != fingerprint({key: value for key, value in plan.items() if key != "id"})
                        or not plan["cases"] or not callable(policy)):
                    raise _Blocked("invalid_plan")
                allowed = {_path(name) for name in editable}
                public = {_path(name) for name in sources}
                if not public or not all(_editable(name) for name in allowed):
                    raise _Blocked("invalid_scope")
                goal = deepcopy(goal)
                if goal["kind"] != job["kind"] or (goal["kind"] == "diagnostic" and allowed):
                    raise _Blocked("invalid_goal")
                if "paths" in goal and not allowed <= {_path(name) for name in goal["paths"]}:
                    raise _Blocked("invalid_scope")
                commands = {}
                for name, (argv, timeout) in (checks or {}).items():
                    if (not isinstance(name, str) or not isinstance(argv, (list, tuple)) or not argv
                            or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)
                            or not Path(argv[0]).is_absolute()):
                        raise _Blocked("invalid_check")
                    commands[name] = tuple(argv), _time_limit(timeout)
                original = self._sources(base, public, allowed)
                research = permits(verdict, goal, packet) if verdict is not None else False
                session = _Session(lease, base, plan_id, goal, allowed, original, policy, research, commands,
                                   _time_limit(plan["limits"]["seconds"]))
                self._policy(session, original)
                self._head(base)
                self._lease(job)
                self._session = session
                return {"status": "ok"}
            except _Blocked as exc:
                return _blocked(exc)
            except _ERRORS:
                return _blocked("invalid_authorization")

    def _current(self, job, *, opened=True):
        lease = self._lease(job)
        session = self._session
        if session is None or session.lease != lease or (opened and session.files is None):
            raise _Blocked("no_snapshot")
        self._head(session.base)
        self._policy(session, session.original if session.files is None else session.files)
        self._lease(job)
        return session

    def _edit(self, job, session, action):
        operation = action["op"]
        name = _path(action["path"])
        if name not in session.editable:
            raise _Blocked("outside_edit_scope")
        files = session.files.copy()
        existing = files.get(name)
        if operation == "create":
            if existing is not None:
                raise _Blocked("path_exists")
            files[name] = _File("100644", _text(action["text"]))
        elif existing is None:
            raise _Blocked("missing_file")
        elif operation == "replace":
            old, new = _text(action["old"]), _text(action["new"])
            start = existing.text.find(old)
            if not old or start < 0 or existing.text.find(old, start + 1) != -1:
                raise _Blocked("replacement_mismatch")
            text = _text(existing.text[:start] + new + existing.text[start + len(old):])
            files[name] = _File(existing.mode, text)
        elif _text(action["old"]) != existing.text:
            raise _Blocked("replacement_mismatch")
        else:
            del files[name]
            if operation == "move":
                target = _path(action["to"])
                if target not in session.editable or target in session.files:
                    raise _Blocked("outside_move_scope")
                # The destination keeps its Git mode if it existed on the pinned base.
                files[target] = _File(session.original.get(target, existing).mode, existing.text)
        if sum(len(file.text.encode("utf-8")) for file in files.values()) > _SOURCE_LIMIT:
            raise _Blocked("source_limit")
        self._head(session.base)
        self._policy(session, files)
        self._lease(job)
        session.files = files
        return {"status": "ok", "revision": session.revision(files)}

    def _run(self, job, session, name):
        if not isinstance(name, str) or name not in session.checks:
            raise _Blocked("unknown_check")
        argv, seconds = session.checks[name]
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="visible-", dir=self.root) as scratch:
            work = Path(scratch) / "src"
            _export(work, session.files)
            self._current(job)
            result = run_isolated(list(argv), work, min(seconds, session.seconds))
        self._current(job)
        return self._run_result(session, session.files, result)

    @staticmethod
    def _run_result(session, files, result):
        revision = session.revision(files)
        if result.returncode == 0:
            session.tested.add(revision)
        return {"status": "ok" if result.returncode == 0 else "failed", "revision": revision,
                "returncode": result.returncode}

    def step(self, job: dict, action: dict) -> dict:
        """Process a model action without returning machine paths or raw process output."""
        with self._lock:
            try:
                if not isinstance(action, dict) or set(action) != _ACTION_KEYS.get(action.get("op")):
                    raise _Blocked("invalid_action")
                operation = action["op"]
                session = self._current(job, opened=operation != "open")
                if operation == "open":
                    if session.files is None:
                        self._lease(job)
                        session.files = session.original.copy()
                    return {"status": "ok", "revision": session.revision(session.files)}
                if operation == "changes":
                    return {"status": "ok", "revision": session.revision(session.files),
                            "changes": session.changes(session.files)}
                if operation == "read":
                    name = _path(action["path"])
                    if name not in session.files:
                        raise _Blocked("source_not_authorized")
                    return {"status": "ok", "text": session.files[name].text}
                if operation == "run":
                    return self._run(job, session, action["name"])
                return self._edit(job, session, action)
            except SandboxUnavailableError:
                return _blocked("isolation_unavailable")
            except subprocess.TimeoutExpired:
                return _blocked("timeout")
            except _Blocked as exc:
                return _blocked(exc)
            except _ERRORS:
                return _blocked("operation_failed")

    def evaluate(self, job, script, *, python_root: Path, baseline=False, artifacts=(), timeout=20):
        """Trusted-only evaluator. Keep its script and observed artifacts outside model actions."""
        with self._lock:
            try:
                session = self._current(job)
                if os.name != "nt":
                    raise _Blocked("isolation_unavailable")
                from emrg.sandbox.win32.appcontainer import execute

                script = _text(script)
                timeout = min(_time_limit(timeout), session.seconds)
                names = tuple(_path(name) for name in artifacts)
                if any(not name.startswith("fixture/") for name in names) or len(names) > 16:
                    raise _Blocked("invalid_artifacts")
                files = session.original if baseline else session.files
                self.root.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="evaluation-", dir=self.root) as scratch:
                    work = Path(scratch)
                    _export(work / "src", files)
                    executable = _python_runtime(python_root, work / "runtime")
                    entry = work / "evaluator.py"
                    entry.write_text(script, encoding="utf-8")
                    self._current(job)
                    try:
                        result = execute([str(executable), "-I", "-S", "-B", str(entry)], work, timeout)
                    except (OSError, subprocess.CalledProcessError) as exc:
                        raise _Blocked("isolation_unavailable") from exc
                    self._current(job)
                    observed = {name: _artifact(work, name) for name in names} if result.returncode == 0 else {}
                self._current(job)
                return {**self._run_result(session, files, result), "artifacts": observed}
            except subprocess.TimeoutExpired:
                return _blocked("timeout")
            except _Blocked as exc:
                return _blocked(exc)
            except _ERRORS:
                return _blocked("evaluation_failed")

    def seal(self, job, *, revision):
        """Write the evaluated candidate as an unreachable commit; only the controller calls this."""
        with self._lock:
            try:
                session = self._current(job)
                changes = session.changes(session.files)
                if not changes or revision != session.revision(session.files) or revision not in session.tested:
                    raise _Blocked("candidate_not_checked")
                if revision in session.sealed:
                    return dict(session.sealed[revision])
                with tempfile.TemporaryDirectory(prefix="seal-", dir=self.root) as scratch:
                    index = Path(scratch) / "index"
                    self._git("read-tree", session.base, index=index)
                    records = []
                    for change in changes:
                        name = change["path"]
                        file = session.files.get(name)
                        if file is None:
                            mode, oid = "0", "0" * len(session.base)
                        else:
                            mode = file.mode
                            oid = self._git("hash-object", "-w", "--stdin", data=file.text.encode("utf-8"))
                            oid = oid.decode("ascii").strip()
                        records.append(f"{mode} {oid}\t{name}\0")
                    self._git("update-index", "-z", "--index-info", data="".join(records).encode("utf-8"), index=index)
                    tree = self._git("write-tree", index=index).decode("ascii").strip()
                    self._current(job)
                    commit = self._git("commit-tree", tree, "-p", session.base, "-m", "Local initiative candidate")
                self._current(job)
                result = {"status": "ok", "revision": revision, "commit": commit.decode("ascii").strip(), "tree": tree}
                session.sealed[revision] = result
                return dict(result)
            except _Blocked as exc:
                return _blocked(exc)
            except _ERRORS:
                return _blocked("seal_failed")
