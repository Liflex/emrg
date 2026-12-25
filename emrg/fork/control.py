"""Only the authenticated local owner transport calls this dispatcher."""
from .cards import Cards


class Control:
    def __init__(self, db):
        self.cards = Cards(db)

    def dispatch(self, peer, request):
        if peer != "owner":
            return {"status": "denied"}
        op = request["op"]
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
            status = self.cards.decide(cid, request["rev"], request["version"],
                                       "comment" if op == "comment" else request["action"],
                                       request["rid"], request.get("comment",""), request.get("scope"))
            return dict(status=status, card=self.cards.get(cid))
        raise ValueError("Unknown operation")
