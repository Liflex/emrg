"""Small synthetic checks for the production cancellation and admission rules."""
import asyncio
from contextlib import closing
import sqlite3

from emrg.server.daemon import EmrgServer

from .turn_receipts import TurnReceipts, terminal_outcome


async def check_cancel() -> bool:
    event = asyncio.Event()
    task = object()
    other_event = asyncio.Event()
    other_task = object()
    resolve = EmrgServer._cancel_target
    events = {"active": event, "other": other_event}
    tasks = {"active": task, "other": other_task}
    return (
        resolve("idle", "active", events, tasks, event, task) == ("idle", None, None)
        and resolve("other", "active", events, tasks, event, task)
        == ("other", other_event, other_task)
        and resolve(None, "active", events, tasks, event, task) == ("active", event, task)
        and resolve(None, "", {}, {}, event, task) == ("", event, task)
    )


async def check_replay() -> bool:
    with closing(sqlite3.connect(":memory:")) as db:
        receipts = TurnReceipts(db)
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
