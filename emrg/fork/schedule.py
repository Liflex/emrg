"""An explicitly requested repeat, one slot at a time, without catch-up bursts."""
import json
from .journal import write


class Schedule:
    def __init__(self,db):
        self.db = db
        db.execute("CREATE TABLE IF NOT EXISTS schedule(id INTEGER PRIMARY KEY CHECK(id=1), "
                   "payload TEXT NOT NULL, due INTEGER NOT NULL)")

    def current(self):
        row = self.db.execute("SELECT payload,due FROM schedule WHERE id=1").fetchone()
        return dict(json.loads(row[0]),due=row[1]) if row else None

    def save(self,task,now):
        if task["kind"] != "feedback" or not task["paths"]:
            raise ValueError("A scoped feedback task is required")
        payload = {key:task[key] for key in ("feedback","paths","dialog","kind")}
        with write(self.db):
            self.db.execute("INSERT OR REPLACE INTO schedule VALUES(1,?,?)",
                            (json.dumps(payload),int(now)+86400))

    def clear(self):
        with write(self.db):
            self.db.execute("DELETE FROM schedule")

    def due(self,now):
        current = self.current()
        if not current or current["due"] > now:
            return None
        with write(self.db):
            if self.db.execute("UPDATE schedule SET due=? WHERE id=1 AND due=?",
                               (int(now)+86400,current.pop("due"))).rowcount:
                return current
        return None


class UpstreamWatch:
    """Independent, opt-in clock. Claim a slot before fetching, also on failure."""
    def __init__(self,db):
        self.db = db
        db.execute("CREATE TABLE IF NOT EXISTS upstream_watch("
                   "id INTEGER PRIMARY KEY CHECK(id=1), due INTEGER NOT NULL)")

    def current(self):
        row = self.db.execute("SELECT due FROM upstream_watch WHERE id=1").fetchone()
        return row[0] if row else None

    def enable(self,enabled,now):
        if not isinstance(enabled,bool):
            raise ValueError("Expected an explicit upstream preference")
        with write(self.db):
            if enabled:
                self.db.execute("INSERT OR IGNORE INTO upstream_watch VALUES(1,?)",(int(now),))
            else:
                self.db.execute("DELETE FROM upstream_watch")

    def claim(self,now):
        if (due := self.current()) is None or due > now:
            return False
        with write(self.db):
            return bool(self.db.execute("UPDATE upstream_watch SET due=? WHERE due=?",
                                        (int(now)+86400,due)).rowcount)
