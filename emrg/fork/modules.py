"""Declarative, opt-in modules from the installation only."""
from contextlib import contextmanager
import json
from pathlib import Path

from .cards import Cards, PENDING
from .journal import write
from .state import component
from .trees import git


def catalog(root, api):
    found = {}
    if root.is_symlink() or getattr(root,"is_junction",lambda:False)():
        return []
    for path in sorted(root.glob("*/module.json")):
        name = path.parent.name
        try:
            if path.resolve() != root.resolve()/name/"module.json":
                raise ValueError("linked manifest")
            data = json.loads(path.read_text(encoding="utf8"))
            if component(data["id"]) != name or name.casefold() in found:
                raise ValueError("conflicting identifier")
            lo,hi = data["api"]
            if (type(lo) is not int or type(hi) is not int or not lo <= api <= hi
                    or not isinstance(data["version"], str) or not data["version"].strip()):
                raise ValueError("incompatible API")
            if data["kind"] != "panel":
                raise ValueError("adapter unavailable")
            if (not isinstance(data["requires"],list) or
                    not all(isinstance(dep,str) for dep in data["requires"]) or
                    data["permissions"] != ["version.read"]):
                raise ValueError("unsupported permissions or dependencies")
            panel = path.with_name("panel.json")
            if panel.resolve() != path.resolve().with_name("panel.json"):
                raise ValueError("linked panel")
            view = json.loads(panel.read_text(encoding="utf8"))
            fields = view["fields"]
            if (not isinstance(view["title"],str) or not view["title"].strip()
                    or not isinstance(fields,list) or not fields
                    or any(field not in ("commit","generation") for field in fields)
                    or len(fields) != len(set(fields))):
                raise ValueError("unknown field")
            item = dict(data,error="",view=view)
        except (ValueError,TypeError,KeyError,OSError,AttributeError) as exc:
            item = dict(id=name,error=str(exc),permissions=[],requires=[])
        found[name.casefold()] = item
    pending = {item["id"] for item in found.values() if not item["error"]}
    ready = set()
    while pending:
        batch = {name for name in pending if set(found[name.casefold()]["requires"]) <= ready}
        if not batch:
            for name in pending:
                found[name.casefold()]["error"] = "missing or cyclic dependency"
            break
        ready |= batch
        pending -= batch
    return list(found.values())


def committed_files(root):
    """Match the two files a proposal can actually load from its Git base."""
    repo = root.parent
    tracked = git(repo,"ls-tree","-r","-z","--name-only","HEAD","--",root.name)
    changed = git(repo,"diff","--name-only","-z","HEAD","--",root.name)
    return set(tracked.split("\0")) - set(changed.split("\0"))


class Modules:
    def __init__(self,db,root,*,source=False):
        self.db = db
        self.cards = Cards(db)
        self.items = {m["id"]:m for m in catalog(root,1)}
        if source and self.items:
            clean = committed_files(root)
            for mid,item in self.items.items():
                paths = {f"{root.name}/{mid}/{name}.json" for name in ("module","panel")}
                if not item["error"] and not paths <= clean:
                    item["error"] = "uncommitted_module"
        db.execute("CREATE TABLE IF NOT EXISTS enabled(id TEXT PRIMARY KEY, grants TEXT)")

    def active(self):
        result = {}
        for mid,raw in self.db.execute("SELECT id,grants FROM enabled"):
            item = self.items.get(mid)
            if item and not item["error"] and item["permissions"] == json.loads(raw):
                result[mid] = item
        while True:
            valid = {k:v for k,v in result.items() if set(v["requires"]) <= result.keys()}
            if len(valid) == len(result):
                return valid
            result = valid

    def status(self, active):
        saved = {row[0] for row in self.db.execute("SELECT id FROM enabled")}
        for mid in sorted(saved | self.items.keys()):
            item = self.items.get(mid) or dict(id=mid,version="",error="missing_module",
                                               permissions=[],requires=[])
            dependants = sorted(k for k,m in active.items() if mid in m["requires"])
            missing = sorted(set(item["requires"]) - active.keys())
            yield dict(item,enabled=mid in active,granted=mid in saved,
                       missing=missing,dependants=dependants)

    def set_enabled(self,mid,enabled,grants):
        item = self.items.get(mid)
        with write(self.db):
            active = self.active()
            if not isinstance(enabled,bool):
                raise ValueError("Expected module switch")
            if enabled and (not item or item["error"] or item["permissions"] != grants or
                            not set(item["requires"]) <= active.keys()):
                raise ValueError("Incompatible module, dependency or grant")
            if not enabled and any(mid in m["requires"] for m in active.values()):
                raise ValueError("Disable dependent modules first")
            saved = self.db.execute("SELECT 1 FROM enabled WHERE id=?", (mid,)).fetchone()
            if (enabled and mid in active) or (not enabled and not saved):
                return "unchanged"
            if enabled:
                self.db.execute("INSERT OR REPLACE INTO enabled VALUES(?,?)",(mid,json.dumps(grants)))
            else:
                self.db.execute("DELETE FROM enabled WHERE id=?",(mid,))
            if active == self.active():
                return "changed"
            for card in self.cards.all():
                if card["state"] in PENDING:
                    blockers = list(dict.fromkeys([*card["blockers"],"modules_changed"]))
                    state = "deferred" if card["state"] == "deferred" else "review"
                    card.update(state=state,checks={},scope=None,blockers=blockers)
                    self.cards.save(card,"modules_changed")
            return "changed"

    @contextmanager
    def acquire(self,mid):
        item = self.active().get(mid)
        if not item:
            raise ValueError("Inactive module")
        yield item


def set_enabled(db,mid,enabled,grants):
    return Modules(db,Path(__file__).resolve().parents[2]/"modules").set_enabled(mid,enabled,grants)
