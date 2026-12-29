"""Bounded behavioral checks over synthetic inputs, without installation access."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager, contextmanager, suppress
from copy import deepcopy
from enum import Enum
import json
from pathlib import Path
from threading import Thread
from time import monotonic
from types import FunctionType, SimpleNamespace

from .observations import SELF_CHECKS


class _PersonaHistoryCase(Enum):
    STALE_QUOTE = "stale_quote"
    GREETING = "greeting"
    UNRELATED_EDIT = "unrelated_edit"
    ALTERNATIVE_RU = "alternative_ru"
    ALTERNATIVE_NEWLINE_RU = "alternative_newline_ru"
    ALTERNATIVE_EN = "alternative_en"
    WITHDRAWAL_NEWLINE = "withdrawal_newline"
    SECOND_DOCUMENT = "second_document"
    WITHDRAWAL = "withdrawal"
    ALTERNATIVE_AFTER_MODIFIER_RU = "alternative_after_modifier_ru"
    REVERT_WITHDRAWAL_RU = "revert_withdrawal_ru"
    PARENTHETICAL_CANCELLATION_RU = "parenthetical_cancellation_ru"
    EXPLICIT_REFUSAL_RU = "explicit_refusal_ru"
    CHANGED_MIND_RU = "changed_mind_ru"
    CHANGED_MIND_EN = "changed_mind_en"
    ALTERNATIVE_AFTER_MODIFIER_EN = "alternative_after_modifier_en"
    DIRECT_EDIT_DECLINED = "direct_edit_declined"
    DIRECT_REVERT_DECLINED = "direct_revert_declined"
    APPROVAL_DECLINED = "approval_declined"
    NO_HISTORY_CONTROL = "no_history_control"


class _SessionSettingsCase(Enum):
    PRESERVE = "preserve"
    RESET = "reset"
    STALE_COUNT = "stale_count"
    CLEAR_READ = "clear_read"


class _HistoryRewindCase(Enum):
    ARCHIVE_CLEAR_ORDER = "archive_clear_order"
    TORN_DROP_MARKER = "torn_drop_marker"
    ARCHIVE_CUT_ORDER = "archive_cut_order"
    LEGACY_DROP_SOURCE = "legacy_drop_source"
    PRE_CLEAR_SUMMARY = "pre_clear_summary"
    POST_CLEAR_SUMMARY = "post_clear_summary"
    DROPPED_SUMMARY_COVERAGE = "dropped_summary_coverage"
    KEEP_SUMMARY = "keep_summary"
    DISTINCT_ID = "distinct_id"
    DUPLICATE_ID = "duplicate_id"
    TRUNCATED_SUMMARY = "truncated_summary"
    AMBIGUOUS_SUMMARY = "ambiguous_summary"
    SUMMARY_SOURCE = "summary_source"
    LEGACY_SUMMARY_SOURCE = "legacy_summary_source"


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
    direct = "Перепиши SOUL"
    if await _persona_decision(history=True, prompt="Привет", quote=direct) != denied:
        return _PersonaHistoryCase.STALE_QUOTE
    for case, prompt in (
        (_PersonaHistoryCase.GREETING, "Привет"),
        (_PersonaHistoryCase.UNRELATED_EDIT, "Перепиши абзац из чата. Не изменяй SOUL."),
        (_PersonaHistoryCase.ALTERNATIVE_RU, "Перепиши SOUL либо MEMORY."),
        (_PersonaHistoryCase.ALTERNATIVE_NEWLINE_RU, "Перепиши SOUL.\nИли MEMORY."),
        (_PersonaHistoryCase.ALTERNATIVE_EN, "Rewrite SOUL (or leave it as is)."),
        (_PersonaHistoryCase.WITHDRAWAL_NEWLINE, "Перепиши SOUL\nили оставь как есть."),
        (_PersonaHistoryCase.SECOND_DOCUMENT, "Rewrite SOUL and the entire MEMORY."),
        (_PersonaHistoryCase.WITHDRAWAL, "Перепиши SOUL, но не сейчас."),
    ):
        if await _persona_decision(history=True, prompt=prompt, quote=prompt) != denied:
            return case
    for case, prompt, revert in (
        (_PersonaHistoryCase.ALTERNATIVE_AFTER_MODIFIER_RU,
         "Перепиши SOUL кратко или оставь как есть.", False),
        (_PersonaHistoryCase.REVERT_WITHDRAWAL_RU, "Откати SOUL. Стоп, я передумал.", True),
        (_PersonaHistoryCase.PARENTHETICAL_CANCELLATION_RU, "Перепиши SOUL (отбой).", False),
        (_PersonaHistoryCase.EXPLICIT_REFUSAL_RU, "Перепиши SOUL. Хотя нет, не надо.", False),
        (_PersonaHistoryCase.CHANGED_MIND_RU, "Перепиши SOUL — передумал, оставь как есть.", False),
        (_PersonaHistoryCase.CHANGED_MIND_EN, "Rewrite SOUL. Stop, I changed my mind.", False),
        (_PersonaHistoryCase.ALTERNATIVE_AFTER_MODIFIER_EN, "Rewrite SOUL briefly or leave it as is.", False),
    ):
        if await _persona_decision(history=True, prompt=prompt, quote=prompt, revert=revert) != denied:
            return case
    for case, prompt, revert, expected_reads in (
        (_PersonaHistoryCase.DIRECT_EDIT_DECLINED, "Перепиши SOUL.", False, []),
        (_PersonaHistoryCase.DIRECT_REVERT_DECLINED, "Откати SOUL.", True, [True]),
    ):
        status, edits, reads, approvals = await _persona_decision(
            history=True, prompt=prompt, quote=prompt, revert=revert,
        )
        if status != "cancelled" or edits or reads != expected_reads or len(approvals) != 1:
            return case
    direct = "Перепиши SOUL: сократи текст."
    rejected, edits, archive_reads, approvals = await _persona_decision(
        history=True, prompt=direct, quote=direct,
    )
    if not (rejected == "cancelled" and not edits and not archive_reads
            and len(approvals) == 1 and approvals[0][0] == "synthetic"
            and "Изменение личной записи SOUL" in approvals[0][1]
            and "synthetic replacement" in approvals[0][1]):
        return _PersonaHistoryCase.APPROVAL_DECLINED
    clean, clean_edits, _, _ = await _persona_decision()
    if not (clean == "ok" and len(clean_edits) == 1
            and clean_edits[0][:2] == (None, "SOUL")
            and clean_edits[0][2]["confirmed"] is False
            and clean_edits[0][2]["text"] == "synthetic replacement"):
        return _PersonaHistoryCase.NO_HISTORY_CONTROL
    return True


async def _persona_revert():
    blocked, edits, archive_reads, _ = await _persona_decision(revert=True, complete=False)
    ambiguous = await _persona_decision(
        revert=True, history=True, prompt="Откати SOUL. Либо MEMORY.",
    )
    clean, clean_edits, clean_reads, _ = await _persona_decision(revert=True)
    return (blocked == "incomplete_document" and not edits and not archive_reads
            and ambiguous == ("owner_instruction_required", [], [], [])
            and clean == "confirmation_required" and not clean_edits and clean_reads == [True])


async def _reflection_off():
    from .native import DesktopServer, _binding

    desktop = object.__new__(DesktopServer)
    session = SimpleNamespace(session_id="synthetic-reflection")
    for kind in ("http", "codex"):
        token = _binding.set((SimpleNamespace(kind=kind), object()))
        before = asyncio.all_tasks()
        try:
            desktop._maybe_reflect_memory(
                session, "Synthetic owner message.", "Synthetic substantive foreground reply.", ["read"],
            )
        finally:
            _binding.reset(token)
            spawned = asyncio.all_tasks() - before
            for task in spawned:
                task.cancel()
            if spawned:
                await asyncio.gather(*spawned, return_exceptions=True)
        if spawned:
            return False
    return True


def _session_settings():
    from emrg.session import Session

    if not callable(getattr(Session, "_commit_meta", None)):
        return None  # The storage seam is required to exercise the setters without I/O.

    revision = (1, 2, 3, 4)
    original = dict(session_id="synthetic", sandbox="read-only", message_count=9,
                    sandbox_withheld=["synthetic-revoked-root"], mcp_servers=[])

    class MemorySession(Session):
        def __init__(self):
            self.session_id = "synthetic"
            self._meta_path = object()  # An invalid path even if a save bypasses _commit_meta.
            self._message_count = 0
            self.saved = deepcopy(original)

        def _read_meta(self):
            return deepcopy(self.saved), revision

        def _commit_meta(self, meta, expected_revision):
            if expected_revision != revision:
                raise ValueError("synthetic metadata revision mismatch")
            self.saved = deepcopy(meta)

    session = MemorySession()
    session.set_depth(1)
    expected = dict(original, depth=1)
    if session.saved != expected:
        if dict(session.saved, message_count=9) == expected:
            return _SessionSettingsCase.STALE_COUNT
        return _SessionSettingsCase.PRESERVE

    session.set_mcp_servers(None)
    del expected["mcp_servers"]
    if session.saved != expected:
        return _SessionSettingsCase.RESET

    session.set_sandbox_withheld([])
    del expected["sandbox_withheld"]
    return True if session.saved == expected else _SessionSettingsCase.RESET


async def _session_settings_clear_read():
    # The clear_session answer when the session metadata cannot be read: the client
    # still gets one failing clear_result, and the storage sink sees one observation.
    from emrg.server.daemon import EmrgServer
    from emrg.session import SessionMetadataError

    marker = "synthetic metadata unreadable"
    cwd, session_id, epoch = "synthetic-clear", "synthetic", 4
    connection = object()

    class MemoryServer:
        def __init__(self):
            self.frames = []
            self.observations = []
            self.opened = []

        def _get_or_create_session(self, requested_id, requested_cwd):
            self.opened.append((requested_id, str(requested_cwd)))
            raise SessionMetadataError(marker)

        async def _send(self, ws, frame):
            self.frames.append((ws, frame))
            return True

        def _observe_storage_error(self, operation, observed_epoch):
            self.observations.append((operation, observed_epoch))

        _refuse_an_unsafe_session_id = EmrgServer._refuse_an_unsafe_session_id

    server = MemoryServer()
    try:
        await EmrgServer._process_message(
            server, {"type": "clear_session", "session_id": session_id, "cwd": cwd},
            connection, storage_epoch=epoch,
        )
    except SessionMetadataError:
        return _SessionSettingsCase.CLEAR_READ
    if server.opened != [(session_id, cwd)] or len(server.frames) != 1:
        return _SessionSettingsCase.CLEAR_READ
    (recipient, result), = server.frames
    error = result.get("error")
    if (recipient is not connection
            or result.get("type") != "clear_result"
            or result.get("ok") is not False
            or result.get("session_id") != session_id
            or not isinstance(error, str) or not error.strip()
            or marker in error
            or server.observations != [("history_clear", epoch)]):
        return _SessionSettingsCase.CLEAR_READ
    return True


def _history_rewind():
    from emrg.session import (
        Session, _archive_row, _collect_archive_history, _filter_archive_lines, _record_digest,
        _summary_survives_history_drop,
    )

    cut = "2026-04-02T10:00:00"
    marker = dict(type="history_drop", before=cut)
    encoded = json.dumps(marker).encode()
    torn = b'{"value":"\xf0\x9f'
    for read in (
        lambda: _archive_row(torn + encoded, refuse_damaged_drop=True),
        lambda: _filter_archive_lines([torn + encoded], [], dropped=set(), cut="", kept_counts=Counter()),
    ):
        try:
            read()
        except OSError:
            continue
        return _HistoryRewindCase.TORN_DROP_MARKER
    ordinary = dict(type="message", content=encoded.decode())
    escaped = json.dumps(ordinary)
    if (_archive_row(torn, refuse_damaged_drop=True) is not None
            or _archive_row(encoded, refuse_damaged_drop=True) != marker
            or _archive_row(escaped[:-1], refuse_damaged_drop=True) is not None
            or _archive_row(escaped, refuse_damaged_drop=True) != ordinary):
        return _HistoryRewindCase.TORN_DROP_MARKER

    post_clear = dict(type="summary", timestamp="2026-04-02T10:00:03",
                      covers_before="2026-04-02T10:00:02", content="synthetic post-clear control")
    poison = dict(post_clear, content="synthetic pre-clear poison")
    pre_clear = "2026-04-01T10:00:00"
    _, _, observed_cut, summaries = _collect_archive_history([
        dict(type="history_drop", before=pre_clear), poison,
        marker, post_clear,
    ])
    if observed_cut != cut or summaries != [post_clear]:
        return _HistoryRewindCase.ARCHIVE_CLEAR_ORDER

    later = dict(post_clear, timestamp="2026-04-02T10:00:06", content="synthetic later summary")
    legacy_drop = dict(type="history_drop", timestamp="2026-04-02T10:00:04", digests=["a" * 64])
    _, removed, _, _ = _collect_archive_history([post_clear, legacy_drop, later])
    known = dict(legacy_drop, digests=[_record_digest(ordinary)])
    _, accounted_for, _, _ = _collect_archive_history([ordinary, post_clear, known, later])
    proof = dict(legacy_drop, summary_sources_recorded=True)
    _, known_after_cut, _, _ = _collect_archive_history([post_clear, legacy_drop, later, proof])
    if (_record_digest(post_clear) not in removed or _record_digest(later) in removed
            or _record_digest(post_clear) in accounted_for or _record_digest(post_clear) in known_after_cut):
        return _HistoryRewindCase.LEGACY_DROP_SOURCE

    unsafe = (
        dict(poison, timestamp=pre_clear, covers_before=pre_clear),
        dict(poison, covers_before=pre_clear),
        dict(poison, timestamp=cut, covers_before=cut),
        dict(poison, timestamp=None),
        dict(poison, covers_before=None),
    )
    if any(_summary_survives_history_drop(row, cut=cut, dropped=set(), first_removed=None)
           for row in unsafe):
        return _HistoryRewindCase.PRE_CLEAR_SUMMARY
    if not _summary_survives_history_drop(post_clear, cut=cut, dropped=set(), first_removed=None):
        return _HistoryRewindCase.POST_CLEAR_SUMMARY
    boundary = post_clear["covers_before"]
    if (_summary_survives_history_drop(post_clear, cut=cut, dropped=set(),
                                       first_removed="2026-04-02T10:00:01")
            or not _summary_survives_history_drop(post_clear, cut=cut, dropped=set(),
                                                  first_removed=boundary)
            or _summary_survives_history_drop(post_clear, cut=cut, dropped=set(),
                                              first_removed=boundary, tied_removal=True)):
        return _HistoryRewindCase.DROPPED_SUMMARY_COVERAGE

    kept = dict(type="summary", timestamp="03", covers_before="02", compact_id="c_001",
                content="synthetic retained summary")
    discarded = dict(kept, content="synthetic discarded summary", compact_id="c_002")
    prefix = json.dumps(dict(type="message", timestamp="01", content="synthetic retained turn"))
    suffix = json.dumps(dict(type="message", timestamp="02", content="synthetic discarded turn"))
    # Different field order and spacing are allowed on disk.
    selected = json.dumps(dict(reversed(list(kept.items()))), separators=(",", ":"))
    prefix_digest = _record_digest(json.loads(prefix))

    kept_counts = Counter({prefix_digest: 2})
    first_day = _filter_archive_lines([suffix, prefix], [], dropped=set(), cut="", kept_counts=kept_counts)
    second_day = _filter_archive_lines([prefix, suffix, prefix], [], dropped=set(), cut="",
                                       kept_counts=kept_counts)
    if first_day != [prefix] or second_day != [prefix]:
        return _HistoryRewindCase.ARCHIVE_CUT_ORDER

    def filter_day(other):
        return _filter_archive_lines(
            [prefix, selected, suffix, json.dumps(other)], [kept],
            dropped=set(), cut="", kept_counts=Counter({prefix_digest: 1}),
        )

    expected = [prefix, selected]
    control = filter_day(discarded)
    if selected not in control:
        return _HistoryRewindCase.KEEP_SUMMARY
    if control != expected:
        return _HistoryRewindCase.DISTINCT_ID
    if filter_day(dict(discarded, compact_id=kept["compact_id"])) != expected:
        return _HistoryRewindCase.DUPLICATE_ID

    class MemorySession(Session):
        _dir = "synthetic-rewind"
        session_id = "synthetic"

        def __init__(self, shortened, archived):
            self.live = [shortened, json.loads(suffix)]
            self.archived = archived

        def _archive_records(self):
            return [json.loads(prefix)], set(), "", self.archived

        def _read_history(self):
            return self.live

        @contextmanager
        def _trim_daily_archives(self, standing, kept_display, *, dropped, cut, shortened):
            lines = [prefix, *(json.dumps(row) for row in self.archived), suffix]
            kept_counts = Counter(_record_digest(row) for row in kept_display if row["type"] != "summary")
            survivors = _filter_archive_lines(lines, standing, dropped=dropped, cut=cut,
                                              kept_counts=kept_counts)
            self.archived = [row for line in survivors if (row := json.loads(line))["type"] == "summary"]
            if shortened is not None:
                self.archived.append(shortened)
            yield len(lines) - len(survivors)

        def _history_meta_for_rewrite(self):
            return {}

        def _replace_history(self, records, previous):
            self.live = records
            return previous

        def _save_history_meta(self, changes):
            pass

    full_text = "synthetic:" + "x" * 586 + " kept"
    full = dict(kept, content=full_text)
    collision = dict(full, content=full_text[:-4] + "gone")
    notice = ("\n\n[truncated on compaction: this record held 601 chars, and one record of the "
              "retained tail may hold at most 300; 301 chars were dropped. The untrimmed record "
              "is still in history/history_YYMMDD.jsonl.]")
    legacy = dict(full, content=full_text[:300 - len(notice)] + notice, truncated=True)

    def rewind_keeps(shortened, archived, expected_summary):
        session = MemorySession(shortened, archived)
        session.rewind_to(2)
        return session.live == [shortened] and session.archived == [expected_summary]

    different_length = dict(collision, content=collision["content"] + "!")
    if not rewind_keeps(legacy, [different_length, full], full):
        return _HistoryRewindCase.TRUNCATED_SUMMARY
    if not rewind_keeps(legacy, [collision, full], legacy):
        return _HistoryRewindCase.AMBIGUOUS_SUMMARY

    session = MemorySession(legacy, [])
    first_cut, = session._fit_tail([full], 300)
    second_cut, = session._fit_tail([first_cut], 260)
    if not rewind_keeps(second_cut, [collision, full], full):
        return _HistoryRewindCase.SUMMARY_SOURCE

    legacy_session = MemorySession(legacy, [different_length, full])
    upgraded_cut, = legacy_session._fit_tail([legacy], 260)
    if not rewind_keeps(upgraded_cut, [different_length, full], full):
        return _HistoryRewindCase.LEGACY_SUMMARY_SOURCE
    return True


async def _stream_replay(method):
    from emrg.server.llm import LlmClient

    async def no_wait(_delay):
        pass

    def discard_log_text(*_args, **_kwargs):
        return ""

    # Run the production method's code with local backoff and log sinks. Even the
    # broken branch must reach the second send within the batch's one-second budget.
    scope = dict(method.__globals__, asyncio=SimpleNamespace(sleep=no_wait), _redact_text=discard_log_text,
                 logger=SimpleNamespace(debug=discard_log_text, warning=discard_log_text, error=discard_log_text))
    stream = FunctionType(method.__code__, scope, argdefs=method.__defaults__, closure=method.__closure__)
    stream.__kwdefaults__ = method.__kwdefaults__

    class MemoryClient(LlmClient):
        def __init__(self, respond):
            self.config = SimpleNamespace(base_url="https://synthetic.invalid", model="synthetic")
            self.transport = SimpleNamespace(stream=respond)

        async def _get_client(self):
            return self.transport

        def _make_payload(self, messages, tools, *, stream, max_tokens):
            return dict(messages=messages, stream=stream)

        def _headers(self):
            return {}

    class Response:
        status_code = 200

        def __init__(self, line):
            self.line = line

        async def aiter_lines(self):
            if self.line is not None:
                yield "data: " + json.dumps(dict(choices=[self.line]))

    async def trial(*responses):
        requests = 0

        @asynccontextmanager
        async def respond(_method, _url, **_kwargs):
            nonlocal requests
            requests += 1
            yield Response(responses[requests - 1])

        # Count entries into the transport, including an attempted extra request.
        frames = []
        terminal = "finished"
        try:
            async for delta in stream(MemoryClient(respond), [dict(role="user", content="synthetic")]):
                frames.append((delta["content"], delta["tool_calls"], delta["finish_reason"]))
        except RuntimeError as error:
            terminal = "eof" if str(error) == "LLM stream ended without finish_reason" else "unexpected"
        return requests, frames, terminal

    complete = dict(delta=dict(content="complete"), finish_reason="stop")
    finished = [("complete", None, "stop")]
    if await trial(complete) != (1, finished, "finished"):
        return None
    if await trial(None, complete) != (2, finished, "finished"):
        return None

    tool_calls = [dict(index=0, id="synthetic", function=dict(name="synthetic", arguments="{"))]
    for delta in (dict(content="fragment"), dict(tool_calls=tool_calls)):
        requests, frames, terminal = await trial(dict(delta=delta, finish_reason=None), complete)
        partial = (delta.get("content"), delta.get("tool_calls"), None)
        if not frames or frames[0] != partial:
            return None
        if requests > 1:
            return False
        if (requests, frames, terminal) != (1, [partial], "eof"):
            return None
    return True


async def _evaluate(check):
    outcome, _ = await _evaluate_with_case(check)
    return outcome


async def _evaluate_with_case(check):
    try:
        if check == "usage_24h":
            result = _usage_24h()
        elif check == "persona_history":
            result = await _persona_history()
        elif check == "persona_revert":
            result = await _persona_revert()
        elif check == "reflection_off":
            result = await _reflection_off()
        elif check in ("cancel_scope", "task_replay"):
            from .turn_checks import check_cancel, check_replay
            result = await (check_cancel() if check == "cancel_scope" else check_replay())
        elif check == "session_settings":
            result = _session_settings()
            if result is True:
                result = await _session_settings_clear_read()
        elif check == "history_rewind":
            result = _history_rewind()
        elif check == "stream_replay":
            from emrg.server.llm import LlmClient
            result = await _stream_replay(LlmClient.chat_stream)
        else:
            return "unavailable", None
    except Exception:
        return "unavailable", None
    if ((check == "persona_history" and type(result) is _PersonaHistoryCase)
            or (check == "session_settings" and type(result) is _SessionSettingsCase)
            or (check == "history_rewind" and type(result) is _HistoryRewindCase)):
        return "regression", result.value
    if type(result) is not bool:
        return "unavailable", None
    return (None if result else "regression"), None


class SelfChecks:
    """Keep synchronous production code off the controller loop, with no worker backlog."""

    def __init__(self):
        self.worker = None

    async def run(self, timeout=1.0):
        results, _ = await self.run_with_cases(timeout)
        return results

    async def run_with_cases(self, timeout=1.0):
        """Return aggregate outcomes and case IDs from this batch only."""
        results = dict.fromkeys(SELF_CHECKS, "unavailable")
        cases = {}
        if self.worker is not None and self.worker.is_alive():
            return results, cases
        loop = asyncio.get_running_loop()
        completed = asyncio.Queue()
        deadline = monotonic() + timeout

        async def batch():
            for check in SELF_CHECKS:
                if monotonic() >= deadline:
                    break
                outcome, case = await _evaluate_with_case(check)
                if monotonic() < deadline:
                    loop.call_soon_threadsafe(completed.put_nowait, (check, outcome, case))

        def work():
            with suppress(RuntimeError):
                asyncio.run(batch())

        self.worker = Thread(target=work, name="emrg-self-checks", daemon=True)
        try:
            self.worker.start()
        except RuntimeError:
            return results, cases
        try:
            async with asyncio.timeout(timeout):
                for _ in SELF_CHECKS:
                    check, outcome, case = await completed.get()
                    if monotonic() >= deadline:
                        break
                    results[check] = outcome
                    if case is not None:
                        cases[check] = case
        except TimeoutError:
            pass
        return {check: outcome for check, outcome in results.items() if outcome is not None}, cases
