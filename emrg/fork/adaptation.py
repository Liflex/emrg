"""Rehearse a resolution on a fresh checkout. No working tree supplied by the model."""
import asyncio
import subprocess
from uuid import uuid4

from .evolution import apply_edits, inspect_change
from .journal import write
from .trees import Trees, file_at, git, read


def materialize(card, args, *, repo, root, base, modules):
    conflicts = set(card["conflicts"])
    keep = set(args.get("keep",[]))
    edits = args.get("edits",[])
    targets = {e["path"] for e in edits}
    if not conflicts or keep & targets or not keep <= conflicts or not conflicts <= keep | targets:
        raise ValueError("Resolve each conflict explicitly with keep or exact edits")
    if not targets <= set(card["paths"]) or any(p.lower().startswith("modules/") for p in targets):
        raise ValueError("Keep personal modules outside the imported patch")
    work = Trees(repo,root).prepare(base,uuid4().hex)
    try:
        # Conflicting files start from the fork's version. Other incoming files
        # start from the result of Git's merge, including non-conflicting hunks.
        try:
            if card["decision_history"]:
                patch = git(repo,"diff","--binary","--no-ext-diff",card["start"],card["tip"])
                git(work,"apply","--index","--3way","-",data=(patch+"\n").encode())
            else:
                git(work,"merge","--squash","--no-commit",card["tip"])
        except subprocess.CalledProcessError:
            if set(git(work,"diff","--name-only","--diff-filter=U").splitlines()) != conflicts:
                raise ValueError("The conflicts changed. Request a fresh review.")
        else:
            raise ValueError("This proposal has no reproducible merge conflicts")
        merged = {e["path"] for e in edits if e["old"] in card.get("hunks",{}).get(e["path"],[])}
        restore = conflicts - merged
        if restore:
            git(work,"restore","--source=HEAD","--staged","--worktree","--",*sorted(restore))
        before = {name:read(file_at(work,name)) for name in targets}
        for name,value in apply_edits(before,edits).items():
            if value == before[name] or len(value)>1_000_000:
                raise ValueError("Expected a concrete adaptation")
            file_at(work,name).write_bytes(value.encode("utf8"))
        if targets:
            git(work,"add","--",*sorted(targets))
        git(work,"diff","--cached","--check")
        git(work,"commit","-m","Adapt upstream "+card["tip"])
        result = inspect_change(work,base,modules)
        result["work"] = str(work)
        return result
    except BaseException:
        # Only the disposable tree created above, never the owner's checkout.
        git(repo,"worktree","remove","--force",work)
        raise


async def adapt(runtime, args):
    card = runtime.cards.get(args["id"])
    context = runtime.context()
    if (card["source"] != "upstream" or card["state"] not in ("review","deferred")
            or card["version"] != args["version"] or card["base"] != context["base"]
            or card.get("blocked_by") or not card.get("conflicts")
            or "history_changed" in card["conflicts"] or not runtime.cards.current_import(card)):
        raise ValueError("Expected the current unresolved upstream card")
    result = await asyncio.to_thread(materialize,card,args,**context)
    with write(runtime.db):
        if (runtime.cards.get(card["id"]) != card or not runtime.cards.current_import(card)
                or runtime.context() != context):
            return dict(status="stale",applied=False)
        previous = card["paths"]
        card.pop("hunks",None)
        card.update(result,previous_diff=card["diff"],rev=card["rev"]+1,state="review",
                    excluded=sorted(set(previous)-set(result["paths"])),conflicts=[],scope=None,
                    resolution=args["summary"][:1000],blockers=[])
        if card.get("attention") or any(p.lower().startswith("modules/") for p in result["paths"]):
            card["checks"]["ok"] = False
            card["blockers"] = ["integration_review"]
        runtime.cards.save(card,"adapted")
    return dict(id=card["id"],revision=card["rev"],status="review",checks=card["checks"],
                blockers=card["blockers"],excluded=card["excluded"],applied=False)
