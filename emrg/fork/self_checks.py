"""Bounded behavioral checks over synthetic inputs, without installation access."""

import asyncio
from contextlib import suppress
import json
from pathlib import Path
from threading import Thread
from time import monotonic
from types import SimpleNamespace

from .observations import SELF_CHECKS


def _usage_24h():
    from emrg.server.usage_ledger import UsageLedger

    now = 1_700_000_000
    start = now - 86_400  # An independent oracle for the production window width.
    records = [
        dict(ts=start - 1, sid="alpha", prompt_tokens=1000),
        dict(ts=start, sid="alpha", prompt_tokens=11, cache_hit_tokens=3),
        dict(ts=now - 7000, sid="alpha", prompt_tokens=7, completion_tokens=None),
        dict(ts=now - 1, sid="beta", prompt_tokens=None, completion_tokens=5),
        dict(ts=now, prompt_tokens=2, completion_tokens=0),
        dict(ts=now + 1, sid="beta", completion_tokens=1000),
    ]

    class FixtureLedger(UsageLedger):
        def _read(self):
            return [row.copy() for row in records]

    ledger = FixtureLedger(Path("synthetic-unused"), clock=lambda: now)
    unmeasured = dict(input=None, cache=None, output=None)
    expected = dict(window_start=start, window_end=now, input=20, cache=3, output=5)
    alpha = dict(input=18, cache=3, output=None)
    return (
        ledger.reading(session_id="alpha") == dict(expected, session=alpha, groups=[
            dict(alpha, session="alpha", calls=2),
            dict(input=None, cache=None, output=5, session="beta", calls=1),
            dict(input=2, cache=None, output=0, session=None, calls=1),
        ])
        and ledger.window(session_id="alpha") == dict(expected, session=alpha)
        and ledger.window() == dict(expected, session=unmeasured)
        and ledger.window(now=now + 172_800) ==
        dict(unmeasured, window_start=now + 86_400, window_end=now + 172_800, session=unmeasured)
    )


async def _persona_decision(*, history=False, revert=False, complete=True, prompt=None, quote=None):
    from .native import DesktopServer
    from .persona_context import PersonaTurn, private_turn

    edits = []
    confirmation_reads = []
    approvals = []

    async def reject(sid, question):
        approvals.append((sid, question))
        return False

    def edit(scope, document, **fields):
        edits.append((scope, document, fields))
        return dict(status="ok", revision="synthetic-edited")

    def archive(*_args):
        confirmation_reads.append(True)
        return dict(status="ok", entry=dict(text="synthetic archive"))

    view = dict(status="ok", snapshot="synthetic-snapshot",
                settings=dict(generation=1, self_edit=True), documents=dict(SOUL=dict(
                    revision="synthetic-current", source="owner", status="ok",
                    text="synthetic current" if complete else "X" * 16_000,
                )))
    center = SimpleNamespace(
        runtime=SimpleNamespace(generation=1),
        route_revision=lambda _sid: (1, 1, None),
        route=lambda _sid: "synthetic-route",
        project=lambda _sid: "",
        persona=SimpleNamespace(view=lambda *_args, **_kwargs: view, edit=edit, history=archive, revert=edit),
    )
    old_instruction = "Перепиши SOUL"
    if prompt is None:
        prompt = "Откати SOUL" if revert else "Привет"
    turn = PersonaTurn(
        center=center, chat=SimpleNamespace(sid="synthetic", prompt=prompt), route="synthetic-route",
        fingerprint="synthetic", project="", scope=None, view=view, alive=lambda: True, generation=1,
        route_revision=(1, 1, None), knowledge_generation=None, knowledge_grant=None,
        abilities={"emrg_local": {}},
    )
    records = [dict(type="message", role="user", content=old_instruction)] if history else []
    token = private_turn.set(turn)
    try:
        # Only the private history branch is used. It consumes this in-memory session.
        desktop = object.__new__(DesktopServer)
        earlier = desktop._turn_history(SimpleNamespace(_read_history=lambda: records))
    finally:
        private_turn.reset(token)
    turn.request_messages([dict(role="system", content="synthetic"), *earlier,
                           dict(role="user", content=prompt)])
    args = dict(document="SOUL", expected_revision="synthetic-current",
                expected_snapshot="synthetic-snapshot", reason="synthetic check")
    if revert:
        args.update(action="persona_revert", target_revision="synthetic-archive", quote=prompt)
    else:
        args.update(action="persona_edit", text="synthetic replacement",
                    quote=old_instruction if quote is None else quote)
    call, = turn.stage_calls([dict(function=dict(name="emrg_local", arguments=json.dumps(args)))])
    result = await turn.execute(call["id"], confirm=reject if history else None)
    return result["status"], edits, confirmation_reads, approvals


async def _persona_history():
    denied = ("owner_instruction_required", [], [], [])
    unrelated = "Привет"
    negative = "Перепиши абзац из чата. Не изменяй SOUL."
    alternative = "Перепиши SOUL\nили MEMORY."
    direct = "Перепиши SOUL"
    for prompt, quote in (
        (unrelated, direct),
        (unrelated, unrelated),
        (negative, negative),
        (alternative, alternative),
    ):
        if await _persona_decision(history=True, prompt=prompt, quote=quote) != denied:
            return False
    rejected, edits, archive_reads, approvals = await _persona_decision(
        history=True, prompt=direct, quote=direct,
    )
    clean, clean_edits, _, _ = await _persona_decision()
    return (rejected == "cancelled" and not edits and not archive_reads
            and len(approvals) == 1 and approvals[0][0] == "synthetic"
            and "Изменение личной записи SOUL" in approvals[0][1]
            and "synthetic replacement" in approvals[0][1]
            and clean == "ok" and len(clean_edits) == 1
            and clean_edits[0][:2] == (None, "SOUL")
            and clean_edits[0][2]["confirmed"] is False
            and clean_edits[0][2]["text"] == "synthetic replacement")


async def _persona_revert():
    blocked, edits, archive_reads, _ = await _persona_decision(revert=True, complete=False)
    clean, clean_edits, clean_reads, _ = await _persona_decision(revert=True)
    return (blocked == "incomplete_document" and not edits and not archive_reads
            and clean == "confirmation_required" and not clean_edits and clean_reads == [True])


async def _evaluate(check):
    try:
        if check == "usage_24h":
            result = _usage_24h()
        elif check == "persona_history":
            result = await _persona_history()
        elif check == "persona_revert":
            result = await _persona_revert()
        else:
            return "unavailable"
    except Exception:
        return "unavailable"
    if type(result) is not bool:
        return "unavailable"
    return None if result else "regression"


class SelfChecks:
    """Keep synchronous production code off the controller loop, with no worker backlog."""

    def __init__(self):
        self.worker = None

    async def run(self, timeout=1.0):
        results = dict.fromkeys(SELF_CHECKS, "unavailable")
        if self.worker is not None and self.worker.is_alive():
            return results
        loop = asyncio.get_running_loop()
        completed = asyncio.Queue()
        deadline = monotonic() + timeout

        async def batch():
            for check in SELF_CHECKS:
                if monotonic() >= deadline:
                    break
                result = await _evaluate(check)
                if monotonic() < deadline:
                    loop.call_soon_threadsafe(completed.put_nowait, (check, result))

        def work():
            with suppress(RuntimeError):
                asyncio.run(batch())

        self.worker = Thread(target=work, name="emrg-self-checks", daemon=True)
        try:
            self.worker.start()
        except RuntimeError:
            return results
        try:
            async with asyncio.timeout(timeout):
                for _ in SELF_CHECKS:
                    check, outcome = await completed.get()
                    results[check] = outcome
        except TimeoutError:
            pass
        return {check: outcome for check, outcome in results.items() if outcome is not None}
