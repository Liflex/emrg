"""The only automatic condition is an exact omission of whole files."""
from .bundles import verify_bundle
from .cards import Cards
from .journal import write


def resolve_condition(db, cid, child, checks):
    cards = Cards(db)
    with write(db):
        c = cards.get(cid)
        if c["state"] != "checking":
            return c["state"]
        scope = c["scope"] or {}
        old, new = c["bundle"], child["bundle"]
        omit = set(scope.get("omit", []))
        expected = {k:v for k,v in c["changes"].items() if k not in omit}
        required = old["policy"]["checks"]
        passed = bool(required) and all(checks.get(name) is True for name in required)
        valid = (passed and set(scope) == {"omit"} and omit and omit < set(c["changes"])
                 and expected == child["changes"] and set(expected) == set(child["paths"])
                 and old["policy"]["base"] == c["base"]
                 and all(new[k] == old[k] for k in ("policy","modules","controller","schema"))
                 and verify_bundle(old) and verify_bundle(new))
        cards.review(cid, c["version"], **child, checks=dict(checks,ok=passed),
                     blockers=[] if valid else ["condition_requires_review"])
        if valid:
            updated = cards.get(cid)
            updated.update(state="waiting")
            cards.save(updated,"condition_verified")
        return cards.get(cid)["state"]
