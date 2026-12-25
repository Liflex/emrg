"""Local feedback and edit orders. Models return data and never operate Git."""
from pathlib import Path
import json
import asyncio
from uuid import uuid4

from .bundles import fingerprint, prepare_bundle
from .cards import Cards
from .modules import catalog
from .probe import probe
from .conditions import resolve_condition
from .trees import Trees, file_at, git, read

TEMPLATE = Path(__file__).parents[1] / "server" / "fork_evolution.md"


def render_task(kind, context):
    if kind not in {"feedback","order","revise","condition"}:
        raise ValueError("Unknown task")
    return TEMPLATE.read_text(encoding="utf8") + "\n" + json.dumps(
        dict(kind=kind, data=context), ensure_ascii=False)


def inspect_change(work, base, modules, authorized=()):
    paths = git(work,"diff","--name-only",base,"HEAD").splitlines()
    diff = git(work,"diff","--no-ext-diff",base,"HEAD")
    if len(diff) > 2_000_000 or "Binary files " in diff:
        raise ValueError("Manual inspection required")
    checks = {"syntax":True,"paths":bool(paths),"supported":True}
    changes = {}
    for name in paths:
        path = file_at(work,name)
        value = read(path)
        changes[name] = fingerprint(value)
        if name.startswith(("bootstrap/","emrg/gui/","scripts/")) or name in (
                "pyproject.toml","uv.lock"):
            checks["supported"] = False
        if value is not None:
            try:
                if name.endswith(".py"):
                    compile(value,name,"exec")
                if name.endswith(".json"):
                    json.loads(value)
            except (SyntaxError,ValueError):
                checks["syntax"] = False
    protected = [p for p in paths if p.lower().startswith((
        "emrg/fork/","emrg/server/","emrg/sandbox/","bootstrap/","scripts/","tests/",
        "agent.md","agents.md","modules/"))]
    checks["policy"] = set(protected) <= set(authorized)
    candidate = {m["id"]:m for m in catalog(work/"modules",1)}
    checks["modules"] = all(candidate.get(mid) == item for mid,item in modules.items())
    if (work/"emrg/fork/instance.py").exists() or (work/"pyproject.toml").exists():
        checks["startup"] = all(checks.values()) and probe(work)
    bundle = prepare_bundle(work,modules,dict(base=base,checks=list(checks)))
    return dict(bundle=bundle,changes=changes,paths=paths,diff=diff,permissions=protected,
                checks=dict(checks,ok=all(checks.values())), modules=list(modules),
                risks=["Проверьте назначение правки. Пробный запуск не проверяет поведение всех функций."])


def apply_edits(before, edits):
    files = dict(before)
    for edit in edits:
        name, old, new = edit["path"], edit["old"], edit["new"]
        if not isinstance(old,str) or not isinstance(new,str):
            raise ValueError("Expected text")
        if files[name] is None and old == "":
            files[name] = new
        elif old and files[name] is not None and files[name].count(old) == 1:
            files[name] = files[name].replace(old,new,1)
        else:
            raise ValueError("Expected one exact match, or a new file")
    return files


async def cycle(db,task):
    cards = Cards(db)
    kind,base = task["kind"],task["base"]
    trees = Trees(task["repo"],task["root"])
    current = cards.get(task["id"]) if task.get("id") else None
    work = await asyncio.to_thread(trees.prepare, base, uuid4().hex)
    try:
        before = {name:read(file_at(work,name)) for name in task["paths"]}
        original = dict(task["context"], files=before)
        if current:
            original.update(previous=current["diff"],comments=current["comments"])
        prior = [c for c in cards.all() if c.get("topic") == task["context"].get("feedback")]
        if prior:
            original.update(last_comments=prior[0]["comments"],last_checks=prior[0]["checks"],
                            last_proposal=prior[0]["summary"])
        original["last_decision"] = prior[0]["state"] if prior else None
        scope = (current or {}).get("scope") or {}
        if kind == "order" and "edits" in task:
            files = apply_edits(before, task["edits"])
            summary = original["feedback"]
        elif kind == "condition" and scope.get("omit"):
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
        await asyncio.to_thread(trees.capture, work, list(changes), {k:before[k] for k in changes})
        authorized = (current or {}).get("authorized",list(before) if kind=="order" else [])
        inspected = await asyncio.to_thread(inspect_change,work,base,task["modules"],authorized)
        if "active" in {r[0] for r in db.execute("SELECT name FROM sqlite_master")}:
            active = db.execute("SELECT bundle FROM active").fetchone()
            if active and active[0] not in ("initial",base):
                raise ValueError("Stale base")
        if not current:
            cid = cards.create(kind,base,str(summary)[:500],topic=original.get("feedback"),
                               requested=list(before),authorized=authorized,dialog=task.get("dialog",""))
            current = cards.get(cid)
        if kind == "condition":
            if cards.get(current["id"])["version"] != current["version"]:
                raise ValueError("Condition changed")
            resolve_condition(db,current["id"],inspected,inspected.pop("checks"))
        else:
            cards.review(current["id"],current["version"],**inspected,base=base)
        return current["id"]
    finally:
        if not any((c["bundle"] or {}).get("root") == str(work) for c in cards.all()):
            await asyncio.to_thread(git, trees.repo, "worktree", "remove", work)
