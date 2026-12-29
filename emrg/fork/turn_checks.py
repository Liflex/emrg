"""Small synthetic checks for cancellation, admission, and delivery."""
import asyncio
from contextlib import closing
from pathlib import PurePath
import sqlite3
from types import SimpleNamespace

from emrg.protocol import TaskRequest
from emrg.server.daemon import EmrgServer

from .turn_receipts import TurnReceipts, receipt_scope, terminal_outcome


async def check_cancel() -> bool:
    event = asyncio.Event()
    task = object()
    other_event = asyncio.Event()
    other_task = object()
    child_event = asyncio.Event()
    resolve = EmrgServer._cancel_target
    events = {"active": event, "other": other_event, "child": child_event}
    tasks = {"active": task, "other": other_task}
    child = resolve("child", "active", events, tasks, event, task)
    if not (
        resolve("idle", "active", events, tasks, event, task) == ("idle", None, None)
        and resolve("other", "active", events, tasks, event, task)
        == ("other", other_event, other_task)
        and resolve("other", "other", events, tasks, event, task)
        == ("other", other_event, other_task)
        and resolve(None, "active", events, tasks, event, task) == ("active", event, task)
        and resolve(None, "idle", events, tasks, event, task) == ("idle", None, None)
        and resolve(None, None, {}, {}, event, task) == ("", event, task)
        and child == ("child", child_event, None)
    ):
        return False

    request_cancel = EmrgServer._request_turn_cancel
    daemon = SimpleNamespace()
    _, signal, child_task = child
    request_cancel(daemon, child_task, signal)
    if not child_event.is_set() or event.is_set() or other_event.is_set():
        return False

    entered, finalizing, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    finished = False

    async def active_turn():
        nonlocal finished
        entered.set()
        try:
            await asyncio.Future()
        finally:
            finalizing.set()
            await release.wait()
            finished = True

    active = asyncio.create_task(active_turn())
    try:
        await entered.wait()
        request_cancel(daemon, active, event)
        if not active.cancelling():
            return False
        await finalizing.wait()
        request_cancel(daemon, active, event)
        release.set()
        await asyncio.gather(active, return_exceptions=True)
        return event.is_set() and active.cancelled() and finished
    finally:
        release.set()
        if not active.done():
            active.cancel()
            await asyncio.gather(active, return_exceptions=True)


async def _check_queue_delivery(receipts):
    from .native import DesktopServer, OrdinaryBatch, _ordinary_batch

    directory = PurePath("synthetic-queue")
    scope = receipt_scope(directory)
    history, echoes, attempts = [], [], []

    class MemoryDirectory:
        def resolve(self):
            return directory

    session = SimpleNamespace(
        session_id="synthetic", sandbox="workspace-write", _dir=directory,
        dir_path=MemoryDirectory(), append_message=history.append,
    )
    origin = object()
    rows = [dict(request_id=rid, prompt=rid, owner_input=True, tools=[])
            for rid in ("root", "same", "reader", "later")]
    for row in rows:
        rid = row["request_id"]
        if receipts.reserve(scope, rid, sandbox="read-only" if rid == "reader" else "workspace-write"):
            return False
    if not receipts.claim_delivery(scope, "root"):
        return False

    class MemoryInbox(DesktopServer):
        def __init__(self):
            self._turn_receipts = receipts
            self._owner_connections = {(session.dir_path, "same"): origin}

        def _touched_inbox_rows(self, current):
            return self._deliverable_inbox_rows(current, tuple(rows))

        def _history_has_request_id(self, current, rid):
            return any(row["request_id"] == rid for row in history)

        def _active_choice(self):
            return SimpleNamespace(vision=False)

        def _inbox_remove(self, current, rid):
            attempts.append(rid)
            return False  # Simulate the daemon returning after a transient write error.

        async def _broadcast(self, sid, frame):
            echoes.append(frame["request_id"])

        async def _broadcast_inbox(self, current):
            pass

    inbox = MemoryInbox()
    request = TaskRequest(id="root", session_id=session.session_id, cwd=str(directory),
                          prompt="root", sandbox="workspace-write", tools=[])
    request.owner_input = True
    batch = OrdinaryBatch(scope, session.session_id, request.id, request, {"root"})
    token = _ordinary_batch.set(batch)
    try:
        messages = []
        # The acknowledged root and subsequently injected row both remain in the inbox.
        first = await EmrgServer._inject_pending_messages(inbox, session, messages)
        again = await EmrgServer._inject_pending_messages(inbox, session, messages)
        next_row = inbox._next_touched(session)
        return (
            first == (1, False) and again == (0, False)
            and len(messages) == 1 and "same" in messages[0]["content"]
            and [row["request_id"] for row in history] == echoes == ["same"]
            and attempts == ["root", "same", "root", "same", "root", "same"]
            and batch.request_ids == {"root", "same"}
            and receipts.live[scope, "same"].waiters == {origin}
            and next_row is not None and next_row["request_id"] == "reader"
        )
    finally:
        _ordinary_batch.reset(token)


async def _check_revoked_queue(receipts):
    from .native import DesktopServer, OrdinaryBatch

    class LockedDirectory:
        def __fspath__(self):
            raise PermissionError("synthetic inbox lock")

    class ActiveSession(SimpleNamespace):
        @property
        def sandbox(self):
            return self._sandbox

    directory = PurePath("synthetic-revocation")
    scope = receipt_scope(directory)
    session = ActiveSession(session_id="synthetic", _sandbox="workspace-write",
                            dir_path=SimpleNamespace(resolve=lambda: directory),
                            _dir=LockedDirectory())
    settings = SimpleNamespace(dir_path=session.dir_path)
    settings.set_sandbox = lambda mode: setattr(settings, "sandbox", mode)
    request = TaskRequest(id="active", session_id=session.session_id, cwd=str(directory),
                          prompt="synthetic", sandbox="workspace-write", tools=[])
    batch = OrdinaryBatch(scope, session.session_id, request.id, request, {"active"},
                          session=session)
    for rid in ("active", "waiting"):
        if receipts.reserve(scope, rid, sandbox="workspace-write") is not None:
            return False
    if not receipts.claim_delivery(scope, "active"):
        return False
    notifications = []

    class LockedInbox(DesktopServer):
        def __init__(self):
            self._turn_receipts = receipts
            self._ordinary_turns = {scope: batch}

        async def _notify_ordinary(self, sid, settled, outcome):
            notifications.append((sid, tuple(settled), outcome))

        def _touched_inbox_rows(self, current):
            return [{"request_id": "waiting"}]

        def _warn_inbox_drop_failure(self):
            pass  # The lock is deliberate in this fixture.

    inbox = LockedInbox()
    inbox._set_session_sandbox(settings, "read-only")
    revoked = session.sandbox == request.sandbox == "read-only"
    inbox._set_session_sandbox(settings, "workspace-write")
    limited = (request.sandbox == "read-only"
               and receipts.live[scope, "waiting"].ceiling == "read-only")
    try:
        dropped = inbox._drop_touched(session)
    except OSError:
        return False
    await asyncio.sleep(0)  # Let the cancellation notification reach its sink.
    return (
        revoked and limited and dropped == 1
        and not inbox._deliverable_inbox_rows(session, [{"request_id": "waiting"}])
        and receipts.outcome(scope, "active") == "in_progress"
        and TurnReceipts(receipts.db).outcome(scope, "waiting") == "cancelled"
        and notifications == [(session.session_id, ("waiting",), "cancelled")]
    )


async def _check_stale_inbox_count(receipts):
    from emrg.server.inbox import _partition_touched
    from .native import DesktopServer

    directory = PurePath("synthetic-stale-inbox")
    scope = receipt_scope(directory)
    if receipts.reserve(scope, "rejected") is not None:
        return False
    receipts.finish(scope, ("rejected",), "interrupted")
    reopened = TurnReceipts(receipts.db)
    if reopened.reserve(scope, "waiting") is not None:
        return False
    rows = [dict(request_id="rejected", touched=True), dict(request_id="waiting", touched=True),
            dict(request_id="unmarked", touched=False)]
    session = SimpleNamespace(session_id="synthetic", dir_path=SimpleNamespace(resolve=lambda: directory))
    notified = []

    class MemoryInbox(DesktopServer):
        def __init__(self):
            self._turn_receipts = reopened

        def _touched_inbox_rows(self, current):
            return self._deliverable_inbox_rows(current, [row for row in rows if row["touched"]])

        def _rewrite_touched_inbox(self, current, *, count_request_ids=None):
            kept, count = _partition_touched([(row, "") for row in rows], count_request_ids)
            rows[:] = [row for row, _ in kept]
            return count

        async def _notify_ordinary(self, sid, settled, outcome):
            notified.extend((rid, outcome) for rid in settled)

    dropped = MemoryInbox()._drop_touched(session)
    await asyncio.sleep(0)
    return (
        dropped == 1 and [row["request_id"] for row in rows] == ["unmarked"]
        and not reopened.can_deliver(scope, "rejected")
        and notified == [("waiting", "cancelled")]
    )


async def check_replay() -> bool:
    with closing(sqlite3.connect(":memory:")) as db:
        receipts = TurnReceipts(db)
        if (not await _check_queue_delivery(receipts) or not await _check_revoked_queue(receipts)
                or not await _check_stale_inbox_count(receipts)):
            return False
        chat, other = b"synthetic-chat", b"synthetic-other-chat"
        request = "synthetic-request"
        if receipts.reserve(chat, request) is not None:
            return False
        if receipts.reserve(chat, request) != "in_progress" or not receipts.can_deliver(chat, request):
            return False
        receipts.finish(chat, (request,), terminal_outcome({"done": True, "timestamp": "synthetic"}))
        if receipts.reserve(chat, "interrupted") is not None:
            return False
        reopened = TurnReceipts(db)
        return (
            reopened.reserve(chat, request) == "completed"
            and not reopened.can_deliver(chat, request)
            and reopened.reserve(chat, "interrupted") == "interrupted"
            and not reopened.can_deliver(chat, "interrupted")
            and reopened.reserve(other, request) is None
            and reopened.reserve(chat, "fresh-id") is None
            and terminal_outcome({"done": True}) == "failed"
            and terminal_outcome({"done": True, "cancelled": True}) == "cancelled"
        )
