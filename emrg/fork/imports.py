"""Preview upstream in a detached tree. Only an explicit refresh may fetch."""
from uuid import uuid4
import subprocess

from .cards import Cards, RESOLVED, decision_history
from .evolution import inspect_change
from .journal import write
from .upstream_review import assess, conflict_hunks
from .trees import Trees, git, git_bytes, commit_id


def refresh(repo):
    # Do not race a user fetch writing FETCH_HEAD. Only this call knows its ref.
    ref = "refs/emrg/fetch/" + uuid4().hex
    git(repo,"-c","credential.helper=","-c","credential.interactive=false",
        "-c","http.lowSpeedLimit=1","-c","http.lowSpeedTime=15",
        "fetch","--quiet","--no-auto-maintenance","--no-tags","--no-recurse-submodules",
        "--no-write-fetch-head","https://github.com/argszero/emrg.git","refs/heads/master:"+ref)
    tip = commit_id(git(repo,"rev-parse",ref))
    try:
        git(repo,"update-ref","refs/emrg/original/master",tip)
    finally:
        git(repo,"update-ref","-d",ref,tip)
    return tip


def upstream_cards(cards):
    return [c for c in cards.all() if c["source"] == "upstream"]


def history_conflict(repo, active, prior, tip):
    return dict(tip=tip, start=prior, base=active, work=None, conflicts=["history_changed"],
                blocked_by=[], inspected=dict(checks={"ok":False},
                diff=git(repo,"diff","--stat",prior,tip)[:20000],
                paths=git(repo,"diff","--no-renames","--name-only",prior,tip).splitlines()))


def common_base(repo, first, second):
    try:
        return git(repo,"merge-base",first,second)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return None


def build_preview(previous, tip, *, repo, root, active, modules):
    commit_id(tip)
    exclusions = _exclusions(previous, repo, active)
    obsolete = _obsolete_previews(previous, tip, repo, active, exclusions)
    current = [card for card in previous if card["id"] not in obsolete]
    result = _compare(current,tip,repo=repo,root=root,active=active,modules=modules,
                      exclusions=exclusions)
    if result:
        result.update(assess(repo,result["start"],tip,exclusions))
        result["supersedes"] = obsolete
        for cid in result["dependencies"]:
            if cid not in result["blocked_by"]:
                result["blocked_by"].append(cid)
            result["inspected"]["checks"]["ok"] = False
    return result


def _exclusions(previous, repo, active):
    exclusions = {}
    for card in previous:
        if card["state"] not in RESOLVED:
            continue
        excluded = set(card.get("excluded", []))
        if card["state"] != "applied" and not _restored(card, repo, active):
            excluded.update(card["paths"])
        exclusions[card["id"]] = excluded
    return exclusions


def _restored(card, repo, active):
    # A rollback is historical. A recorded installation can be selected again,
    # and later local commits can descend from it.
    if card["state"] != "rolled_back" or not card["applications"]:
        return False
    installed = (card["bundle"] or {}).get("commit")
    if not installed:
        return False
    try:
        return installed == active or git(repo, "--no-lazy-fetch", "merge-base",
                                          commit_id(installed), commit_id(active)) == installed
    except (ValueError, subprocess.SubprocessError):
        return False


def _obsolete_previews(previous, tip, repo, active, exclusions):
    # Older controllers blocked all paths of a rolled-back card, even when its
    # installation was running again. Only its explicit omissions still apply.
    restored = {c["id"] for c in previous if c["state"] == "rolled_back"
                and set(c["paths"]) - exclusions[c["id"]]}
    if not restored:
        return set()
    obsolete = set()
    history = decision_history(previous)
    for card in previous:
        if (card["tip"] != tip or card["base"] != active or card["state"] != "review"
                or (card["rev"], card["version"]) != (1, 2)
                or card.get("decision_history", []) != history):
            continue
        suspects = restored.intersection(card.get("blocked_by", []))
        if not suspects:
            continue
        paths = set(git(repo,"diff","--no-renames","--name-only",commit_id(card["start"]),tip).splitlines())
        dependencies = card.get("dependencies", {})
        if any(exclusions[cid].isdisjoint(paths) and
               exclusions[cid].isdisjoint(dependencies.get(cid, [])) for cid in suspects):
            obsolete.add(card["id"])
    return obsolete


def _compare(previous, tip, *, repo, root, active, modules, exclusions):
    """Detached Git work and startup probes. No access to the controller database."""
    if any(c["tip"] == tip and c["state"] != "outdated" and
           (c["state"] in RESOLVED or "base_changed" not in c["blockers"]) for c in previous):
        return None
    ancestor = common_base(repo,commit_id(active),tip)
    resolved = [c for c in previous if c["state"] in RESOLVED]
    # An owner may skip a rewritten range. Keep all earlier path exclusions,
    # but only require ancestry from decisions made since that explicit skip.
    superseded = {cid for c in resolved if c.get("restart_range")
                  for cid,_ in c["decision_history"]}
    ranges = [c for c in resolved if c["id"] not in superseded and
              (c.get("restart_range") or "history_changed" not in c["blockers"])]
    restart = next((c["tip"] for c in ranges if c.get("restart_range")),None)
    # An upstream merge of our local branch must not override an owner-selected tip.
    start = restart or ancestor
    if not start:
        return history_conflict(repo,active,active,tip)
    blocked = []
    if resolved:
        # The newest *commit* is the boundary, even after an old card is commented on.
        for card in ranges:
            prior = commit_id(card["tip"])
            if common_base(repo,prior,tip) != prior:
                return history_conflict(repo,active,prior,tip)
            shared = common_base(repo,start,prior)
            if shared == start:
                start = prior
            elif shared != prior:
                return history_conflict(repo,active,prior,tip)
        new_paths = set(git(repo,"diff","--no-renames","--name-only",start,tip).splitlines())
        blocked = [cid for cid, excluded in exclusions.items() if new_paths.intersection(excluded)]
    if start == tip:
        return None
    work = Trees(repo,root).prepare(active,uuid4().hex)
    inspected = {}
    conflicts = []
    try:
        if resolved:
            patch = git_bytes(repo,"diff","--binary","--no-ext-diff",start,tip)
            if not patch:
                git(repo,"worktree","remove",work)
                return None
            git(work,"apply","--index","--3way","-",data=patch)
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
        inspected["hunks"] = conflict_hunks(work,conflicts)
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
    if preview.get("attention") and inspected["checks"].get("ok"):
        inspected["checks"]["ok"] = False
        blockers.append("integration_review")
    with write(cards.db):
        if stale or upstream_cards(cards) != previous:
            blockers.append("base_changed")
            inspected["checks"] = {"ok": False}
        elif supersedes := preview.get("supersedes"):
            for card in previous:
                if card["id"] in supersedes:
                    expired = dict(card, state="outdated", checks={}, scope=None, blockers=["recheck_required"])
                    cards.save(expired,"invalidated")
        cid = cards.create("upstream", preview["base"], f"Upstream {start[:8]} → {tip[:8]}",
                           tip=tip, start=start, blocked_by=preview["blocked_by"],
                           commits=preview.get("commits",[]),commit_count=preview.get("commit_count",0),
                           attention=preview.get("attention",[]),dependencies=preview.get("dependencies",{}),
                           decision_history=decision_history(previous),
                           conflicts=preview["conflicts"], work=preview["work"])
        cards.review(cid, 1, **inspected, blockers=blockers)
        if "base_changed" in blockers:
            card = cards.get(cid)
            card.update(state="outdated")
            cards.save(card,"preview_expired")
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
            if c["base"] == active or c["state"] in RESOLVED | {"outdated"}:
                continue
            c.update(state="review",checks={},scope=None,blockers=["base_changed"])
            cards.save(c,"base_changed")
            changed.append(c["id"])
    return changed
