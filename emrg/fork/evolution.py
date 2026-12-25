"""Local feedback and edit orders. Models return data and never operate Git."""
from pathlib import Path
import json
from uuid import uuid4

from .bundles import fingerprint, prepare_bundle
from .cards import Cards
from .conditions import resolve_condition
from .trees import Trees, file_at, git, read

TEMPLATE = Path(__file__).parents[1] / "server" / "fork_evolution.md"


def render_task(kind, context):
    if kind not in {"feedback","order","revise","condition"}:
        raise ValueError("Unknown task")
    return TEMPLATE.read_text(encoding="utf8") + "\n" + json.dumps(
        dict(kind=kind, data=context), ensure_ascii=False)


def inspect_change(work, base, modules):
    paths = git(work,"diff","--name-only",base,"HEAD").splitlines()
    diff = git(work,"diff","--no-ext-diff",base,"HEAD")
    if len(diff) > 2_000_000 or "Binary files " in diff:
        raise ValueError("Manual inspection required")
    checks = {"syntax":True,"paths":bool(paths),"runtime":True}
    changes = {}
    for name in paths:
        path = file_at(work,name)
        value = read(path)
        changes[name] = fingerprint(value)
        if name.startswith(("bootstrap/","emrg/gui/","scripts/")) or name in (
                "pyproject.toml","uv.lock"):
            checks["runtime"] = False
        if value is not None:
            try:
                if name.endswith(".py"):
                    compile(value,name,"exec")
                if name.endswith(".json"):
                    json.loads(value)
            except (SyntaxError,ValueError):
                checks["syntax"] = False
    bundle = prepare_bundle(work,modules,dict(base=base,checks=list(checks)))
    return dict(bundle=bundle,changes=changes,paths=paths,diff=diff,
                checks=dict(checks,ok=all(checks.values())), modules=list(modules),
                risks=["Static checks only. Inspect the patch before activation."])


async def cycle(db,task):
    cards = Cards(db)
    kind,base = task["kind"],task["base"]
    trees = Trees(task["repo"],task["root"])
    current = cards.get(task["id"]) if task.get("id") else None
    work = trees.prepare(base,uuid4().hex)
    try:
        before = {name:read(file_at(work,name)) for name in task["paths"]}
        original = dict(task["context"], files=before)
        if current:
            original.update(previous=current["diff"],comments=current["comments"])
        prior = [c for c in cards.all() if c.get("topic") == task["context"].get("feedback")]
        original["last_decision"] = prior[0]["state"] if prior else None
        scope = (current or {}).get("scope") or {}
        if kind == "condition" and scope.get("omit"):
            old = Path(current["bundle"]["root"])
            files = {path:read(file_at(old,path)) for path in current["paths"]
                     if path not in scope["omit"]}
            summary = current["summary"]
        else:
            result = json.loads(await task["propose"](render_task(kind,original)))
            files,summary = result.get("files",{}),result.get("summary","")
        if not isinstance(files,dict) or not files.keys() <= before.keys():
            raise ValueError("Out of scope")
        changes = {k:v for k,v in files.items() if before[k] != v}
        if not changes:
            return None
        if any(not isinstance(v,str) or len(v)>1_000_000 for v in changes.values()):
            raise ValueError("Invalid replacement")
        if not current and any(c["state"] == "rejected" and c.get("changes") ==
                               {k:fingerprint(v) for k,v in changes.items()} for c in prior):
            return None
        for name,value in changes.items():
            path = file_at(work,name)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(value.encode("utf8"))
        trees.capture(work,list(changes),{k:before[k] for k in changes})
        inspected = inspect_change(work,base,task["modules"])
        if not current:
            cid = cards.create(kind,base,str(summary)[:500],topic=original.get("feedback"),
                               requested=list(before),dialog=task.get("dialog",""))
            current = cards.get(cid)
        if kind == "condition":
            resolve_condition(db,current["id"],inspected,inspected.pop("checks"))
        else:
            cards.review(current["id"],current["version"],**inspected,base=base)
        return current["id"]
    finally:
        if not any((c["bundle"] or {}).get("root") == str(work) for c in cards.all()):
            git(trees.repo,"worktree","remove",work)
