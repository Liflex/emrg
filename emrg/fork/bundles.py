"""Seal the actual runtime files, including ignored dependencies and renderer output."""
from pathlib import Path
from hashlib import sha256
import json
import os
import subprocess

from .trees import git


def fingerprint(record):
    return sha256(json.dumps(record, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def contents(tree):
    files = {}
    for folder, dirs, names in os.walk(tree, onerror=raise_error):
        path = Path(folder)
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", ".pytest_cache")]
        for entry in dirs + names:
            p = path / entry
            if p.is_symlink() or getattr(p,"is_junction",lambda:False)():
                raise ValueError("Linked bundle input")
        for name in names:
            if name == ".git":
                continue
            p = path / name
            with p.open("rb") as stream:
                h = sha256()
                for chunk in iter(lambda:stream.read(1024*1024), b""):
                    h.update(chunk)
            files[p.relative_to(tree).as_posix()] = h.hexdigest()
    return files


def raise_error(error):
    raise error


def prepare_bundle(tree, modules, policy):
    if git(tree,"diff","--name-only","HEAD"):
        raise ValueError("Modified source")
    payload = dict(root=str(tree.resolve()), commit=git(tree,"rev-parse","HEAD"),
                   tree=git(tree,"rev-parse","HEAD^{tree}"), schema=1, controller=1,
                   modules=modules, policy=policy, files=contents(tree))
    return dict(payload, digest=fingerprint(payload))


def verify_bundle(bundle):
    try:
        return prepare_bundle(Path(bundle["root"]),bundle["modules"],bundle["policy"]) == bundle
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return False
