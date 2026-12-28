"""Scheduler integration for local diagnostic work orders."""
import asyncio
from contextlib import suppress
from dataclasses import asdict
from hashlib import sha256
import hmac
import json
import re
from secrets import token_bytes
import sqlite3
import subprocess
import sys
from time import monotonic, time

from bootstrap.authority import Authority

from . import observations
from .initiative import Queue, RevokedSources
from .journal import write
from .routes import delegation_pool, resolve
from .self_checks import SelfChecks


_MAX_LIMITS = dict(calls=20, tokens=100_000, candidates=1, variants=2, variant_seconds=900)
_WAIT = {"budget", "unbounded", "route", "review", "reconcile"}
_LOCAL_ERRORS = (OSError, sqlite3.Error, ValueError)
_DEPENDENCY_EPISODES = 3
_OBJECTIVES = (
    ("defect", "restore", r"(?=.*(?:поруч|замет|задач|note|work[- ]order))"
                           r"(?=.*(?:потер|восстанов|исчез|пропал|missing|lost|restore))"),
    ("improvement", "freshness", r"свежест|повторн\S*\s+чтени|freshness|repeat\S*\s+read"),
    ("capability", "dependency", r"зависимост|dependenc"),
)


def clock():
    return int(time())


def _routes(runtime):
    try:
        background = resolve(runtime.profiles, "background")
    except ValueError:
        return "", {}
    return f"{background.provider} / {background.model}", delegation_pool(runtime.profiles, background)


def route_pool(runtime):
    return _routes(runtime)[1]


def profile_revision(runtime):
    return _profile_revision(*_routes(runtime))


def _profile_revision(background, pool):
    # Bind local settings, including both effective and default effort and key
    # references. The digest is internal to the controller and queue.
    payload = [background, {label: asdict(route) for label, route in pool.items()}]
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class InitiativeRuntime:
    def __init__(self, runtime):
        self.runtime = runtime
        self.task = None
        self.job = None
        self.collector = None
        self.collect_after = 0
        self.self_checks = SelfChecks()
        self.self_checks_generation = None
        self.observation_epoch = 0
        self.binding = None
        self.hold = ""
        self.active = False
        self.notes_healthy = runtime.notes is not None
        self.note_sources_ready = False
        self.terminal_notes = set()
        self.authority = Authority(runtime.root)
        self.authority_sample = None
        self.route_snapshot_key = token_bytes(32)
        try:
            self.queue = Queue(runtime.root, "local", note_objectives=self._claim_note_objectives)
            self.observing = self.queue.status()["mode"] != "off"
        except _LOCAL_ERRORS:
            self.queue = None
            self.observing = False
        runtime.db.execute("""CREATE TABLE IF NOT EXISTS initiative_note_sources (
            number INTEGER PRIMARY KEY, version INTEGER NOT NULL, project TEXT NOT NULL
        )""")

    def _sample_authority(self, mode):
        try:
            revision, stopped = self.authority.status()
        except _LOCAL_ERRORS:
            self.hold = "authority_stopped"
            return
        sample = revision, mode == "auto"
        if sample != self.authority_sample:
            if mode == "auto":
                with self.queue._transaction() as (db, state):
                    previous = state.get("authority_revision", -1)
                    if revision < previous:
                        self.hold = "authority_stopped"
                        return
                    if revision != previous:
                        # Revoke the lease and its saved votes without refunding consumed budgets.
                        self.queue._release(db, "waiting", "stopped")
                        db.execute("UPDATE jobs SET progress='{}' WHERE state IN ('queued','waiting')")
                        state["authority_revision"] = revision
            if any(card["source"] == "initiative" for card in self.runtime.cards.all()):
                self.cards_layer().invalidate_authority(revision)
            self.authority_sample = sample
        self.hold = "authority_stopped" if stopped else ""

    def cards_layer(self):
        from .initiative_cards import InitiativeCards
        delivery = self.runtime.delivery
        if delivery.initiative is None:
            self.runtime.control.initiative = delivery.initiative = InitiativeCards(self.runtime)
        return delivery.initiative

    def invalidate_cards(self, reason):
        if any(c["source"] == "initiative" for c in self.runtime.cards.all()):
            self.cards_layer().invalidate(reason)

    def status(self):
        background, pool = _routes(self.runtime)
        revision = _profile_revision(background, pool)
        if self.queue is None:
            return dict(mode="off", directions=[], routes=[], available=list(pool), background=background,
                        route_snapshot="", routes_confirmed=False,
                        observations=[], calls=0, tokens=0, jobs={}, limits={}, paused=True,
                        reason="unavailable")
        status = self.queue.status(profile_revision=revision)
        if self.hold:
            status.update(paused=True, reason=self.hold)
        if (not self.notes_healthy and status["mode"] == "auto" and not self.hold
                and status["reason"] not in {"stopped", "profile", "crashes"}):
            status.update(paused=True, reason="unavailable")
        return dict(status, available=sorted(pool), background=background, route_snapshot=self._route_snapshot(revision),
                    observations=observations.recent(self.runtime.root) if status["mode"] != "off" else [])

    def _route_snapshot(self, revision):
        return hmac.digest(self.route_snapshot_key, revision.encode("ascii"), "sha256").hex()

    def handle(self, request):
        self.refresh()
        if self.queue is None:
            return dict(status="unavailable")
        action = request.get("action")
        if action == "stop":
            self.queue.stop()
        elif action == "resume":
            if self.hold:
                return dict(status="unavailable", initiative=self.status())
            self.queue.resume()
        elif action == "configure":
            result = self._configure(request)
            if result != "ok":
                return dict(status=result)
        elif action != "status":
            return dict(status="invalid")
        self.refresh()
        return dict(status="ok", initiative=self.status())

    def _configure(self, request):
        mode = request.get("mode")
        routes = request.get("routes")
        limits = request.get("limits")
        background, pool = _routes(self.runtime)
        revision = _profile_revision(background, pool)
        if mode == "auto" and not background:
            return "needs_model"
        if mode == "auto" and request.get("route_snapshot") != self._route_snapshot(revision):
            return "stale"
        if not isinstance(routes, list) or (mode == "auto" and any(
                not isinstance(r, str) or r not in pool for r in routes)):
            return "invalid"
        if limits is not None and (not isinstance(limits, dict) or any(
            type(value) is not int or (key in _MAX_LIMITS and value > _MAX_LIMITS[key])
            for key, value in limits.items()
        )):
            return "invalid"
        previously = self.queue.status()
        now = clock()
        try:
            self.queue.configure(mode, request.get("directions"), routes, revision, now, limits=limits)
        except ValueError:
            return "invalid"
        self.refresh()
        if self.queue is None:
            return "unavailable"
        configured = self.queue.status()
        if any(configured[key] != previously[key] for key in ("mode", "routes", "directions", "limits")):
            self.invalidate_cards("initiative_configuration_changed")
        self.observing = False
        if "off" in (mode, previously["mode"]):
            self.observation_epoch += 1
        try:
            if previously["mode"] == "off" and mode != "off":
                # If shutdown interrupted a previous disable, drop its old cursor.
                observations.configure(self.runtime.root, "off", now)
            observations.configure(self.runtime.root, mode, now)
            if "off" in (mode, previously["mode"]) and self._has_launch_failures():
                with write(self.runtime.db):
                    self.runtime.db.execute("DELETE FROM launcher_failures")
        except _LOCAL_ERRORS:
            self.queue.stop()
            self.refresh()
            return "unavailable"
        self.observing = mode != "off"
        self.collect_after = 0
        return "ok"

    def _busy(self):
        runtime = self.runtime
        return bool(runtime.quit or runtime.pending_switch or runtime.activity.draining
                    or any(kind != "initiative" for kind in runtime.activity.live.values())
                    or runtime.db.execute("SELECT 1 FROM messages LEFT JOIN jobs USING(rid) "
                                          "WHERE state IS NULL OR state IN ('queued','started') LIMIT 1").fetchone())

    def _sample(self, *, busy=False, mode=None):
        if self.queue is None:
            return False
        runtime = self.runtime
        active = runtime.journal.current()
        self.active = active["generation"] == runtime.generation and active["phase"] == "running"
        mode = mode if mode is not None else self.queue.status()["mode"]
        self._sample_authority(mode)
        if mode != "auto":
            return False
        return self.queue.sync(clock(), active["generation"], profile_revision(runtime),
                               busy=bool(busy or self._busy() or not self.active or self.hold
                                         or not self.notes_healthy))

    def current(self, job, *, route=None):
        try:
            return (self._sample() and self.active and not self.hold and self.notes_healthy
                    and job["generation"] == self.runtime.generation
                    and (route is None or route in route_pool(self.runtime))
                    and self.queue.valid(job, route=route))
        except _LOCAL_ERRORS:
            self._fail_closed()
            return False

    def review_allowed(self):
        if self.queue is None:
            return False
        try:
            status = self.queue.status()
            self._sample_authority(status["mode"])
        except _LOCAL_ERRORS:
            self._fail_closed()
            return False
        if self.hold:
            return False
        self.notes_healthy = self._reconcile_notes()
        return (self.active and self.notes_healthy and status["mode"] == "auto"
                and status["reason"] not in {"stopped", "profile", "crashes"})

    def refresh(self, *, busy=False):
        if self.queue is None:
            return False
        try:
            status = self.queue.status()
            ready = self._sample(busy=busy, mode=status["mode"])
            if status["mode"] == "auto":
                status = self.queue.status()
            if self.task and not self.task.done() and (not ready or not self.queue.valid(self.job)):
                self.task.cancel()
        except _LOCAL_ERRORS:
            self._fail_closed()
            return False
        reason = self.hold or {"stopped": "initiative_stopped",
                               "profile": "initiative_profile_changed"}.get(status["reason"], "")
        if not self.active:
            reason = reason or "initiative_generation_changed"
        binding = (self.runtime.journal.current()["generation"], profile_revision(self.runtime), reason)
        if binding != self.binding:
            if self.binding is not None and binding[0] != self.binding[0]:
                reason = "initiative_generation_changed"
            if reason:
                self.invalidate_cards(reason)
            self.binding = binding
        return ready

    def _fail_closed(self):
        self.runtime.initiatives = self.queue = None
        self.observing = False
        if self.task and not self.task.done():
            self.task.cancel()
        self.invalidate_cards("initiative_unavailable")

    def _revoke_note(self, number, *, terminal):
        runtime = self.runtime
        source = runtime.db.execute("SELECT version FROM initiative_note_sources WHERE number=?",
                                    (number,)).fetchone()
        if source and self.queue is not None:
            self.queue.revoke(f"note:{number}:{source[0]}")
        if terminal and self.queue is not None:
            self.queue.revoke(f"missing:{number}")
        if any(c["source"] == "initiative" for c in runtime.cards.all()):
            self.cards_layer().revoke_basis(number)
        if self.queue is None:
            return  # Keep the mapping for revocation after the queue recovers.
        with write(runtime.db):
            runtime.db.execute("DELETE FROM initiative_note_sources WHERE number=?", (number,))
        if terminal:
            self.terminal_notes.add(number)

    def _allows_note_priority(self):
        if self.queue is None:
            return False
        status = self.queue.status(profile_revision=profile_revision(self.runtime))
        return status["mode"] == "auto" and status["routes_confirmed"]

    def owner_priority(self, project, request):
        try:
            allowed = self._allows_note_priority()
        except _LOCAL_ERRORS:
            self._fail_closed()
            allowed = False
        return self.runtime.notes.act(project, request, priority_objective=self._objective if allowed else None)

    def note_action(self, request, reply):
        if reply.get("status") != "ok":
            return
        action = request["action"]
        if action not in ("delete", "cancel", "forbid", "defer", "append", "now"):
            return
        note = reply.get("note")
        if action not in ("delete", "now") and (not note or note["version"] != request["version"] + 1):
            return  # A replay can return a newer note.
        self.note_sources_ready = False
        self.refresh()
        if action in ("delete", "cancel", "forbid", "defer", "append"):
            self._revoke_note(request["id"], terminal=action in ("delete", "cancel", "forbid"))
        self.notes_healthy = self._reconcile_notes()
        self.refresh()

    @staticmethod
    def _objective(text):
        text = " ".join(text.split())
        return next(((kind, topic) for kind, topic, pattern in _OBJECTIVES
                     if text.casefold() == topic or re.search(pattern, text, re.IGNORECASE)), None)

    def _note_intents(self):
        if self.runtime.notes is None:
            return {}
        objectives = [(kind, topic) for kind, topic, _ in _OBJECTIVES]
        return {number: (project, version, objective)
                for project, number, version, objective in self.runtime.notes.priority_intents()
                if objective in objectives}

    @staticmethod
    def _note_objectives(intents):
        return {f"note:{number}:{version}": objective
                for number, (_, version, objective) in intents.items()}

    def _claim_note_objectives(self):
        return self._note_objectives(self._note_intents())

    def _submit_note(self, source, objective):
        with suppress(RevokedSources):
            self.queue.submit(*objective, [source], owner=True, urgent=True)

    def _reconcile_notes(self):
        runtime = self.runtime
        self.note_sources_ready = False
        if runtime.notes is None or self.queue is None:
            return False
        try:
            missing, terminal_receipts = observations.receipt_mismatches(runtime.notes)
            states = runtime.notes.recover()
            states.update(dict.fromkeys(missing - self.terminal_notes, "missing"))
            states.update(terminal_receipts)
            terminal = set(terminal_receipts)
            intents = {number: intent for number, intent in self._note_intents().items()
                       if states.get(number) == "prioritized"}
            mappings = {number: (project, version) for number, project, version in runtime.db.execute(
                "SELECT number, project, version FROM initiative_note_sources ORDER BY number"
            )}
            for number in sorted(mappings.keys() - terminal):
                if number not in intents or intents[number][1] != mappings[number][1]:
                    self._revoke_note(number, terminal=False)
            for number in sorted(terminal - self.terminal_notes):
                self._revoke_note(number, terminal=True)
            objectives = self._note_objectives(intents)
            submitted = self.queue.reconcile_note_sources(objectives)
            allowed = self._allows_note_priority()
            if allowed:
                additions = [(number, version, project) for number, (project, version, _) in intents.items()
                             if mappings.get(number) != (project, version)]
                if additions:
                    with write(runtime.db):
                        runtime.db.executemany("INSERT OR REPLACE INTO initiative_note_sources VALUES(?,?,?)",
                                               additions)
                # Finished jobs are historical evidence of a submission for this version.
                for source, objective in objectives.items():
                    if source not in submitted:
                        self._submit_note(source, objective)
            runtime.note_states = states
        except _LOCAL_ERRORS:
            return False
        self.note_sources_ready = allowed
        return True

    def _has_launch_failures(self):
        return self.runtime.db.execute("SELECT 1 FROM sqlite_master WHERE name='launcher_failures'").fetchone()

    def _collect_launch_failures(self, now):
        if not self._has_launch_failures():
            return
        runtime = self.runtime
        consumed = []
        for event_id, version, recorded in runtime.db.execute("SELECT id,version,recorded FROM launcher_failures"):
            if (recorded <= now - 7 * 86400 or observations.emit(runtime.root, dict(
                    component="launcher", operation="start", outcome="error", event_id=event_id,
                    version=version if version != "initial" else "unknown", now=recorded))):
                consumed.append((event_id,))
        if consumed:
            with write(runtime.db):
                runtime.db.executemany("DELETE FROM launcher_failures WHERE id=?", consumed)

    async def _collect_self_checks(self):
        runtime = self.runtime
        generation, epoch = runtime.generation, self.observation_epoch
        if (not self.observing or not self.active or runtime.quit
                or self.self_checks_generation == generation):
            return
        self.self_checks_generation = generation
        failures = await self.self_checks.run()
        if (failures and self.observing and self.active and not runtime.quit
                and (runtime.generation, self.observation_epoch) == (generation, epoch)):
            version = runtime.observation_revision
            if not observations.emit_self_checks(
                runtime.root, failures, generation=generation,
                version="unknown" if version == "initial" else version, now=clock(),
            ):
                runtime.errors.append("observations / unavailable")

    async def _collect(self):
        runtime = self.runtime
        now = clock()
        self.notes_healthy = self._reconcile_notes()
        self._collect_launch_failures(now)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", observations.__file__, "--root", str(runtime.root),
            "--source", "all", "--now", str(now), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=10)
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if process.returncode:
            raise OSError("Observation collector failed")
        report = json.loads(stdout)
        if not isinstance(report, dict) or type(report.get("pending")) is not bool:
            raise ValueError("Invalid observation collector result")
        if report["pending"]:
            self.collect_after = 0
        if report.get("mode") in ("local", "auto"):
            await self._collect_self_checks()
        if self.queue is None or self.queue.status()["mode"] != "auto" or not self.notes_healthy:
            return
        for number, state in runtime.note_states.items():
            if state == "missing" and number not in self.terminal_notes:
                with suppress(RevokedSources):
                    self.queue.submit("defect", "restore", [f"missing:{number}"])
        for row in observations.recent(runtime.root):
            if (row["component"], row["operation"], row["outcome"]) != ("app", "read", "success"):
                continue
            source = [f"observation:{row['id']}"]
            episodes, operations = row["episodes"], row["operations"]
            if episodes + row["repeats"] > operations:
                self.queue.submit("improvement", "freshness", source)
            if (row["version"] == runtime.observation_revision and not row["gap"]
                    and episodes >= _DEPENDENCY_EPISODES and operations >= 2 * episodes):
                self.queue.submit("capability", "dependency", source)
        self.refresh()

    def _start_collector(self):
        if self.collector and not self.collector.done():
            return
        if monotonic() < self.collect_after or not self.observing:
            return
        self.collect_after = monotonic() + 30

        async def collect():
            try:
                await self._collect()
            except (*_LOCAL_ERRORS, TimeoutError):
                self.runtime.errors.append("observations / unavailable")

        self.collector = asyncio.create_task(collect())
        self.runtime.running.add(self.collector)
        self.collector.add_done_callback(self.runtime.running.discard)

    def tick(self):
        if self.queue is None:
            return
        ready = self.refresh()
        if self.queue is None:
            return
        self._start_collector()
        if not ready or self.task and not self.task.done():
            return
        if not self.note_sources_ready:
            self.notes_healthy = self._reconcile_notes()
            if not self.notes_healthy:
                return
        try:
            job = self.queue.claim(clock(), self.runtime.generation)
        except _LOCAL_ERRORS:
            self.notes_healthy = False
            self.note_sources_ready = False
            return
        if job:
            self.job = job
            self.task = self.runtime.spawn("initiative", lambda: self._run(job))

    async def _run(self, job):
        try:
            from .initiative_cycle import investigate

            self.notes_healthy = self._reconcile_notes()
            if not self.current(job):
                return
            if not self.cards_layer().goal_allowed(job):
                self.queue.finish(job, "goal_forbidden")
                return
            result = await investigate(self.runtime, job)
            self.notes_healthy = self._reconcile_notes()
            if not self.current(job):
                return
            if result.get("wait") in _WAIT:
                self.queue.wait(job, result["wait"])
                self.runtime.errors.append("initiative / " + result.get("reason", result["wait"]))
                return
            if result.get("proposal") is not None and self.cards_layer().stage(job, result) is None:
                self.queue.wait(job, "review")
                self.runtime.errors.append("initiative / proposal_not_staged")
                return
            self.queue.finish(job, result.get("reason", "done"))
        except Exception as exc:
            if self.current(job):
                self.queue.wait(job, "crash")
            self.runtime.errors.append("initiative / " + type(exc).__name__)

    async def close(self):
        self.refresh(busy=True)
        tasks = [task for task in (self.task, self.collector) if task and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
