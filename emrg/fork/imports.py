"""Preview upstream in a detached tree. Only an explicit refresh may fetch."""
from uuid import uuid4
import subprocess

from .cards import Cards
from .evolution import inspect_change
from .journal import write
from .trees import Trees, git, commit_id


def refresh(repo):
    git(repo,"fetch","--no-tags","--no-recurse-submodules",
        "https://github.com/argszero/emrg.git","master")
    return git(repo,"rev-parse","FETCH_HEAD")


def upstream_cards(cards):
    return [c for c in cards.all() if c["source"] == "upstream"]


def build_preview(previous, tip, *, repo, root, active, modules):
    """Detached Git work and startup probes. No access to the controller database."""
    commit_id(tip)
    if any(c["tip"] == tip and "base_changed" not in c["blockers"] for c in previous):
        return None
    start = git(repo,"merge-base",commit_id(active),tip)
    if start == tip:
        return None
    resolved = [c for c in previous if c["state"] in ("applied","rejected","cancelled","rolled_back")]
    blocked = []
    if resolved:
        start = resolved[0]["tip"]
        if git(repo,"merge-base",start,tip) != start:
            return None
        new_paths = set(git(repo,"diff","--name-only",start,tip).splitlines())
        for c in resolved:
            excluded = c.get("excluded",[]) if c["state"]=="applied" else c["paths"]
            if new_paths.intersection(excluded):
                blocked.append(c["id"])
    work = Trees(repo,root).prepare(active,uuid4().hex)
    inspected = {}
    conflicts = []
    try:
        if resolved:
            patch = git(repo,"diff","--binary","--no-ext-diff",start,tip)
            if not patch:
                git(repo,"worktree","remove",work)
                return None
            git(work,"apply","--index","--3way","-",data=(patch+"\n").encode())
        else:
            git(work,"merge","--squash","--no-commit",tip)
        if not git(work,"diff","--cached","--name-only"):
            git(repo,"worktree","remove",work)
            return None
        git(work,"commit","-m","Preview upstream "+tip)
        inspected = inspect_change(work,active,modules)
        conflicts = [p for p in inspected["paths"] if p.startswith("modules/")]
    except (subprocess.SubprocessError,ValueError,UnicodeError):
        conflicts = git(work,"diff","--name-only","--diff-filter=U").splitlines() or ["manual"]
        inspected.update(diff=git(repo,"diff","--stat",start,tip)[:20000], checks={"ok":False},
                         paths=git(repo,"diff","--name-only",start,tip).splitlines())
    if conflicts or blocked:
        inspected["checks"]["ok"] = False
    return dict(tip=tip, start=start, blocked_by=blocked, conflicts=conflicts, work=str(work),
                inspected=inspected, base=active)


def record_preview(cards, preview, previous, *, stale=False):
    if not preview:
        return None
    start, tip = preview["start"], preview["tip"]
    blockers = preview["conflicts"] + preview["blocked_by"]
    inspected = preview["inspected"]
    with write(cards.db):
        if stale or upstream_cards(cards) != previous:
            blockers.append("base_changed")
            inspected["checks"] = {"ok": False}
        cid = cards.create("upstream", preview["base"], f"Upstream {start[:8]} → {tip[:8]}",
                           tip=tip, start=start, blocked_by=preview["blocked_by"],
                           conflicts=preview["conflicts"], work=preview["work"])
        cards.review(cid, 1, **inspected, blockers=blockers)
    return cid


def preview_import(db, source, tip, **context):
    if source != "upstream":
        raise ValueError("Unsupported source")
    cards = Cards(db)
    previous = upstream_cards(cards)
    return record_preview(cards, build_preview(previous, tip, **context), previous)


def reconcile(db,active):
    cards = Cards(db)
    changed = []
    with write(db):
        for c in cards.all():
            if c["base"] == active or c["state"] in ("applied","cancelled","rejected","rolled_back"):
                continue
            c.update(state="review",checks={},scope=None,blockers=["base_changed"])
            cards.save(c,"base_changed")
            changed.append(c["id"])
    return changed
