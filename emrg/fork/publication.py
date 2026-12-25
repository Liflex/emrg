"""Separate, explicit publication. Not reachable from model tools or the scheduler."""
from pathlib import Path
from uuid import UUID

from .bundles import fingerprint
from .trees import git, commit_id


def preview_publication(repo, destination, base, tip):
    if destination not in ("origin","proposal"):
        raise ValueError("No direct upstream push")
    commit_id(base)
    commit_id(tip)
    git(repo,"merge-base","--is-ancestor",base,tip)
    urls = git(repo,"remote","get-url","--push","--all","origin").splitlines()
    if len(urls) != 1 or "@" in urls[0]:
        raise ValueError("Ambiguous recipient")
    history = []
    blocked = []
    for sha in git(repo,"rev-list",base+".."+tip).splitlines():
        paths = git(repo,"diff-tree","--root","--no-commit-id","-m","-r","--name-only",sha).splitlines()
        history.append(dict(commit=sha,message=git(repo,"show","-s","--format=%B",sha),
                            paths=paths,patch=git(repo,"show","--format=","--no-ext-diff",sha)))
        for p in paths:
            if (p.lower().endswith((".env",".pem",".sqlite3",".key",".log",".jsonl"))
                    or p.lower().startswith((".emrg/",".superpowers/"))
                    or destination == "proposal" and p.lower().startswith("modules/")):
                blocked.append(p)
    return dict(repo=str(repo.resolve()),destination=destination,url=urls[0],base=base,tip=tip,
                tree=git(repo,"rev-parse",tip+"^{tree}"),history=history,blocked=blocked,
                branch="refs/heads/review/"+tip[:16])


def publish(preview, grant):
    if preview["blocked"] or grant.get("approved") != fingerprint(preview):
        return "denied"
    repo = Path(preview["repo"])
    actual = preview_publication(repo,preview["destination"],preview["base"],preview["tip"])
    if actual != preview or not grant.get("nonce"):
        return "denied"
    nonce = grant["nonce"]
    receipt = Path(git(repo,"rev-parse","--absolute-git-dir")) / ("publication-"+UUID(nonce).hex)
    try:
        with receipt.open("x") as f:
            f.write(grant["approved"])
    except FileExistsError:
        return "denied"
    git(repo,"push","--no-follow-tags","--recurse-submodules=no",preview["url"],
        preview["tip"]+":"+preview["branch"])
    return "published"
