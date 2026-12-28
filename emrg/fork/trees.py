"""Git mutations are performed by the controller, never by proposal workers."""
from pathlib import Path
import os
import re
import subprocess

from .state import component


def git(repo, *args, data=None):
    return git_bytes(repo, *args, data=data).decode("utf8").rstrip("\r\n")


def git_bytes(repo, *args, data=None):
    cmd = ["git", "-c", "core.quotePath=false", "-c", "core.hooksPath=NUL", "-c", "commit.gpgSign=false",
           "-c", "user.name=EMRG Local", "-c", "user.email=local@localhost",
           "--literal-pathspecs", *map(str, args)]
    result = subprocess.run(cmd, input=data, capture_output=True, cwd=repo, timeout=120,
                            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1"))
    result.check_returncode()
    return result.stdout


def commit_id(value):
    if not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}",value):
        raise ValueError("Full commit ID required")
    return value


def file_at(root, name):
    parts = name.split("/")
    if any(not p or p.startswith(".") or p.endswith((" ", ".")) or ":" in p or "\\" in p
           or p.lower() in ("node_modules","__pycache__") for p in parts):
        raise ValueError("Unsupported proposal path")
    path = root
    for part in parts:
        path /= part
        if path.is_symlink() or getattr(path, "is_junction", lambda:False)():
            raise ValueError("Linked proposal path")
    if not path.resolve().is_relative_to(root.resolve()) or (
            path.exists() and (path.stat().st_nlink != 1 or not path.is_file())):
        raise ValueError("Unsafe proposal path")
    return path


def read(path):
    return path.read_bytes().decode("utf8") if path.exists() else None


class Trees:
    def __init__(self, repo, root):
        self.repo = repo.resolve()
        self.root = root.resolve()

    def prepare(self, base, cid):
        path = self.root / component(cid)
        if path.exists():
            raise FileExistsError(path)
        git(self.repo, "worktree", "add", "--detach", path, commit_id(base))
        return path

    def capture(self, work, paths, before):
        if work.resolve().parent != self.root or not paths or set(paths) != set(before):
            raise ValueError("Proposal scope mismatch")
        if git(work,"diff","--cached","--name-only"):
            raise ValueError("Unexpected staged changes")
        for name in paths:
            file_at(work, name)
            if before[name] is not None:
                original = git(work, "show", "HEAD:"+name)
                if original != before[name].replace("\r\n","\n").rstrip("\n"):
                    raise ValueError("Changed base")
            elif git(work,"ls-files","--",name):
                raise ValueError("File already tracked")
        git(work,"add","--",*paths)
        git(work,"commit","-m","Local proposal", "--", *paths)
        return git(work,"rev-parse","HEAD")

    def order(self, name, before, after):
        path = file_at(self.repo, name)
        if read(path) != before:
            raise ValueError("Concurrent edit")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb" if before is None else "r+b") as stream:
            if before is not None:
                if stream.read().decode("utf8") != before:
                    raise ValueError("Concurrent edit")
                stream.seek(0)
            stream.write(after.encode("utf8"))
            stream.truncate()

    def sync(self, target):
        if git(self.repo,"status","--porcelain"):
            return "deferred"
        try:
            git(self.repo,"merge-base","--is-ancestor","HEAD",commit_id(target))
            git(self.repo,"merge","--ff-only",target)
        except subprocess.CalledProcessError:
            return "deferred"
        return "synced"
