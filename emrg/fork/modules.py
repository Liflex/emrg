"""Declarative, opt-in modules from the installation only."""
from contextlib import contextmanager
import json
from pathlib import Path

from .cards import Cards
from .journal import write
from .state import component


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
            if not lo <= api <= hi or not isinstance(data["version"], str):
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
            if not isinstance(view["title"],str) or not set(view["fields"]) <= {"commit","generation"}:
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


class Modules:
    def __init__(self,db,root):
        self.db = db
        self.cards = Cards(db)
        self.items = {m["id"]:m for m in catalog(root,1)}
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

    def set_enabled(self,mid,enabled,grants):
        item = self.items[mid]
        with write(self.db):
            active = self.active()
            if enabled and (item["error"] or item["permissions"] != grants or
                            not set(item["requires"]) <= active.keys()):
                raise ValueError("Incompatible module, dependency or grant")
            if not enabled and any(mid in m["requires"] for m in active.values()):
                raise ValueError("Disable dependent modules first")
            if (mid in active) == enabled:
                return "unchanged"
            if enabled:
                self.db.execute("INSERT OR REPLACE INTO enabled VALUES(?,?)",(mid,json.dumps(grants)))
            else:
                self.db.execute("DELETE FROM enabled WHERE id=?",(mid,))
            for card in self.cards.all():
                if card["state"] in ("review","checking","waiting","deferred","blocked"):
                    card.update(state="review",checks={},scope=None,blockers=["modules_changed"])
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
