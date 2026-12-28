"""Durable, installation-local scheduling and budgets for initiative work."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .state import component


_DIRECTIONS = ("defect", "improvement", "capability")
_PRIORITY = ("risk", *_DIRECTIONS)
_STATES = ("queued", "running", "waiting", "finished", "revoked")
_DEFAULT_LIMITS = {
    "idle_seconds": 300,
    "interval_seconds": 21_600,
    "lease_seconds": 900,
    "variant_seconds": 900,
    "variants": 2,
    "candidates": 1,
    "calls": 20,
    "tokens": 100_000,
}
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,255}")
_WAIT_REASONS = {
    "budget", "unbounded", "route", "review", "reconcile", "chat", "sources", "expired", "crash",
}


def _integer(value):
    return type(value) is int and 0 <= value < 2**53


def _label(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable() and bool(value.strip())


def _route(value):
    if not _label(value):
        return False
    parts = value.split(" / ")
    return len(parts) == 2 and all(part and part == part.strip() for part in parts)


def _source(value):
    return isinstance(value, str) and _SOURCE.fullmatch(value) is not None


def _array(values, check):
    if not isinstance(values, (list, tuple)) or not all(check(value) for value in values):
        raise ValueError("Invalid initiative list")
    return list(dict.fromkeys(values))


class RevokedSources(ValueError):
    """All submitted sources have been revoked."""


class Queue:
    def __init__(self, root: Path, installation: str, *, note_objectives=None):
        self.installation = component(installation)
        self._busy_sample = None
        self._note_objectives = note_objectives
        folder = Path(root) / self.installation
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "initiative.sqlite3"
        with self._connect(create=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                db.execute("CREATE TABLE settings (installation TEXT PRIMARY KEY, body TEXT NOT NULL)")
                db.execute("""CREATE TABLE jobs (
                    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL, topic TEXT NOT NULL, sources TEXT NOT NULL,
                    urgent INTEGER NOT NULL, owner INTEGER NOT NULL, state TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0, lease TEXT, generation INTEGER, deadline INTEGER,
                    variants INTEGER NOT NULL DEFAULT 0, variant_deadline INTEGER,
                    progress TEXT NOT NULL DEFAULT '{}', reason TEXT NOT NULL DEFAULT '',
                    model_dispatch TEXT, seal_dispatch TEXT
                )""")
                db.execute("CREATE UNIQUE INDEX one_research ON jobs(state) WHERE state='running'")
                db.execute("CREATE INDEX job_topic ON jobs(kind, topic)")
                db.execute("CREATE TABLE revoked (source TEXT PRIMARY KEY)")
                state = dict(mode="off", directions=[], routes=[], profile_revision="", authorized=False,
                             generation=None, high_water=0, idle_since=0, busy=False, next_at=0,
                             slots=0, crashes=0, hold="", calls=0, tokens=0, candidates=0,
                             limits=_DEFAULT_LIMITS)
                db.execute("INSERT INTO settings VALUES (?, ?)", (self.installation, json.dumps(state)))
                db.execute("PRAGMA user_version=3")
            elif version not in (1, 2, 3) or not db.execute(
                "SELECT 1 FROM settings WHERE installation=?", (self.installation,)
            ).fetchone():
                raise ValueError("Incompatible initiative installation or schema")
            elif version < 3:
                if version == 1:
                    db.execute("ALTER TABLE jobs ADD COLUMN model_dispatch TEXT")
                    db.execute("UPDATE jobs SET model_dispatch=json_extract(progress, '$.model_intent')")
                db.execute("ALTER TABLE jobs ADD COLUMN seal_dispatch TEXT")
                db.execute("UPDATE jobs SET seal_dispatch=json_extract(progress, '$.seal_intent')")
                db.execute("PRAGMA user_version=3")

    @contextmanager
    def _connect(self, *, create=False):
        mode = "rwc" if create else "rw"
        with closing(sqlite3.connect(self.path.resolve().as_uri() + f"?mode={mode}", uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @contextmanager
    def _transaction(self):
        with self._connect() as db:
            row = db.execute("SELECT body FROM settings WHERE installation=?", (self.installation,)).fetchone()
            if row is None:
                raise ValueError("Initiative installation binding changed")
            state = json.loads(row["body"])
            yield db, state
            body = json.dumps(state)
            if body != row["body"]:
                db.execute("UPDATE settings SET body=? WHERE installation=?", (body, self.installation))

    @staticmethod
    def _release(db, state, reason, *, job_id=None):
        db.execute("""UPDATE jobs SET state=?, reason=?, lease=NULL, generation=NULL,
                      deadline=NULL, variant_deadline=NULL WHERE state='running' AND (? IS NULL OR id=?)""",
                   (state, reason, job_id, job_id))

    @staticmethod
    def _record_crash(state):
        state["crashes"] += 1
        if state["crashes"] >= 2:
            state["hold"] = "crashes"

    def _advance(self, db, state, now):
        previous = state["high_water"]
        if now < previous:
            return False
        if now // 86_400 > previous // 86_400:
            state.update(calls=0, tokens=0, candidates=0)
        state["high_water"] = now
        if db.execute("SELECT 1 FROM jobs WHERE state='running' AND deadline<=?", (now,)).fetchone():
            self._release(db, "waiting", "expired")
            state["next_at"] = now + state["limits"]["interval_seconds"]
            self._record_crash(state)
            return False
        return True

    def _sample(self, db, state, now, generation):
        current = state["generation"]
        if current is not None and generation < current:
            return None
        ready = self._advance(db, state, now)
        if generation != current:
            self._release(db, "waiting", "generation")
            state["generation"] = generation
        return ready

    @staticmethod
    def _same_budget_day(state, now, generation):
        previous = state["high_water"]
        return (generation == state["generation"] and previous <= now
                and now // 86_400 == previous // 86_400)

    @staticmethod
    def _blocked(state):
        if state["hold"]:
            return state["hold"]
        if state["mode"] != "auto":
            return state["mode"]
        if not state["directions"]:
            return "direction"
        if not state["routes"]:
            return "route"
        if not state["authorized"]:
            return "profile"
        if state["busy"] and state["high_water"] == state["idle_since"]:
            return "chat"
        return ""

    @staticmethod
    def _budget(state):
        limits = state["limits"]
        return state["calls"] < limits["calls"] and state["tokens"] < limits["tokens"]

    def configure(self, mode, directions, routes, profile_revision, now, *, limits=None):
        if mode not in ("off", "local", "auto") or not _integer(now):
            raise ValueError("Invalid initiative configuration")
        if not _label(profile_revision) and not (profile_revision == "" and mode != "auto"):
            raise ValueError("Invalid initiative profile revision")
        directions = _array(directions, _DIRECTIONS.__contains__)
        routes = _array(routes, _route)
        if not routes and mode == "auto":
            raise ValueError("Initiative auto mode requires an allowed route")
        if limits is None:
            limits = {}
        if not isinstance(limits, dict) or any(
            key not in _DEFAULT_LIMITS or not _integer(value)
            or (key in ("lease_seconds", "variant_seconds") and value == 0)
            for key, value in limits.items()
        ):
            raise ValueError("Invalid initiative limits")
        with self._transaction() as (db, state):
            self._advance(db, state, now)
            config = dict(mode=mode, directions=directions, routes=routes, profile_revision=profile_revision,
                          authorized=mode == "auto", limits={**state["limits"], **limits})
            if any(state[key] != value for key, value in config.items()):
                self._release(db, "waiting", "configuration")
                if mode == "auto" and state["mode"] != "auto":
                    state["idle_since"] = state["high_water"]
                state.update(config)

    def sync(self, now, generation, profile_revision, *, busy):
        """Refresh trusted controller inputs before claims, calls, and effects."""
        if not _integer(now) or not _integer(generation) or type(busy) is not bool:
            raise ValueError("Invalid initiative controller sample")
        if not isinstance(profile_revision, str):
            raise ValueError("Invalid initiative profile revision")
        with self._transaction() as (db, state):
            previous = state["high_water"]
            continuous_busy = busy and state["busy"] and state["idle_since"] == previous
            same_state = (profile_revision == state["profile_revision"]
                          and self._same_budget_day(state, now, generation))
            if same_state and (continuous_busy or (state["hold"] and busy == state["busy"])):
                if continuous_busy:
                    last_busy = self._last_busy(state, previous)
                    self._busy_sample = (generation, state["idle_since"], max(last_busy, now))
                return False
            if (state["busy"] and profile_revision == state["profile_revision"]
                    and generation == state["generation"] and now < self._last_busy(state, previous)):
                return False
            current = self._sample(db, state, now, generation)
            if current is None:
                return False
            if profile_revision != state["profile_revision"]:
                state["authorized"] = False
                self._release(db, "waiting", "profile")
            if busy:
                state.update(busy=True, idle_since=state["high_water"])
                self._release(db, "waiting", "chat")
                self._busy_sample = (generation, state["idle_since"], state["idle_since"])
            elif now >= state["high_water"]:
                if state["busy"]:
                    state["idle_since"] = self._last_busy(state, now)
                state["busy"] = False
                self._busy_sample = None
            return current and not self._blocked(state)

    def _last_busy(self, state, fallback):
        # A reopened controller without an idle transition starts a fresh idle period.
        sample = self._busy_sample
        if sample is not None and sample[:2] == (state["generation"], state["idle_since"]):
            return sample[2]
        return fallback

    def submit(self, kind, topic, sources, *, urgent=False, owner=False):
        if kind not in _PRIORITY or not _label(topic) or type(urgent) is not bool or type(owner) is not bool:
            raise ValueError("Invalid initiative submission")
        sources = _array(sources, _source)
        if not sources:
            raise ValueError("Initiative needs a current source")
        with self._transaction() as (db, _):
            sources = [source for source in sources if not db.execute(
                "SELECT 1 FROM revoked WHERE source=?", (source,)
            ).fetchone()]
            if not sources:
                raise RevokedSources("Initiative needs a current source")
            matches = db.execute("SELECT * FROM jobs WHERE kind=? AND topic=? ORDER BY sequence DESC", (kind, topic))
            for row in matches:
                previous = json.loads(row["sources"])
                if row["state"] in ("queued", "running", "waiting"):
                    merged = list(dict.fromkeys([*previous, *sources]))
                    if merged != previous:
                        self._release(db, "waiting", "sources", job_id=row["id"])
                        db.execute("UPDATE jobs SET sources=?, progress='{}' WHERE id=?",
                                   (json.dumps(merged), row["id"]))
                    db.execute("UPDATE jobs SET urgent=max(urgent, ?), owner=max(owner, ?) WHERE id=?",
                               (urgent, owner, row["id"]))
                    return row["id"]
                if row["state"] == "finished" and set(sources).issubset(previous):
                    return row["id"]
            job_id = uuid4().hex
            db.execute("INSERT INTO jobs(id,kind,topic,sources,urgent,owner,state) VALUES (?,?,?,?,?,?,'queued')",
                       (job_id, kind, topic, json.dumps(sources), urgent, owner))
            return job_id

    def reconcile_note_sources(self, objectives):
        with self._transaction() as (db, _):
            return self._reconcile_note_sources(db, objectives)

    def _reconcile_note_sources(self, db, objectives):
        rows = db.execute("""SELECT id,kind,topic,state,sources FROM jobs
            WHERE EXISTS (SELECT 1 FROM json_each(jobs.sources) WHERE value GLOB 'note:*')""").fetchall()
        jobs = [(row, _array(json.loads(row["sources"]), _source)) for row in rows]
        submitted = {source for _, sources in jobs for source in sources if source.startswith("note:")}
        matched = {source for row, sources in jobs for source in sources
                   if objectives.get(source) == (row["kind"], row["topic"])}
        revoked = set()
        for row, sources in jobs:
            if row["state"] not in ("queued", "waiting", "running"):
                continue
            stale = {source for source in sources if source.startswith("note:")
                     and objectives.get(source) != (row["kind"], row["topic"])}
            if not stale:
                continue
            revoked.update(stale - matched)
            self._replace_sources(db, row["id"], [source for source in sources if source not in stale])
        db.executemany("INSERT OR IGNORE INTO revoked VALUES (?)", ((source,) for source in sorted(revoked)))
        return submitted

    def claim(self, now: int, generation: int) -> dict | None:
        if not _integer(now) or not _integer(generation):
            raise ValueError("Invalid initiative claim sample")
        with self._transaction() as (db, state):
            if state["hold"] and self._same_budget_day(state, now, generation):
                return None
            if state["busy"] and now - self._last_busy(state, now) < max(1, state["limits"]["idle_seconds"]):
                return None
            if state["mode"] != "auto" or not self._sample(db, state, now, generation):
                return None
            limits = state["limits"]
            if (self._blocked(state) or not self._budget(state) or now < state["next_at"]
                    or now - state["idle_since"] < limits["idle_seconds"]
                    or db.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone()):
                return None
            if self._note_objectives is not None:
                self._reconcile_note_sources(db, self._note_objectives())
            # Risks and urgent work retain priority even in a slot reserved for new ideas.
            directions = state["directions"]
            eligible = (*directions, "risk") if "defect" in directions else directions
            params = {name: name if name in eligible else "" for name in _PRIORITY}
            params["idea_slot"] = (state["slots"] + 1) % 5 == 0
            row = db.execute("""SELECT * FROM jobs
                WHERE state IN ('queued','waiting') AND kind IN (:risk,:defect,:improvement,:capability)
                ORDER BY CASE WHEN kind='risk' THEN 0 WHEN urgent THEN 1
                              WHEN :idea_slot AND kind='capability' THEN 2 WHEN owner THEN 3
                              WHEN kind='defect' THEN 4 WHEN kind='improvement' THEN 5 ELSE 6 END,
                         CASE WHEN state='queued' THEN 0 ELSE 1 END, attempt, sequence LIMIT 1""", params).fetchone()
            if row is None:
                return None
            lease, attempt = uuid4().hex, row["attempt"] + 1
            deadline = now + limits["lease_seconds"]
            progress = json.loads(row["progress"])
            if row["model_dispatch"] is not None:
                # Resetting a source or authority checkpoint cannot resolve an unknown send.
                progress["model_intent"] = row["model_dispatch"]
            if row["seal_dispatch"] is not None:
                progress["seal_intent"] = row["seal_dispatch"]
            db.execute("""UPDATE jobs SET state='running', attempt=?, lease=?, generation=?, deadline=?, reason='',
                          progress=? WHERE id=?""", (attempt, lease, generation, deadline, json.dumps(progress), row["id"]))
            state["slots"] += 1
            state["next_at"] = now + limits["interval_seconds"]
            return dict(id=row["id"], kind=row["kind"], topic=row["topic"], sources=json.loads(row["sources"]),
                        attempt=attempt, generation=generation, lease=lease, deadline=deadline,
                        progress=progress)

    def _current(self, db, state, job, route=None):
        if (self._blocked(state) or (route is not None and route not in state["routes"])
                or not isinstance(job, dict) or not isinstance(job.get("id"), str)
                or not isinstance(job.get("lease"), str) or not _integer(job.get("generation"))
                or not _integer(job.get("attempt")) or job["generation"] != state["generation"]):
            return None
        row = db.execute("""SELECT * FROM jobs WHERE id=? AND lease=? AND attempt=? AND generation=?
                            AND state='running' AND deadline>?""",
                         (job["id"], job["lease"], job["attempt"], job["generation"], state["high_water"])).fetchone()
        if row is None:
            return None
        direction = "defect" if row["kind"] == "risk" else row["kind"]
        if (direction not in state["directions"] or job.get("kind") != row["kind"]
                or job.get("topic") != row["topic"] or job.get("sources") != json.loads(row["sources"])):
            return None
        return row

    def valid(self, job: dict, *, route=None) -> bool:
        with self._transaction() as (db, state):
            return self._current(db, state, job, route) is not None

    def reserve(self, job: dict, tokens: int | None, *, route=None, dispatch=None) -> bool:
        if not _integer(tokens) or tokens == 0 or (dispatch is not None and not _label(dispatch)):
            return False
        with self._transaction() as (db, state):
            row = self._current(db, state, job, route)
            if row is None or (route is None and len(state["routes"]) != 1):
                return False
            if not self._budget(state) or state["tokens"] + tokens > state["limits"]["tokens"]:
                return False
            if dispatch is not None:
                previous = json.loads(row["progress"])
                if (row["model_dispatch"] is not None or row["seal_dispatch"] is not None
                        or job.get("progress") != previous):
                    return False
                cost = previous.get("model_cost", {"calls": 0, "tokens": 0})
                progress = {**previous, "model_intent": dispatch,
                            "model_cost": {"calls": cost["calls"] + 1, "tokens": cost["tokens"] + tokens}}
                db.execute("UPDATE jobs SET progress=?, model_dispatch=? WHERE id=?",
                           (json.dumps(progress), dispatch, job["id"]))
            state["calls"] += 1
            state["tokens"] += tokens
        if dispatch is not None:
            job["progress"] = progress
        return True

    def renew(self, job: dict) -> bool:
        with self._transaction() as (db, state):
            row = self._current(db, state, job)
            if row is None:
                return False
            deadline = state["high_water"] + state["limits"]["lease_seconds"]
            if row["variant_deadline"] is not None:
                deadline = min(deadline, row["variant_deadline"])
            db.execute("UPDATE jobs SET deadline=? WHERE id=?", (deadline, row["id"]))
        job["deadline"] = deadline
        return True

    def variant(self, job: dict) -> bool:
        with self._transaction() as (db, state):
            row = self._current(db, state, job)
            limits = state["limits"]
            if row is None or row["variants"] >= limits["variants"]:
                return False
            variant_deadline = state["high_water"] + limits["variant_seconds"]
            deadline = min(variant_deadline, state["high_water"] + limits["lease_seconds"])
            db.execute("UPDATE jobs SET variants=variants+1, variant_deadline=?, deadline=? WHERE id=?",
                       (variant_deadline, deadline, row["id"]))
        job["deadline"] = deadline
        return True

    def candidate(self, job: dict, *, seal=None) -> bool:
        if seal is not None and not _label(seal):
            return False
        with self._transaction() as (db, state):
            row = self._current(db, state, job)
            if row is None or state["candidates"] >= state["limits"]["candidates"]:
                return False
            if seal is not None:
                previous = json.loads(row["progress"])
                if (row["seal_dispatch"] is not None or row["model_dispatch"] is not None
                        or job.get("progress") != previous):
                    return False
                progress = {**previous, "seal_intent": seal}
                db.execute("UPDATE jobs SET progress=?, seal_dispatch=? WHERE id=?",
                           (json.dumps(progress), seal, job["id"]))
            state["candidates"] += 1
        if seal is not None:
            job["progress"] = progress
        return True

    def finish_seal(self, job: dict, sealed: dict) -> bool:
        with self._transaction() as (db, state):
            row = self._current(db, state, job)
            if (row is None or sealed.get("status") != "ok" or row["seal_dispatch"] is None
                    or sealed.get("revision") != row["seal_dispatch"]
                    or job.get("progress") != json.loads(row["progress"])):
                return False
            progress = {**job["progress"], "sealed": sealed}
            progress.pop("seal_intent")
            body = json.dumps(progress, allow_nan=False)
            db.execute("UPDATE jobs SET progress=?, seal_dispatch=NULL WHERE id=?", (body, job["id"]))
        job["progress"] = json.loads(body)
        return True

    def checkpoint(self, job: dict, progress: dict) -> bool:
        if not isinstance(progress, dict):
            return False
        with self._transaction() as (db, state):
            row = self._current(db, state, job)
            if (row is None or job.get("progress") != json.loads(row["progress"])
                    or progress.get("model_intent") != row["model_dispatch"]
                    or progress.get("seal_intent") != row["seal_dispatch"]):
                return False
            try:
                body = json.dumps(progress, allow_nan=False)
            except (TypeError, ValueError, RecursionError):
                return False
            db.execute("UPDATE jobs SET progress=? WHERE id=?", (body, job["id"]))
        job["progress"] = json.loads(body)
        return True

    def discard_model_dispatch(self, job: dict, dispatch: str) -> None:
        """Retire a known completed send by ID, even after its lease was revoked."""
        with self._transaction() as (db, _):
            removed = db.execute("""UPDATE jobs SET model_dispatch=NULL,
                                    progress=json_remove(progress, '$.model_intent')
                                    WHERE id=? AND model_dispatch=?""", (job["id"], dispatch)).rowcount
        if removed and job["progress"].get("model_intent") == dispatch:
            job["progress"].pop("model_intent")

    def _complete(self, job, reason, *, terminal):
        if not _label(reason):
            return False
        with self._transaction() as (db, state):
            if not self._current(db, state, job):
                return False
            self._release(db, "finished" if terminal else "waiting", reason, job_id=job["id"])
            if not terminal and reason == "crash":
                self._record_crash(state)
            else:
                state["crashes"] = 0
            return True

    def finish(self, job: dict, reason: str) -> bool:
        return self._complete(job, reason, terminal=True)

    def wait(self, job: dict, reason: str) -> bool:
        return self._complete(job, reason, terminal=False)

    def _replace_sources(self, db, job_id, remaining):
        self._release(db, "waiting", "sources", job_id=job_id)
        db.execute("""UPDATE jobs SET sources=?, progress='{}', reason='sources',
                      state=CASE WHEN ? THEN state ELSE 'revoked' END WHERE id=?""",
                   (json.dumps(remaining), bool(remaining), job_id))

    def revoke(self, source: str) -> None:
        if not _source(source):
            raise ValueError("Invalid initiative source")
        with self._transaction() as (db, _):
            db.execute("INSERT OR IGNORE INTO revoked VALUES (?)", (source,))
            rows = db.execute("""SELECT id, sources FROM jobs
                                 WHERE EXISTS (SELECT 1 FROM json_each(jobs.sources) WHERE value=?)""",
                              (source,)).fetchall()
            for row in rows:
                self._replace_sources(db, row["id"], [item for item in json.loads(row["sources"]) if item != source])

    def stop(self) -> None:
        with self._transaction() as (db, state):
            state["hold"] = "stopped"
            self._release(db, "waiting", "stopped")

    def resume(self) -> None:
        with self._transaction() as (_, state):
            if state["hold"]:
                state.update(hold="", crashes=0, next_at=state["high_water"])

    def status(self, *, profile_revision=None) -> dict:
        with self._transaction() as (db, state):
            jobs = dict.fromkeys(_STATES, 0)
            jobs.update(db.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state"))
            reason = self._blocked(state)
            paused = bool(reason and reason not in ("off", "local"))
            if not reason and not self._budget(state):
                reason, paused = "budget", True
            if not reason:
                row = db.execute("SELECT reason FROM jobs WHERE state='waiting' ORDER BY sequence LIMIT 1").fetchone()
                if row:
                    reason = row["reason"] if row["reason"] in _WAIT_REASONS else "waiting"
            result = dict(mode=state["mode"], directions=state["directions"], routes=state["routes"],
                          calls=state["calls"], tokens=state["tokens"], paused=paused, reason=reason,
                          jobs=jobs, limits=state["limits"])
            if profile_revision is not None:
                result["routes_confirmed"] = state["authorized"] and state["profile_revision"] == profile_revision
            return result
