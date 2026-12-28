"""An explicitly requested repeat, one slot at a time, without catch-up bursts."""
import json
from uuid import uuid4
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
    """Only controller ticks claim slots. Legacy watches stay daily and model-free."""
    def __init__(self,db):
        self.db = db
        db.execute("CREATE TABLE IF NOT EXISTS upstream_watch("
                   "id INTEGER PRIMARY KEY CHECK(id=1), due INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS upstream_preferences("
                   "id INTEGER PRIMARY KEY REFERENCES upstream_watch(id) ON DELETE CASCADE,"
                   "hours INTEGER NOT NULL, ai INTEGER NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS upstream_comparison(
                      id INTEGER PRIMARY KEY REFERENCES upstream_watch(id) ON DELETE CASCADE,
                      ticket TEXT NOT NULL, cid TEXT, version INTEGER, generation INTEGER)""")
        # Remain effective when an older controller clears the selection on rollback.
        db.execute("""CREATE TRIGGER IF NOT EXISTS revoke_upstream_model AFTER DELETE ON choices
                      WHEN OLD.scope='background' BEGIN UPDATE upstream_preferences SET ai=0; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS revoke_upstream_watch AFTER DELETE ON upstream_watch
                      BEGIN DELETE FROM upstream_preferences; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS forget_upstream_comparison AFTER DELETE ON choices
                      WHEN OLD.scope='background' BEGIN DELETE FROM upstream_comparison; END""")
        self.epoch = 0

    def current(self):
        row = self.db.execute("SELECT due FROM upstream_watch WHERE id=1").fetchone()
        return row[0] if row else None

    def options(self):
        row = self.db.execute("SELECT hours,ai FROM upstream_preferences JOIN upstream_watch USING(id) "
                              "WHERE id=1").fetchone()
        return (row[0], bool(row[1])) if row else (24, False)

    def enable(self, enabled, now, *, hours=None, ai=None):
        if not isinstance(enabled,bool) or (ai is not None and type(ai) is not bool):
            raise ValueError("Expected an explicit upstream preference")
        if hours is not None and (type(hours) is not int or hours not in (3,6,12,24)):
            raise ValueError("Unsupported interval")
        with write(self.db):
            if not enabled or ai is False:
                self.clear_comparison()
            if not enabled:
                self.db.execute("DELETE FROM upstream_preferences")
                self.db.execute("DELETE FROM upstream_watch")
            else:
                previous, allowed = self.options()
                interval = hours or previous
                if self.current() is None:
                    self.db.execute("INSERT INTO upstream_watch VALUES(1,?)",(int(now),))
                elif interval != previous:
                    self.db.execute("UPDATE upstream_watch SET due=?", (int(now)+interval*3600,))
                self.db.execute("INSERT OR REPLACE INTO upstream_preferences VALUES(1,?,?)",
                                (interval, allowed if ai is None else ai))
        self.epoch += 1

    def claim(self,now):
        if (due := self.current()) is None or due > now:
            return None
        with write(self.db):
            interval, _ = self.options()
            if not self.db.execute("UPDATE upstream_watch SET due=? WHERE due=?",
                                   (int(now)+interval*3600,due)).rowcount:
                return None
            # Invalidate the previous result at claim, even if fetching never starts.
            ticket = uuid4().hex
            self.db.execute("INSERT OR REPLACE INTO upstream_comparison(id,ticket) VALUES(1,?)", (ticket,))
            return ticket

    def clear_comparison(self):
        with write(self.db):
            self.db.execute("DELETE FROM upstream_comparison")

    def remember_comparison(self, ticket, card, generation):
        with write(self.db):
            self.db.execute("UPDATE upstream_comparison SET cid=?,version=?,generation=? WHERE ticket=?",
                            (card["id"], card["version"], generation, ticket))

    def take_review(self):
        if not self.options()[1] or not self.db.execute(
                "SELECT 1 FROM upstream_comparison WHERE cid IS NOT NULL").fetchone():
            return None
        with write(self.db):
            if not self.options()[1]:
                return None
            row = self.db.execute("SELECT cid,version,generation FROM upstream_comparison "
                                  "WHERE cid IS NOT NULL").fetchone()
            if row:
                # Consume the slot before dispatch. A failure retries at the next comparison.
                self.clear_comparison()
                return (*row, self.epoch)
        return None
