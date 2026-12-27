"""Only the authenticated local owner transport calls this dispatcher."""
from .cards import Cards


class Control:
    def __init__(self, db, notes=None):
        self.notes = notes
        self.cards = Cards(db)
        self.initiative = None

    def dispatch(self, peer, request, *, project=None):
        if peer != "owner":
            return {"status": "denied"}
        op = request["op"]
        if op == "notes":
            if not project or self.notes is None:
                return {"status": "unavailable"}
            payload = {k: request[k] for k in ("action", "rid", "id", "version", "text") if k in request}
            return self.notes.act(project, payload)
        if op == "list":
            return dict(status="ok", cards=self.cards.all())
        cid = request["id"]
        if op == "detail":
            return dict(status="ok", card=self.cards.get(cid))
        if op == "history":
            rows = self.cards.db.execute("SELECT at,action FROM events WHERE cid=? ORDER BY rowid",
                                         (cid,))
            return dict(status="ok", history=[dict(row) for row in rows])
        if op in ("decide", "comment"):
            card = self.cards.get(cid)
            layer = self.initiative if card["source"] == "initiative" else self.cards
            if layer is None:
                return dict(status="unchecked", card=card)
            status = layer.decide(cid, request["rev"], request["version"],
                                  "comment" if op == "comment" else request["action"],
                                  request["rid"], request.get("comment",""), request.get("scope"))
            return dict(status=status, card=self.cards.get(cid))
        raise ValueError("Unknown operation")
