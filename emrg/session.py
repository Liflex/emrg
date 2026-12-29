"""Session management for EMRG.

Session ID format: s_YYMMDD_HHMM_xxxx
  - s_260713_2130_a3f9 = 2026-07-13 21:30, a3f9 = random suffix

Directory structure:
  <cwd>/.emrg/sessions/<session_id>/
    meta.json                        # Session metadata
    history.jsonl                    # Current conversation (compacted)
    llm.jsonl                        # Raw LLM request/response
    history/history_YYMMDD.jsonl     # Daily full history (never compacted)
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import logging
import ntpath
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from itertools import chain
from pathlib import Path, PureWindowsPath
from typing import Iterable, Iterator, TypeVar

from emrg.agent import Agent, as_agent
from emrg.memory import NotARegularFile, SessionMemoryStore
from emrg.sandbox.grants import GRANT_REGISTRY, RootGrant
from emrg.sandbox.policy import SANDBOX_MODES
from emrg.sandbox.roots import canonical_path, canonical_target
from emrg.sessions_index import remove_session_index, upsert_session_index
from emrg.tools.base import non_regular_kind, special_file_kind

logger = logging.getLogger(__name__)

# ── llm.jsonl rotation ────────────────────────────────────────
_LLM_LOG_MAX_BYTES = 50 * 1024 * 1024  # 50 MB
_LLM_LOG_BACKUP_COUNT = 2

#: How many prompts a session's input history keeps (issue #2349). Recall is a list walked
#: backwards from the newest, so what matters is that a long-lived session's cost stays
#: flat — 200 is far past what anyone scrolls to and small enough that the file is one
#: cheap read on every append.
_INPUT_HISTORY_MAX = 200
_INPUT_HISTORY_NAME = "input_history.jsonl"
_INPUT_HISTORY_STAGING_NAME = _INPUT_HISTORY_NAME + ".tmp"

# ── input history · a rename a second handle can refuse (issue #2900) ─────────
#: How long the rename of a freshly written input history keeps being retried before the
#: save counts as failed. ``os.replace`` opens nothing and is atomic, but on Windows it
#: also raises ``PermissionError`` (``WinError 5``) whenever another handle is open on the
#: destination **at that instant** — a second handle in this process, an indexer, a
#: scanner, a reader that has the file open for a moment. Nothing in the caller prevents
#: that, and treating it as fatal loses the write: the new `.tmp` is left on disk, the old
#: file stays, so the cap is not applied and the next read returns the previous content
#: with nothing reporting that the save did not happen. Measured on Windows Server 2022
#: against an unpatched tree: 11 failures in 14 samples of one test, the same command on
#: the same tree answering differently between runs.
#:
#: The window is short on purpose. ``daemon.py`` calls the save from the message handler,
#: on the event loop every other session shares, so this number is also the longest a
#: stuck rename may stall them.
_INPUT_HISTORY_REPLACE_BUDGET_SECONDS = 0.5

#: The first pause between attempts, doubled after each failure, so a holder that lets go
#: within milliseconds is not waited out at the full step.
_INPUT_HISTORY_REPLACE_FIRST_DELAY_SECONDS = 0.02


def _replace_input_history(tmp: Path, path: Path, budget: float | None = None) -> int:
    """Rename the freshly written ``tmp`` over ``path``, retrying a transient holder.

    Returns **the number of retried attempts**, and zero means the first one landed. The
    caller reports a non-zero answer rather than discarding it: a save that needed a retry
    is a save that would have been lost without one, and a silent retry would turn this
    defect into a hidden one.

    The bound is explicit — ``budget`` seconds, not "until it works" — and computed from
    ``time.monotonic`` so a clock change cannot stretch it. When it is exhausted the
    ``PermissionError`` is raised with the destination path and the operation named, which
    is the part of the message this code controls; the platform's own wording rides along
    as ``__cause__`` and is never asserted on, because it differs by locale.

    This lives here rather than beside ``emrg/server/atomic.py``'s writers because of the
    import direction: this module imports nothing from ``emrg.server``, and the server layer
    is what imports *it*. The same failure mode reaches ``sessions_index._write`` and the
    YAML writers that share ``atomic.py``; retrying those is a separate change, and this one
    deliberately does not touch a writer whose promise is "never raises".
    """
    if budget is None:
        budget = _INPUT_HISTORY_REPLACE_BUDGET_SECONDS
    deadline = time.monotonic() + budget
    delay = _INPUT_HISTORY_REPLACE_FIRST_DELAY_SECONDS
    attempts = 0
    while True:
        try:
            os.replace(tmp, path)
        except PermissionError as exc:
            attempts += 1
            if budget <= 0 or time.monotonic() >= deadline:
                raise PermissionError(
                    f"could not replace {path} with {tmp.name}: another handle on the "
                    f"destination did not let go within {budget:g}s ({attempts} attempt(s))"
                ) from exc
            time.sleep(delay)
            delay *= 2
            continue
        return attempts


def generate_session_id(cwd: Path) -> str:
    """Generate a human-friendly session ID: s_YYMMDD_HHMM_xxxxxxxx.

    Suffix uses 4 random bytes (32 bits of entropy) — a 2-byte suffix
    (16 bits, 65536 possibilities) made the 10-sample uniqueness test
    flaky via the birthday paradox (~0.07% collision per run; observed
    on CI master push run 31145421676).
    """
    now = datetime.now()
    prefix = f"s_{now.strftime('%y%m%d_%H%M')}_"
    sessions_dir = as_agent(cwd).sessions_dir
    for _ in range(100):
        suffix = secrets.token_hex(4)
        sid = prefix + suffix
        if not (sessions_dir / sid).exists():
            return sid
    # Fallback: same 4-byte entropy (loop exhaustion is astronomically rare)
    suffix = secrets.token_hex(4)
    return prefix + suffix


def _parse_instant(value: object) -> datetime | None:
    """An ISO-8601 instant from a stored timestamp, or `None` if unreadable.

    `None` is "could not measure", never "epoch": the caller keeps the record
    when this returns `None`, because excluding evidence is the direction that
    cannot be noticed.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def records_since(records: list[dict], since: str) -> list[dict]:
    """The records from `since` (an ISO-8601 instant) onward — the run's own.

    A task session is **one session for every run of that task**: the task's own name is
    reused cycle after cycle, so its history holds all of them. Anything reading
    "the recent history" as evidence about *this* run therefore reads the previous
    run's work as if it were this one's, unless it knows where the run began. This
    function is that knowledge, applied: `since` is the instant the run was dispatched,
    and it is carried in the `task` frame the scheduler already sends, so no clock is
    consulted and no state is kept.

    Fail-open in both directions, deliberately:

    * an empty or unparseable `since` returns the list **unchanged** — a window whose
      start is unknown is the window the session always had, and guessing a boundary
      would be worse than not having one;
    * a record whose own timestamp is missing or unreadable is **kept** — dropping it
      would delete evidence silently, and a summary that read one record too many is
      the smaller error than one that cannot see a tool call at all.

    Comparing a naive timestamp with an aware one raises, and a stored timestamp is
    naive local time (`datetime.now().isoformat()`), so exactly one side being aware
    is treated as unmeasurable rather than as an order.
    """
    if not since:
        return list(records)
    cutoff = _parse_instant(since)
    if cutoff is None:
        return list(records)
    kept: list[dict] = []
    for record in records:
        at = _parse_instant(record.get("timestamp"))
        if at is None or (at.tzinfo is None) != (cutoff.tzinfo is None):
            kept.append(record)
            continue
        if at >= cutoff:
            kept.append(record)
    return kept


def stamped_user_text(content: object, timestamp: object) -> object:
    """A user message's text with the instant it was typed, as ``[2026-12-25 18:04] ``.

    A conversation runs for days and the model reads its whole history every round, so
    without a stamp a message typed yesterday reads as if the host had just said it. The
    record's own ``content`` is untouched: the client's bubble still shows what was typed.

    Only a ``message`` record with role ``user`` is stamped, and a delivered message —
    one whose text starts with the address line ``_delivered_prompt`` writes — is left
    alone, because that line already names both its times. A record with no readable
    timestamp is left alone too: a stamp that cannot be measured is not invented.
    """
    if not isinstance(content, str) or not content:
        return content
    if content.startswith("[message from "):
        return content
    at = _parse_instant(timestamp)
    if at is None:
        return content
    return f"[{at.strftime('%Y-%m-%d %H:%M')}] {content}"


def records_to_messages(records: list[dict]) -> list[dict]:
    """Convert stored history records to OpenAI-compatible messages.

    Handles:
    - message entries -> role/content messages
    - Embedded tool_calls in assistant message (current format)
    - Separate tool_call + tool_result records (legacy interleaved format)
    - summary entries -> user message with context prefix

    A pure function of `records` on purpose: `Session.get_messages_for_llm`
    is its history, and the content-risk probe asks the provider about a
    candidate record list that was never written anywhere — the question has
    to be the one the refusal answered, so both go through here.
    """
    messages: list[dict] = []
    i = 0
    while i < len(records):
        r = records[i]

        if r.get("type") == "message":
            msg: dict = {"role": r["role"], "content": r.get("content")}
            if r["role"] == "user":
                msg["content"] = stamped_user_text(msg["content"], r.get("timestamp"))

            # Check for embedded tool_calls (current format)
            embedded_tc = r.get("tool_calls")
            if embedded_tc and r["role"] == "assistant":
                tool_calls = [
                    {
                        "id": tc["id"],
                        "type": tc.get("type", "function"),
                        "function": {
                            "name": tc["function"]["name"],
                            "arguments": tc["function"]["arguments"],
                        },
                    }
                    for tc in embedded_tc
                ]
                # Collect tool results from subsequent records.
                # Skip any tool_call records (redundant with embedded
                # tool_calls in current format, or interleaved legacy).
                j = i + 1
                tool_msgs: list[dict] = []
                while j < len(records) and records[j].get("type") in (
                    "tool_call", "tool_result",
                ):
                    tr = records[j]
                    if tr.get("type") == "tool_result":
                        tool_msgs.append({
                            "role": "tool",
                            "tool_call_id": tr["tool_call_id"],
                            "content": tr["content"],
                        })
                    j += 1

                result_ids = {tm["tool_call_id"] for tm in tool_msgs}
                valid_tc = [tc for tc in tool_calls if tc["id"] in result_ids]
                if valid_tc:
                    msg["tool_calls"] = valid_tc
                    msg["content"] = msg.get("content") or None
                    messages.append(msg)
                    messages.extend(tool_msgs)
                else:
                    messages.append(msg)
                i = j
            else:
                # Legacy format: look ahead for tool_call + tool_result records
                # Handles both aggregated (all calls then all results) and
                # interleaved (call, result, call, result) patterns.
                j = i + 1
                tool_calls: list[dict] = []
                tool_msgs: list[dict] = []
                while j < len(records) and records[j].get("type") in ("tool_call", "tool_result"):
                    tc_or_tr = records[j]
                    if tc_or_tr.get("type") == "tool_call":
                        tool_calls.append({
                            "id": tc_or_tr["tool_call_id"],
                            "type": "function",
                            "function": {
                                "name": tc_or_tr["tool_name"],
                                "arguments": json.dumps(
                                    tc_or_tr.get("arguments", {}), ensure_ascii=False
                                ),
                            },
                        })
                    else:
                        tool_msgs.append({
                            "role": "tool",
                            "tool_call_id": tc_or_tr["tool_call_id"],
                            "content": tc_or_tr["content"],
                        })
                    j += 1

                if tool_calls:
                    result_ids = {tm["tool_call_id"] for tm in tool_msgs}
                    valid_tc = [tc for tc in tool_calls if tc["id"] in result_ids]
                    if valid_tc:
                        msg["tool_calls"] = valid_tc
                        msg["content"] = msg.get("content") or None
                        messages.append(msg)
                        messages.extend(tool_msgs)
                    else:
                        messages.append(msg)
                    i = j
                else:
                    messages.append(msg)
                    i += 1

        elif r.get("type") == "context":
            # The turn's dynamic context — the clock, the write boundary, the
            # memory indexes — as `_inject_context_message` sent it. Persisting
            # it is what keeps a rebuilt request a prefix of the one the turn
            # before it sent: it rides immediately before the user prompt, and a
            # history that cannot reproduce it diverges exactly there, so the
            # provider re-processes the entire previous turn as uncached prompt
            # tokens (issue #2311; measured 2026-10-16 on this session, 87,440
            # of 107,920 tokens uncached at one turn boundary, against 134-261
            # for an ordinary round).
            #
            # It is deliberately not a `message` record: `append_message`
            # counts only `type == "message"` toward `message_count`, and the
            # client's history projection is an if/elif on `tool_result` /
            # `message`, so this record reaches the model and no client.
            messages.append({"role": "user", "content": r.get("content", "")})
            i += 1

        elif r.get("type") == "summary":
            messages.append({
                "role": "user",
                "content": f"[Previous conversation summary]\n{r['content']}",
            })
            i += 1

        else:
            i += 1

    return _validate_tool_messages(messages)


def _archive_lines(path: Path) -> list[bytes]:
    """Every line of ``path``, each one ending in a newline.

    Bytes, not text: an archive is JSON lines this module wrote, but a run interrupted
    mid-write can leave a line that is not valid UTF-8. Reading it with ``errors="replace"``
    would rewrite those bytes as U+FFFD and lose what they were. A merge copies the
    original bytes even when it inspects a line for clear markers.

    A last line without a newline is given one, because the lines appended after it would
    otherwise be glued to it — two records becoming one record that is neither.

    The kind is asked first, through this module's one way of asking: the session directory
    sits inside the agent's own workspace, so a FIFO at an archive's name is something a
    session can create, and an open on it never returns.
    """
    _refuse_a_non_regular_subject(path)
    return [line if line.endswith(b"\n") else line + b"\n"
            for line in path.read_bytes().splitlines(keepends=True)]


def _merge_archive(io_source: Path, destination: Path, io_destination: Path) -> None:
    """Append each record from the legacy archive to the destination once.

    Idempotent, and that is what makes an interrupted migration safe to repeat: a second
    run over the same pair adds nothing. The merged content is written to a staging file
    beside the destination and renamed into place, so a death mid-write leaves the
    previous file whole rather than half-written; only then is the source removed.
    """
    kept = _archive_lines(io_destination)
    tail = _merged_archive_tail(kept, _archive_lines(io_source))
    staging = destination.with_name(destination.name + ".merging")
    # The write asks its subject's kind for the reason the read does — a staging path is
    # still a path inside the agent's workspace, and writing to a FIFO blocks as an open
    # does.
    io_staging = _daily_archive_io_path(staging)
    _refuse_a_non_regular_subject(staging, io_path=io_staging)
    io_staging.write_bytes(b"".join(kept + tail))
    io_staging.replace(io_destination)
    io_source.unlink()


def _refuse_a_non_regular_subject(path: Path, *, io_path: Path | None = None) -> None:
    """Raise when ``path`` is not a regular file — an open on it would never return.

    Every file this module opens lives in the session's own directory
    (``<cwd>/.emrg/sessions/<id>/``), and that directory is **inside the agent the
    agent works in**: the workspace fence grants the agent root, so the subject of
    these opens can be any kind of thing. Measured 2026-10-11 (``cyc20261011-071202``) on
    master ``3386f239``, one call per child process under this parent's 8 s cap, with only
    the file that call reads made non-regular:

        call                        regular        directory          FIFO
        Session.load                returns        raises at once     no return, 8 s
        Session(...).title          returns title  returns the id     no return, 8 s
        Session(...)._read_history  returns        raises at once     no return, 8 s
        append_message              returns        raises at once     no return, 8 s

    An **open is not a read**: on a FIFO it waits at the open until a writer appears and
    raises nothing, so no ``except (OSError, …)`` around these call sites can bound the
    consequence — and the daemon runs every session read and write on its event loop, so
    the block is every session, the scheduler and the evolution loop, with a restart as
    the only recovery (which belongs to the host). The kind one over already answers:
    a *directory* at the same path raises at once, or degrades where the caller handles it
    (``title`` falls back to the session id). So this adds no new answer — it gives the
    kind that used to be answered by blocking the answer the rest of the family already
    has.

    The rule is the tool layer's, read from there rather than restated
    (:func:`emrg.tools.base.non_regular_kind` — the path-taking reader `#2062`, `#2076`
    and `#2083` share), and the refusal is this codebase's existing spelling of it
    (:class:`emrg.memory.NotARegularFile`, an ``OSError`` that names the kind, which is
    what the callers' handlers and the daemon's error frames already read).

    An absent path is not a refusal: every call site here is about to create or open
    one, and the ``stat`` this check itself makes is what answers it — one syscall, with
    no gap between a check and a read for the path to change in.

    :param path: the session file about to be opened.
    """
    try:
        kind = non_regular_kind(io_path if io_path is not None else path)
    except FileNotFoundError:
        return
    if kind:
        raise NotARegularFile(
            f"{path} is {kind}, not a regular file. This session opens its own files "
            f"(history, meta, llm) directly, and opening this one blocks until a peer "
            f"appears — a FIFO waits for a writer, a socket for a connection, a device "
            f"never ends — so the call would never return, and neither would the "
            f"daemon, which runs every session read and write on its event loop."
        )


#: Characters that make a name more than one path component, on either platform named
#: here: `/` separates on POSIX and Windows, `\` separates on Windows and is an ordinary
#: character on POSIX — refusing both is the point, because the same id reaches a path on
#: whichever platform runs it.
_NAME_SEPARATORS = ("/", "\\")

#: Names Windows resolves to a device rather than to a directory, so `mkdir` answers
#: `NotADirectoryError [WinError 267]` — an operating-system error about a name the
#: predicate had already accepted. An extension does not help (`con.txt` is the console
#: too), which is why the base name is what gets judged. `COM0`, `COM10` and `LPT0` are
#: not in the set, and neither is a name that merely contains one (`console`).
_RESERVED_DEVICE_BASES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

#: What Windows does to the *end* of a name: it strips trailing spaces and dots, so an id
#: ending in one names a directory the id does not spell.
_TRAILING_STRIPPED = (" ", ".")


class UnsafeSessionId(ValueError):
    """A session id that names no directory, carrying the rule it broke.

    Raised where a directory would otherwise be attempted, so a caller reads the name as
    the cause instead of a platform error about a path it never chose.
    """


def session_id_refusal_reason(session_id: object) -> str | None:
    """The rule `session_id` breaks, or `None` when it names one entry in the directory.

    One producer for the rule **and** for the sentence that reports it: the daemon sends
    this text to the client, `Session.delete` logs it and `create_with_id` raises it, so
    the three cannot drift into three accounts of one refusal — and the daemon cannot go
    on saying "one path component" about a device name, which *is* one.

    Platform-independent on purpose, on the predicate's existing ground: an id reaches a
    path on whichever platform runs it, and a name that names no directory on one of them
    is not portable. So the device set and the trailing-strip rule are refused on every
    host, not only on Windows — a POSIX leg that accepted them would certify an id its
    Windows leg cannot create.

    The bound that follows, stated rather than hidden: an id whose directory already
    exists on a platform where it can is refused when deleted, because the refusal is
    about the name. `Session.load` does not consult this, so a directory already on disk
    keeps loading.
    """
    if not isinstance(session_id, str) or not session_id:
        return "a session id is a non-empty name"
    if "\0" in session_id:
        return "a name no filesystem accepts: it carries a NUL"
    if session_id in (".", ".."):
        return "a session id is one path component"
    if any(sep in session_id for sep in _NAME_SEPARATORS):
        return "a session id is one path component"
    if os.path.splitdrive(session_id)[0] or ntpath.splitdrive(session_id)[0]:
        return "a session id is one path component"
    if session_id.split(".", 1)[0].lower() in _RESERVED_DEVICE_BASES:
        return (
            "a device name is one path component, but it names no directory on Windows "
            "(CON, PRN, AUX, NUL, COM1-COM9, LPT1-LPT9, with or without an extension)"
        )
    if session_id[-1] in _TRAILING_STRIPPED:
        return (
            "Windows strips a trailing space or dot, so the directory this id names is "
            "not the one it says"
        )
    return None


def is_safe_session_id(session_id: object) -> bool:
    """True when `session_id` names exactly one entry inside the sessions directory.

    A session id arrives in a client message, so it is an input like any other:
    `Path(cwd) / ".emrg" / "sessions" / session_id` hands `..` and an absolute id to the
    kernel, which resolves them, and the caller then removes what it resolved to. Measured
    2026-10-21: `Session.delete("../..", cwd)` walked `cwd/.emrg/sessions/../..` — the
    agent tree — and left it empty, `victim/` and `.emrg/` alike, then raised from
    `shutil.rmtree`'s final `os.rmdir`.

    So the id is checked before a path is built: non-empty, no NUL, not `.` or `..`, no
    separator, and no drive. The drive is asked of **both** flavours — `os.path.splitdrive`
    answers `("", "C:evil")` on this host and `ntpath.splitdrive` answers `("C:", "evil")`,
    and a `C:`-relative id is a path, not a name, on the platform that can receive it.

    The rules themselves live in `session_id_refusal_reason`, which also says *which* one
    fired: a name can be one path component and still name no directory — `con` is one
    component on Windows and is the console there, and `a ` loses its space. Measured
    2026-10-26 on Windows Server 2022: this function answered True for `con`, `CON`,
    `con.txt`, `com1` and `nul`, and the mkdir that followed raised `NotADirectoryError
    [WinError 267]` naming the platform rather than the id.
    """
    return session_id_refusal_reason(session_id) is None


def session_dir(cwd: Path, session_id: str) -> Path:
    """The directory a session's state lives in, for a workspace and an id.

    This is the one producer of ``<cwd>/.emrg/sessions/<session_id>``. The rule has
    more than one reader: ``Session`` fills the directory it computes here, and the
    daemon derives a *parent's* directory from it to place a child's cwd inside —
    ``sub-agent/sub<N>`` for a delegation. A caller that has an id and a cwd but no
    handle asks this, so a layout change is an edit in one place rather than a
    search for every copy of the expression.

    The id is not validated here — ``is_safe_session_id`` decides that, and its caller
    decides whether an unsafe id is refused or merely not a directory (see its
    docstring for what an unchecked id did).

    The expression itself belongs to ``Agent.sessions_dir``: this function is the
    signature the callers already use, not a second convention beside the Agent's.
    """
    return as_agent(cwd).sessions_dir / session_id


#: The subdirectory a session keeps its per-day archives in (issue #3048). A session
#: directory's top level then holds the live files and the other subdirectories, so the
#: listing a reader is shown offers what can be opened instead of one file per day used.
DAILY_HISTORY_DIR = "history"

#: A per-day archive's name, and the only shape that migrates. The live files
#: (`history.jsonl`, `llm.jsonl`, `meta.json`) and everything else at the top level stay
#: where they are: this module moves one class of file, so it names that class.
_DAILY_ARCHIVE_NAME = re.compile(r"^history_\d{6}\.jsonl$")

_WINDOWS_PATH_LIMIT = 260
_WINDOWS_HISTORY_DIRECTORY_LIMIT = 248


def _windows_path_units(path: Path) -> int:
    # Win32 counts UTF-16 code units, with one more unit for the terminating NUL.
    return len(str(path).encode("utf-16-le", errors="surrogatepass")) // 2


def _daily_archive_io_path(path: Path) -> Path:
    """Use Win32 extended spelling only for ordinary absolute daily archive paths."""
    if os.name != "nt" or _windows_path_units(path) < _WINDOWS_PATH_LIMIT:
        return path
    return _ordinary_extended_path(path)


def _prepare_daily_archive(path: Path) -> Path:
    """Create the archive directory and return the spelling for opening the file."""
    io_path = _daily_archive_io_path(path)
    parent = path.parent
    # Win32 directory creation reaches its limit before file open does. Extend only
    # this directory at that boundary, using the spelling already checked for the file.
    if io_path != path and _windows_path_units(parent) == _WINDOWS_HISTORY_DIRECTORY_LIMIT:
        parent = io_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    return io_path


def _append_daily_archive(path: Path, line: str, *, clear_cutoff: bool = False) -> tuple[int, bytes]:
    """Append one JSON record without joining it to an interrupted write."""
    io_path = _prepare_daily_archive(path)
    _refuse_a_non_regular_subject(path, io_path=io_path)
    data = (line + os.linesep).encode("utf-8")
    attempted = None
    try:
        with open(io_path, "a+b") as file:
            offset = file.seek(0, os.SEEK_END)
            if offset:
                file.seek(-1, os.SEEK_END)
                if file.read(1) not in (b"\n", b"\r"):
                    data = os.linesep.encode("ascii") + data
            attempted = (offset, data)
            file.write(data)
    except OSError:
        if clear_cutoff and attempted is not None:
            try:
                _remove_clear_marker(path, *attempted)
            except OSError:
                # An incomplete write is left as a damaged row. A retry will
                # separate it from the next marker with a line break.
                logger.warning("could not remove an unconfirmed clear marker")
        raise
    return offset, data


def _remove_clear_marker(path: Path, offset: int, marker: bytes) -> None:
    """Undo only the exact append, including any separator added after a torn row."""
    io_path = _daily_archive_io_path(path)
    _refuse_a_non_regular_subject(path, io_path=io_path)
    with io_path.open("r+b") as file:
        file.seek(offset)
        if file.read(len(marker) + 1) != marker:
            raise OSError("session archive tail changed during clear")
        file.truncate(offset)


def _iter_archive_lines(chunks: Iterable[bytes]) -> Iterator[bytes]:
    # Binary iteration splits at LF. Split legacy lone CRs too, keeping the
    # original bytes for a rewrite and keeping decoding errors on their own row.
    for chunk in chunks:
        yield from chunk.splitlines(keepends=True)


def _ordinary_extended_path(path: Path) -> Path:
    """Find the extended spelling without following a Windows reparse point."""
    name = str(path)
    if not re.fullmatch(r"[A-Za-z]:\\", path.anchor) or ntpath.normpath(name) != name:
        return path

    # Extended spelling disables Win32 name normalization. Do not reinterpret a
    # reserved device, stream, trailing dot/space or similarly ambiguous name.
    is_reserved = getattr(ntpath, "isreserved", lambda part: PureWindowsPath(part).is_reserved())
    for part in path.parts[1:]:
        if part.endswith((".", " ")) or re.search(r'[\x00-\x1f<>:"|?*]', part) or is_reserved(part):
            return path

    # Do not extend access through symlinks or junctions. Walk from the drive
    # root so no probe follows an unchecked reparse point in an ancestor.
    extended = Path("\\\\?\\" + path.anchor)
    for part in path.parts[1:]:
        extended /= part
        try:
            attributes = extended.lstat().st_file_attributes
        except FileNotFoundError:
            break
        if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return path
    return Path("\\\\?\\" + name)


def _input_history_io_path(path: Path) -> Path:
    if os.name != "nt" or _windows_path_units(path) < _WINDOWS_PATH_LIMIT:
        return path
    if not any(part.startswith(" ") for part in path.parts[1:]):
        parent = _ordinary_extended_path(path.parent)
        if parent != path.parent:
            return parent / path.name
    raise NotARegularFile("input history requires an ordinary local Windows path")


def _input_history_stat(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    kind = special_file_kind(info.st_mode)
    if kind or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise NotARegularFile(f"input history is {kind or 'a reparse point'}")
    if info.st_nlink != 1:
        raise NotARegularFile("input history has multiple links")
    return info


def _unlink_long_daily_archives(target: Path) -> None:
    """Remove long archives that ordinary Windows rmtree cannot unlink."""
    # The six digits may take two UTF-16 units each. Legacy top-level files have
    # no staging suffix. Skip all directory probes when no name can reach MAX_PATH.
    archive_tail = len(r"\history_.jsonl") + 12
    for directory in (target, target / DAILY_HISTORY_DIR):
        nested = directory != target
        max_tail = archive_tail + (len(".merging") if nested else 0)
        if _windows_path_units(directory) + max_tail < _WINDOWS_PATH_LIMIT:
            continue
        try:
            if _ordinary_extended_path(directory) == directory:
                continue
            entries = list(directory.iterdir())
        except (FileNotFoundError, NotADirectoryError):
            continue

        for entry in entries:
            staged = nested and entry.suffix in (".cut", ".merging")
            if not _DAILY_ARCHIVE_NAME.fullmatch(entry.stem if staged else entry.name):
                continue
            _unlink_extended_history_file(entry, _daily_archive_io_path(entry))


def _unlink_extended_history_file(path: Path, io_path: Path) -> None:
    if io_path == path:
        return
    try:
        info = io_path.lstat()
    except FileNotFoundError:
        return
    if (
        stat.S_ISREG(info.st_mode)
        and not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    ):
        io_path.unlink(missing_ok=True)


#: The `type` of an archive line that is not a transcript record but a note *about* the
#: transcript: which records a content removal took out. See `Session.read_transcript`.
_HISTORY_DROP_TYPE = "history_drop"
_SESSION_CLEARED_MESSAGE = "[Session cleared]"
# Old appenders could glue a marker to an unfinished JSON line. Escaped text
# inside a message is not a marker written by this module.
_ARCHIVE_DROP_FIELD = re.compile(r'(?<!\\)"type"\s*:\s*"history_drop"')

#: How many removed-record descriptors a rewind result may carry. A cut of a long
#: conversation names thousands of them, which is a frame nobody acts on: every client
#: that can do anything with the cut rebuilds its view from the file instead.
_REWIND_DESCRIPTOR_LIMIT = 200


def _record_digest(record: dict) -> str:
    """Name a record by its content, so a marker can say which records went away.

    Sorted keys, so the digest is a property of the record and not of the order its
    fields happened to be written in.
    """
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _archive_row(line: bytes | str, *, refuse_damaged_drop: bool = False) -> dict | None:
    try:
        text = line.decode("utf-8") if isinstance(line, bytes) else line
        row = json.loads(text.strip())
    except (UnicodeDecodeError, json.JSONDecodeError):
        if refuse_damaged_drop:
            damaged = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else line
            if _ARCHIVE_DROP_FIELD.search(damaged):
                raise OSError("damaged removal marker in daily history") from None
        return None
    return row if isinstance(row, dict) else None


def _archive_clears(rows: list[dict]) -> list[tuple[int, dict]]:
    return [(i, row) for i, row in enumerate(rows)
            if row.get("type") == _HISTORY_DROP_TYPE and row.get("before")]


def _latest_clear_time(clears: list[tuple[int, dict]]) -> str | None:
    times = [row["before"] for _, row in clears]
    return max(times) if times and all(_is_local_history_time(at) for at in times) else None


def _post_clear_summary_digests(rows: list[dict], cutoff: str) -> set[str]:
    """Prove that a separate archive segment and its coverage follow a clear."""
    anchors: dict[str, int | None] = {}
    for i, row in enumerate(rows):
        if not row:
            return set()
        if row.get("type") in ("summary", _HISTORY_DROP_TYPE):
            continue
        at = row.get("timestamp")
        if not _is_local_history_time(at) or at <= cutoff:
            return set()  # The segment spans the clear, or its side is unknown.
        anchors[at] = None if at in anchors else i
    return {
        _record_digest(row) for i, row in enumerate(rows)
        if row.get("type") == "summary"
        and isinstance(covers := row.get("covers_before"), str)
        and (anchor := anchors.get(covers)) is not None and anchor < i
        and _is_local_history_time(written := row.get("timestamp")) and covers <= written
    }


def _merged_archive_tail(destination: list[bytes], source: list[bytes]) -> list[bytes]:
    """Keep both byte streams in order and retain the meaning of their clear markers."""
    seen = set(destination)
    added = [line for line in dict.fromkeys(source) if line not in seen]
    source_rows = [_archive_row(line) or {} for line in source if line.strip()]
    source_clears = _archive_clears(source_rows)
    dest_rows = [_archive_row(line) or {} for line in destination if line.strip()]
    dest_clears = _archive_clears(dest_rows)
    if not source_clears and not dest_clears:
        return added

    source_start = source_clears[-1][0] + 1 if source_clears else 0
    retired = {_record_digest(row) for row in source_rows[:source_start] if row.get("type") == "summary"}
    dest_time = _latest_clear_time(dest_clears)
    if dest_clears:
        latest_source = source_clears[-1][1] if source_clears else {}
        after_dest = dest_time is not None and _is_local_history_time(latest_source.get("before")) and (
            latest_source["before"] > dest_time
            or _record_digest(latest_source) == _record_digest(dest_clears[-1][1])
        )
        if not after_dest:
            source_tail = source_rows[source_start:]
            proved = _post_clear_summary_digests(source_tail, dest_time) if dest_time else set()
            retired.update(_record_digest(row) for row in source_tail
                           if row.get("type") == "summary" and _record_digest(row) not in proved)

    source_time = _latest_clear_time(source_clears)
    dest_start = dest_clears[-1][0] + 1 if dest_clears else 0
    preserved = sorted(_post_clear_summary_digests(dest_rows[dest_start:], source_time)) if source_time else []
    tail = []
    for line in added:
        row = (_archive_row(line) or {}) if preserved else {}
        if row.get("type") == _HISTORY_DROP_TYPE and row.get("before"):
            # Only the immediately following, exact migrated clear can use this proof.
            tail.append(json.dumps({
                "type": _HISTORY_DROP_TYPE, "merged_clear": _record_digest(row),
                "preserve_summaries": preserved,
            }).encode("utf-8") + b"\n")
        tail.append(line)

    if retired:
        # A deduplicated clear can precede rows it originally followed. Retire
        # those summaries even if their timestamps look newer than the clear.
        already_dropped = {
            str(digest) for row in (*dest_rows, *source_rows) if row.get("type") == _HISTORY_DROP_TYPE
            and isinstance(row.get("digests"), list) for digest in row["digests"]
        }
        if pending := retired - already_dropped:
            tail.append(json.dumps({
                "type": _HISTORY_DROP_TYPE, "digests": sorted(pending),
                "summary_sources_recorded": True,
            }).encode("utf-8") + b"\n")
    return tail


def _collect_archive_history(rows: Iterable[dict]) -> tuple[list[dict], set[str], str, list[dict]]:
    """Keep archive order and separate ordinary turns, deletion markers and summaries."""
    records: list[dict] = []
    dropped: set[str] = set()
    summaries: list[tuple[int, dict]] = []
    all_summaries: list[dict] = []
    legacy_drops: list[tuple[int, object, set[str]]] = []
    attributed: set[str] = set()
    cut = ""
    previous_marker: dict = {}
    for position, row in enumerate(rows):
        merge, previous_marker = previous_marker, {}
        kind = row.get("type")
        if kind == _HISTORY_DROP_TYPE:
            digests = row.get("digests") or ()
            dropped.update(str(digest) for digest in digests)
            if row.get("summary_sources_recorded") is True:
                attributed.update(str(digest) for digest in digests)
            elif isinstance(digests, list):
                fingerprints = {value for value in digests if isinstance(value, str)
                                and re.fullmatch(r"[0-9a-f]{64}", value)}
                if fingerprints:
                    legacy_drops.append((position, row.get("timestamp"), fingerprints))
            before = str(row.get("before") or "")
            if before:
                # The archive position matters even if a stale summary carries a later time.
                preserve = merge.get("preserve_summaries")
                if (merge.get("merged_clear") == _record_digest(row)
                        and isinstance(preserve, list) and all(isinstance(item, str) for item in preserve)):
                    allowed = set(preserve)
                    summaries = [(at, summary) for at, summary in summaries
                                 if _record_digest(summary) in allowed]
                else:
                    summaries.clear()
                cut = max(cut, before)
            elif "merged_clear" in row:
                previous_marker = row
        elif kind == "summary":
            summaries.append((position, row))
            all_summaries.append(row)
        else:
            records.append(row)
    if legacy_drops and summaries:
        dropped.update(_legacy_dropped_summaries(legacy_drops, records, all_summaries, summaries, attributed))
    return records, dropped, cut, [summary for _, summary in summaries]


def _legacy_dropped_summaries(
    markers: list[tuple[int, object, set[str]]], records: list[dict], all_summaries: list[dict],
    summaries: list[tuple[int, dict]], attributed: set[str],
) -> set[str]:
    """Keep unknown legacy removals from restoring an older summary.

    An old marker could name only a shortened live copy that never reached the
    archive. If its fingerprint is unaccounted for, there is no proof that an
    older summary is unrelated. Leave ordinary turns intact and allow summaries
    that are provably after the removal in both position and time.
    """
    unresolved = set().union(*(digests for _, _, digests in markers)) - attributed
    for row in chain(records, all_summaries):
        if not unresolved:
            break
        if row.get("type") != "summary" or row.get("truncated") is not True:
            unresolved.discard(_record_digest(row))
    if not unresolved:
        return set()
    uncertain = [(position, stamp) for position, stamp, digests in markers
                 if digests & unresolved]
    last_position = max(position for position, _ in uncertain)
    stamps = [stamp for _, stamp in uncertain]
    last_time = max(stamps) if all(_is_local_history_time(stamp) for stamp in stamps) else None
    return {
        _record_digest(row) for position, row in summaries
        if position <= last_position or last_time is None
        or not _is_local_history_time(row.get("timestamp")) or row["timestamp"] <= last_time
    }


def _is_local_history_time(value: object) -> bool:
    instant = _parse_instant(value)
    return instant is not None and instant.tzinfo is None and instant.isoformat() == value


def _summary_source_digest(row: dict) -> str | None:
    source = row.get("untrimmed_summary_digest")
    return source if isinstance(source, str) and re.fullmatch(r"[0-9a-f]{64}", source) else None


def _possible_summary_sources(summary: dict, archived: list[dict]) -> Iterator[dict]:
    """Find archive records that share a shortened summary's surviving identity."""
    identity = {key: summary[key] for key in ("compact_id", "timestamp", "covers_before")
                if isinstance(summary.get(key), str) and summary[key]}
    return (row for row in archived if all(row.get(key) == value for key, value in identity.items()))


def _first_removed_turn(archived: list[dict], dropped: set[str], cut: str) -> str | None:
    first = None
    for row in archived:
        if _record_digest(row) not in dropped:
            continue
        at = row.get("timestamp")
        if not _is_local_history_time(at):
            return ""
        if at >= cut and (first is None or at < first):
            first = at
    return first


def _earliest_history_time(values: Iterable[object]) -> str | None:
    first = None
    for value in values:
        if not _is_local_history_time(value):
            return ""
        if first is None or value < first:
            first = value
    return first


def _shared_history_timestamp(stamp: str, archived: list[dict], shown: list[dict]) -> bool:
    """A boundary is ambiguous if either view has a tie or they name different rows."""
    archive_rows = [row for row in archived if row.get("timestamp") == stamp]
    shown_rows = [
        row for row in shown if row.get("type") != "summary" and row.get("timestamp") == stamp
    ]
    return (
        len(archive_rows) > 1 or len(shown_rows) > 1
        or bool(archive_rows and shown_rows
                and _record_digest(archive_rows[0]) != _record_digest(shown_rows[0]))
    )


def _summary_may_cover_removal(summary: dict, removed_at: str, tied: bool) -> bool:
    covers = summary.get("covers_before")
    # The boundary names the first retained row. Only a unique boundary can
    # exclude a removed row with exactly that timestamp.
    return (
        not removed_at or not _is_local_history_time(covers)
        or covers > removed_at or (covers == removed_at and tied)
    )


def _summary_survives_history_drop(
    summary: dict, *, cut: str, dropped: set[str], first_removed: str | None,
    tied_removal: bool = False,
) -> bool:
    """A summary must prove its coverage stays on the visible side of every removal."""
    covers = summary.get("covers_before")
    if cut:
        # A summary after a clear must both cover and have been written in the
        # new history. Missing or incomparable times cannot establish either.
        written = summary.get("timestamp")
        if not all(_is_local_history_time(value) for value in (cut, covers, written)):
            return False
        if not cut < covers <= written:
            return False
    if first_removed is not None and _summary_may_cover_removal(summary, first_removed, tied_removal):
        return False
    return not dropped or (
        _record_digest(summary) not in dropped
        and str(summary.get("untrimmed_summary_digest") or "") not in dropped
    )


_ArchiveLine = TypeVar("_ArchiveLine", bytes, str)


def _filter_archive_lines(
    lines: list[_ArchiveLine], standing: list[dict], *, dropped: set[str], cut: str,
    kept_counts: Counter[str], retired_sources: set[str] | None = None,
) -> list[_ArchiveLine]:
    """Keep original lines and spend each retained record's count across archive days."""
    survivors: list[_ArchiveLine] = []
    for line in lines:
        parsed = _archive_row(line, refuse_damaged_drop=True)
        if parsed is None:
            survivors.append(line)
            continue
        kind = parsed.get("type")
        if kind == _HISTORY_DROP_TYPE:
            survivors.append(line)
            continue
        if kind == "summary":
            # Compare the full records, including JSON types (true is not 1).
            if any(parsed == row and _record_digest(parsed) == _record_digest(row) for row in standing):
                survivors.append(line)
            elif retired_sources is not None and parsed.get("truncated") is not True:
                digest = _record_digest(parsed)
                if digest in dropped:
                    retired_sources.add(digest)
            continue
        digest = _record_digest(parsed)
        if (cut and str(parsed.get("timestamp", "")) <= cut) or digest in dropped:
            # Already out of the view; the marker that hides it stays.
            survivors.append(line)
            continue
        if kept_counts[digest]:
            kept_counts[digest] -= 1
            survivors.append(line)
    return survivors


class SessionMetadataError(OSError):
    """The session metadata could not be safely read or committed."""


class ClearHistoryError(OSError):
    """A session clear failed and its available rollback has been attempted."""


# Two Session objects in this process can refer to the same file. Keep the
# read/merge/replace together so an append cannot restore a previous setting.
_META_WRITE_LOCK = threading.Lock()
_META_IO_ATTEMPTS = 5
_HISTORY_WRITE_LOCKS = tuple(threading.Lock() for _ in range(32))
_HISTORY_STATE_KEYS = (
    "history_revision", "message_count", "compact_count", "last_compact_at", "updated_at",
)
_HISTORY_STATE_FILE = "history-checkpoint.json"
# At the supported daily path of 269 units, its sibling checkpoint is 264.
_WINDOWS_CHECKPOINT_PATH_LIMIT = 264


def _history_checkpoint_io_path(path: Path) -> Path:
    if os.name == "nt":
        units = _windows_path_units(path)
        if _WINDOWS_PATH_LIMIT <= units <= _WINDOWS_CHECKPOINT_PATH_LIMIT:
            return _ordinary_extended_path(path)
    return path


def _serialize_history(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        lock = _HISTORY_WRITE_LOCKS[hash(self._dir) % len(_HISTORY_WRITE_LOCKS)]
        with lock:
            return method(self, *args, **kwargs)

    return run


def _retry_meta_sharing(error: OSError, attempt: int, *, reading: bool = False) -> bool:
    winerror = getattr(error, "winerror", None)
    # The Windows CRT used by os.open can flatten sharing violations to EACCES.
    crt_denied = reading and os.name == "nt" and winerror is None and error.errno == errno.EACCES
    if attempt + 1 == _META_IO_ATTEMPTS or (winerror not in (5, 32, 33) and not crt_denied):
        return False
    time.sleep(0.01 * 2**attempt)
    return True


def _meta_stat(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    kind = special_file_kind(info.st_mode)
    if kind or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise NotARegularFile(f"session metadata is {kind or 'a reparse point'}")
    if info.st_nlink != 1:
        raise NotARegularFile("session metadata has multiple links")
    return info


def _meta_revision(info: os.stat_result | None) -> tuple | None:
    if info is None:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _open_snapshot(path: Path):
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    return open(path, "rb", opener=lambda name, _: os.open(name, flags))


def _read_metadata_snapshot(path: Path) -> tuple[bytes | None, tuple | None]:
    for attempt in range(_META_IO_ATTEMPTS):
        try:
            revision = _meta_revision(_meta_stat(path))
            if revision is None:
                return None, None
            with _open_snapshot(path) as stream:
                if revision != _meta_revision(os.fstat(stream.fileno())):
                    continue
                data = stream.read()
                if (revision == _meta_revision(os.fstat(stream.fileno()))
                        and revision == _meta_revision(_meta_stat(path))):
                    return data, revision
        except OSError as error:
            if not _retry_meta_sharing(error, attempt, reading=True):
                raise
    raise SessionMetadataError("session metadata changed during read")


def _decode_meta(data: bytes, session_id: str) -> dict:
    # Decode after the snapshot handle is closed, so parsing can't block a Windows writer.
    try:
        meta = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise SessionMetadataError("invalid session metadata") from None
    if (not isinstance(meta, dict) or meta.get("session_id") != session_id
            or ("sandbox" in meta and meta["sandbox"] not in SANDBOX_MODES)):
        raise SessionMetadataError("invalid session metadata")
    return meta


@contextmanager
def _staged_session_file(path: Path, lines: Iterable[str] | Iterable[bytes], *, binary: bool = False):
    staged = None
    # Keep an abandoned archive stage below MAX_PATH even in a 248-unit directory,
    # so the ordinary session deletion can remove it after an interrupted process.
    prefix = ".r" if binary else f".{path.stem}-"
    # Keep temporary checkpoint names as short as live history's staging names,
    # including when the final checkpoint still fits the ordinary Win32 limit.
    if os.name == "nt" and path.name == _HISTORY_STATE_FILE:
        prefix = ".history-"
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb" if binary else "w", encoding=None if binary else "utf-8",
            dir=path.parent, prefix=prefix, delete=False,
        ) as stream:
            staged = Path(stream.name)
            stream.writelines(lines)
            stream.flush()
            os.fsync(stream.fileno())
        yield staged
    finally:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                logger.warning("cannot remove staged session file")


def _publish_session_file(staged: Path, path: Path, revision: tuple | None, changed: str) -> None:
    for attempt in range(_META_IO_ATTEMPTS):
        if revision != _meta_revision(_meta_stat(path)):
            raise SessionMetadataError(changed)
        try:
            os.replace(staged, path)
        except OSError as error:
            if not _retry_meta_sharing(error, attempt):
                raise
        else:
            return


def _publish_session_snapshot(
    path: Path, data: bytes | None, revision: tuple | None, changed: str,
) -> tuple | None:
    if data is None:
        if revision != _meta_revision(_meta_stat(path)):
            raise SessionMetadataError(changed)
        path.unlink()
        return None
    with _staged_session_file(path, (data,), binary=True) as staged:
        written = _meta_revision(_meta_stat(staged))
        _publish_session_file(staged, path, revision, changed)
    return written


def _publish_rewind_archive(path: Path, data: bytes | None, revision: tuple | None) -> tuple | None:
    return _publish_session_snapshot(path, data, revision, "daily archive changed before rewind rewrite")


def _publish_history_checkpoint(
    path: Path, old: dict, new: dict, revision: tuple | None,
) -> tuple | None:
    data = json.dumps([old, new]).encode("utf-8")
    return _publish_session_snapshot(path, data, revision, "history checkpoint changed before save")


def _history_revision(path: Path) -> list[int]:
    return list(_meta_revision(_meta_stat(path)) or ())


def _history_prefix(base: list[int], actual: list[int]) -> bool:
    return base == actual or (len(base) == len(actual) == 4 and base[:2] == actual[:2]
                              and base[2] < actual[2])


def _history_state(meta: dict) -> dict:
    return {
        "history_revision": meta["history_revision"],
        "message_count": meta.get("message_count", 0),
        "compact_count": meta.get("compact_count", 0),
        "last_compact_at": meta.get("last_compact_at"),
        "updated_at": meta.get("updated_at", ""),
    }


def _rewrite_checkpoints(path: Path) -> list[dict]:
    checkpoint = _history_checkpoint_io_path(path.with_name(_HISTORY_STATE_FILE))
    data, _ = _read_metadata_snapshot(checkpoint)
    if data is None:
        return []
    try:
        states = json.loads(data)
        if not isinstance(states, list) or len(states) != 2:
            raise ValueError
        for state in states:
            if not isinstance(state, dict) or state.keys() != set(_HISTORY_STATE_KEYS):
                raise ValueError
            _validate_history_state(state)
    except (ValueError, RecursionError):
        raise SessionMetadataError("invalid history checkpoint") from None
    return states


def _validate_history_state(meta: dict) -> None:
    for key in ("message_count", "compact_count"):
        count = meta.get(key, 0)
        if type(count) is not int or count < 0:
            raise SessionMetadataError("invalid session metadata")
    if "history_revision" in meta:
        revision = meta["history_revision"]
        if (not isinstance(revision, list) or len(revision) not in (0, 4)
                or any(type(value) is not int for value in revision)
                or (revision and revision[2] < 0)):
            raise SessionMetadataError("invalid history checkpoint")
    for key in ("last_compact_at", "updated_at"):
        if meta.get(key) is not None and not isinstance(meta[key], str):
            raise SessionMetadataError("invalid session metadata")


def _count_history_tail(path: Path, actual: list[int], start: int, *, untracked: bool) -> int:
    if not actual or start == actual[2]:
        return 0
    count = 0
    with _open_snapshot(path) as stream:
        if _meta_revision(os.fstat(stream.fileno())) != tuple(actual):
            raise SessionMetadataError("session history changed during recovery")
        stream.seek(start)
        offset = start
        while offset < actual[2]:
            line = stream.readline(actual[2] - offset)
            if not line:
                raise SessionMetadataError("session history changed during recovery")
            offset += len(line)
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("type", "message") != "message":
                continue
            if (untracked and offset == len(line) and record.get("role") == "system"
                    and record.get("content") == "[Session cleared]"):
                continue
            count += 1
    return count


def _legacy_history_is_current(meta: dict, history: list[int], revision: tuple | None) -> bool:
    if not history:
        return True
    active_at = _parse_instant(meta.get("updated_at"))
    # A setting can replace meta.json without accounting for newer history.
    return (revision is not None and history[3] <= revision[3]
            and (active_at is None
                 or datetime.fromtimestamp(history[3] / 1e9, tz=active_at.tzinfo) <= active_at))


def _recover_history_meta(
    path: Path, meta: dict, revision: tuple | None, *,
    appended: tuple[list[int], int, int] | None = None,
) -> dict:
    _validate_history_state(meta)
    actual = _history_revision(path)
    saved = meta.get("history_revision")
    if saved == actual:
        return meta

    base = meta
    untracked = False
    before, size, delta = appended if appended is not None else (actual, 0, 0)
    expected_size = (before[2] if before else 0) + size
    only_new_record = bool(appended and actual and actual[2] == expected_size)
    if saved is not None and _history_prefix(saved, actual):
        start = saved[2]
    else:
        # A rewrite checkpoint covers either side of the atomic history replacement.
        # It contains counters only. Settings always come from validated meta.json.
        checkpoint = next(
            (state for state in reversed(_rewrite_checkpoints(path))
             if _history_prefix(state["history_revision"], actual)), None,
        )
        if checkpoint is not None:
            base = {**meta, **checkpoint}
            start = checkpoint["history_revision"][2] if checkpoint["history_revision"] else 0
        elif saved == []:
            start = 0
        elif (saved is None and (appended is None or only_new_record)
              and _legacy_history_is_current(meta, before, revision)):
            # Keep intentional legacy counts and establish a byte checkpoint on write.
            return {**meta, "history_revision": actual,
                    "message_count": meta.get("message_count", 0) + delta}
        else:
            start = 0
            untracked = True
            base = {**meta, "message_count": 0}
    if base.get("history_revision") == before and only_new_record:
        added = delta
    else:
        added = _count_history_tail(path, actual, start, untracked=untracked)
    updated = (datetime.fromtimestamp(actual[3] / 1e9).isoformat()
               if actual else "")
    return {
        **base,
        "history_revision": actual,
        "message_count": base.get("message_count", 0) + added,
        "updated_at": max(meta.get("updated_at") or "", base.get("updated_at") or "", updated),
    }


def _merge_meta_settings(meta: dict, changes: dict) -> dict:
    merged = meta.copy()
    for key, value in changes.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


class Session:
    """Manages a single conversation session on disk.

    A session runs *in* an Agent — one directory. Every path it keeps is derived from
    that Agent, so the session never spells a ``.emrg`` path itself: a second derivation
    is a second convention, waiting to disagree with the first.
    """

    def __init__(self, session_id: str, agent: Agent | Path | str) -> None:
        self.session_id = session_id
        # A caller may still hand over the path — every factory below does — and the
        # wrapping happens here rather than at each of them, so exactly one place knows
        # that a path means an Agent.
        self._agent = as_agent(agent)
        self._dir = session_dir(self._agent, session_id)
        self._dir.mkdir(parents=True, exist_ok=True)

        # Initialize memory subdirectory
        self._memory_dir = self._dir / "memory"
        self._memory_dir.mkdir(exist_ok=True)

        # Initialize images subdirectory
        self.images_dir = self._dir / "images"
        self.images_dir.mkdir(parents=True, exist_ok=True)

        self._meta_path = self._dir / "meta.json"
        self._has_meta = False
        self._history_path = self._dir / "history.jsonl"
        self._llm_path = self._dir / "llm.jsonl"

        # A session written before the archives moved still holds them at its top level,
        # and construction is the one moment every opener passes through (issue #3048).
        self.migrate_daily_archives()

        self._message_count: int = 0
        self._compact_count: int = 0
        self._created_at: str = ""
        self._updated_at: str = ""
        self._last_compact_at: str | None = None
        # The session's sandbox tier, or None when the session has never been
        # given one (rant 2026-09-30T09:30:16). Stored, not defaulted: the
        # default belongs to the path that *starts* a turn — a client turn runs
        # at `workspace-write` when nothing was declared, while the upgrade
        # session's silence keeps meaning "unconfined" (`policy.DEFAULT_MODE`),
        # and a property that answered the default would erase that difference.
        self._sandbox: str | None = None
        # The grants the host named for this session on top of the tier, in the
        # order they were added (rant 2026-10-09T09:43:39), typed since issue
        # #2492 so a kind no dialect has to re-decide is stored beside the object
        # it names. Empty is the honest default: a session nobody has named a
        # grant for grants exactly what its tier and the default manifest derive.
        # Canonical targets only — the writer canonicalizes before storing, so a
        # reader never has to wonder which spelling was meant.
        self._sandbox_grants: list[RootGrant] = []
        # The default-manifest targets this session's host has withdrawn (issue
        # #2492). Per session, like the grants above and the tier: a default
        # applies without anyone typing anything, so "stop applying it" is state,
        # and the daemon is its only writer.
        self._sandbox_withheld: list[str] = []
        # How many delegations deep this session is (issue #2451): 0 for a session
        # a client or the scheduler started, parent + 1 for one a `subagent` call
        # started. It lives in `meta.json` rather than in a daemon table because
        # the *child* is the one that has to know its own depth — a child's
        # `subagent` call reads this, and a daemon restart must not reset the
        # count of a session that already exists on disk.
        self._depth: int = 0
        # The model this conversation asked for, or None when it follows the global
        # one (host request, 2026-12-14). A name, not a resolved triple: the
        # `[[llm.models]]` entry a name points at can be edited in config.toml
        # between two turns, and a session that stored the resolution would keep
        # the previous window and the previous image flag while the profile moved.
        # Its only reader resolves it per turn (`EmrgServer._choice_for_session`).
        self._model: str | None = None
        # The MCP servers this conversation starts, or None when it follows the
        # global configuration. A list (possibly empty) is an explicit choice:
        # the session enables exactly those servers, so a globally-on server can
        # be turned off here and a globally-off one turned on.
        self._mcp_servers: list[str] | None = None
        # Lazy-initialized memory store
        self._memory_store = None

    # ── Image support ─────────────────────────────────────────

    def save_image(self, data: bytes, label: str = "") -> str:
        """Save an image to the session images directory with dedup.

        Uses BLAKE2b hash for content-based dedup — same image pasted
        multiple times reuses the same file.

        Returns the filename (relative to images_dir).
        """
        h = hashlib.blake2b(data, digest_size=4).hexdigest()
        # Check for existing file with same hash
        for existing in self.images_dir.iterdir():
            if existing.is_file() and h in existing.name:
                return existing.name

        # Determine counter from existing images
        counter = 1
        for existing in self.images_dir.iterdir():
            if existing.is_file() and existing.name.startswith("img_"):
                try:
                    n = int(existing.name.split("_")[1])
                    if n >= counter:
                        counter = n + 1
                except (ValueError, IndexError):
                    pass

        # Use label as filename stem if provided (sanitized), else default
        if label:
            safe_label = "".join(c if c.isalnum() or c in "._-" else "_" for c in label)
            safe_label = safe_label[:40].rstrip("._") or "image"
        else:
            safe_label = f"Image{counter}"

        filename = f"{safe_label}_{h}.png"
        filepath = self.images_dir / filename

        # If filename collision (unlikely but possible), append counter
        while filepath.exists():
            filename = f"{safe_label}_{counter}_{h}.png"
            filepath = self.images_dir / filename
            counter += 1

        filepath.write_bytes(data)
        logger.info("image saved: %s (%d bytes)", filename, len(data))
        return filename

    # ── Identity ──────────────────────────────────────────────

    @property
    def agent(self) -> Agent:
        """The Agent — the directory — this session runs in."""
        return self._agent

    @property
    def cwd(self) -> Path:
        """The directory this session runs in: ``agent.base_dir``, read-only.

        A property rather than a field because the directory is decided once, when the
        session is built: a second assignment could put a session's files and its
        ``cwd`` in different places with nothing recording which one is right. The value
        is answered verbatim — a caller that passed a string reads that string back —
        so every existing reader of ``session.cwd`` is unchanged.
        """
        return self._agent.base_dir

    # ── Factory methods ───────────────────────────────────────

    @classmethod
    def create(cls, cwd: Path) -> Session:
        """Create a new session with a fresh session ID."""
        sid = generate_session_id(cwd)
        session = cls(sid, cwd)
        now = datetime.now().isoformat()
        session._created_at = now
        session._updated_at = now
        session._restore_meta(session._save_meta_with_title(None, create_only=True))
        logger.info("session created: %s in %s", sid, cwd)
        return session

    @classmethod
    def create_with_id(cls, session_id: str, cwd: Path) -> Session:
        """Open or create the session with a specific session ID (from client).

        The id is asked **before** the session is constructed, because constructing one
        creates its directory: a refused name would reach `mkdir` and come back as a
        platform error naming neither the id nor the rule it broke (issue #2598).
        """
        reason = session_id_refusal_reason(session_id)
        if reason is not None:
            raise UnsafeSessionId(f"{session_id!r} cannot name a session: {reason}")
        session = cls(session_id, cwd)
        now = datetime.now().isoformat()
        session._created_at = now
        session._updated_at = now
        session._restore_meta(session._save_meta_with_title(None, create_only=True))
        logger.info("session opened with given id: %s in %s", session_id, cwd)
        return session

    @classmethod
    def load(cls, session_id: str, cwd: Path) -> Session:
        """Load an existing session from disk."""
        session = cls(session_id, cwd)
        meta, revision = session._read_meta()
        if meta:
            session._restore_meta(_recover_history_meta(session._history_path, meta, revision))
        logger.info("session loaded: %s (%d messages)", session_id, session._message_count)
        return session

    def _restore_meta(self, meta: dict) -> None:
        if meta:
            self._message_count = meta.get("message_count", 0)
            self._compact_count = meta.get("compact_count", 0)
            self._created_at = meta.get("created_at", "")
            self._updated_at = meta.get("updated_at", "")
            self._last_compact_at = meta.get("last_compact_at")
            self._sandbox = meta.get("sandbox")
            stored_grants = meta.get("sandbox_grants")
            if isinstance(stored_grants, list):
                self._sandbox_grants = [
                    grant for grant in (RootGrant.from_wire(v) for v in stored_grants)
                    if grant is not None
                ]
            else:
                # A `meta.json` written before grants were typed (issue #2492):
                # the path list is the same fact in the older spelling, and a
                # session that predates the change must keep its boundary rather
                # than silently lose it on the next daemon restart.
                stored_roots = meta.get("sandbox_roots")
                if isinstance(stored_roots, list):
                    self._sandbox_grants = [
                        RootGrant.from_path(r) for r in stored_roots if isinstance(r, str)
                    ]
            stored_withheld = meta.get("sandbox_withheld")
            if isinstance(stored_withheld, list):
                self._sandbox_withheld = [r for r in stored_withheld if isinstance(r, str)]
            stored_depth = meta.get("depth")
            # `isinstance(..., int)` is not enough on its own: `True` is an int, and
            # a JSON `true` in this field would then read as depth 1.
            if isinstance(stored_depth, int) and not isinstance(stored_depth, bool):
                self._depth = max(0, stored_depth)
            stored_model = meta.get("model")
            # A name, or nothing: a `true`/`0` here is a file that was edited by
            # hand, and reading it as a name would send every request to a model
            # no profile has.
            if isinstance(stored_model, str) and stored_model.strip():
                self._model = stored_model.strip()
            stored_mcp = meta.get("mcp_servers")
            if isinstance(stored_mcp, list):
                seen_mcp: list[str] = []
                for entry in stored_mcp:
                    if isinstance(entry, str) and entry.strip() and entry.strip() not in seen_mcp:
                        seen_mcp.append(entry.strip())
                self._mcp_servers = seen_mcp

    # ── Properties ────────────────────────────────────────────

    @property
    def dir_path(self) -> Path:
        return self._dir

    @property
    def memory_dir(self) -> Path:
        return self._memory_dir

    @property
    def memory_store(self):
        """Lazy-initialized SessionMemoryStore for this session's memory."""
        if self._memory_store is None:
            self._memory_store = SessionMemoryStore(self._dir)
        return self._memory_store

    @property
    def message_count(self) -> int:
        return self._message_count

    @property
    def compact_count(self) -> int:
        return self._compact_count

    @property
    def title(self) -> str:
        """Return the session title (custom title or fallback to session ID)."""
        try:
            meta, _ = self._read_meta()
        except OSError:
            return self.session_id
        return meta.get("title", self.session_id)

    def rename(self, title: str) -> None:
        """Set a custom title for this session."""
        updated_at = datetime.now().isoformat()
        self._save_meta_with_title(title, changes={"updated_at": updated_at})
        self._updated_at = updated_at
        logger.info("session renamed: %s -> %s", self.session_id, title)

    # ── Delegation depth ──────────────────────────────────────

    @property
    def depth(self) -> int:
        """How many `subagent` delegations deep this session is; 0 at the top."""
        return self._depth

    def set_depth(self, depth: int) -> None:
        """Persist this session's delegation depth into ``meta.json``.

        The only writer of the key. Written only when non-zero, so a session that
        was never delegated to keeps the meta shape it has always had — the same
        reason the sandbox tier is written only when one was declared.
        """
        depth = int(depth)
        self._save_meta_with_title(None, changes={"depth": depth or None})
        self._depth = depth
        logger.info("session delegation depth set: %s -> %d", self.session_id, self._depth)

    # ── Model choice ──────────────────────────────────────────

    @property
    def model(self) -> str | None:
        """The model this session asked for, or ``None`` when it follows the global one."""
        return self._model

    def set_model(self, name: str | None) -> None:
        """Persist this session's model choice into ``meta.json``.

        The only writer of the key. ``None`` or an empty name means "follow the
        global model", which is a choice like any other and is stored by
        *removing* the key rather than by writing a name that happens to equal the
        current global one: the two would part the moment the global model moves.
        """
        cleaned = (name or "").strip() or None
        self._save_meta_with_title(None, changes={"model": cleaned})
        self._model = cleaned
        logger.info(
            "session model set: %s -> %s",
            self.session_id, cleaned or "global",
        )

    # ── MCP server choice ─────────────────────────────────────

    @property
    def mcp_servers(self) -> list[str] | None:
        """The MCP servers this conversation enables, or ``None`` to follow global."""
        return None if self._mcp_servers is None else list(self._mcp_servers)

    def set_mcp_servers(self, servers: list[str] | None) -> None:
        """Persist this conversation's MCP server selection into ``meta.json``.

        The only writer of the key. ``None`` hands the conversation back to the
        global default (stored by removing the key); a list — even an empty one
        — is an explicit choice and is written verbatim after normalizing names.
        """
        if servers is None:
            cleaned = None
        else:
            cleaned = []
            for entry in servers:
                if not isinstance(entry, str):
                    continue
                name = entry.strip()
                if name and name not in cleaned:
                    cleaned.append(name)
        self._save_meta_with_title(None, changes={"mcp_servers": cleaned})
        self._mcp_servers = cleaned
        logger.info(
            "session mcp servers set: %s -> %s",
            self.session_id,
            "global" if cleaned is None else ",".join(cleaned),
        )

    # ── Sandbox tier ──────────────────────────────────────────

    @property
    def sandbox(self) -> str | None:
        """This session's sandbox tier, or ``None`` when it has never had one.

        Read by the daemon as the *session* half of a turn's tier (rant
        2026-09-30T09:30:16). Deliberately not defaulted — see the attribute's
        comment in ``__init__``.
        """
        return self._sandbox

    def set_sandbox(self, mode: str) -> None:
        """Persist this session's sandbox tier into ``meta.json``.

        The only writer of the key, and it validates before writing: an unknown
        mode is refused and leaves the file untouched, so a typo cannot become a
        stored tier that every later turn inherits.
        """
        if mode not in SANDBOX_MODES:
            raise ValueError(
                f"unknown sandbox mode {mode!r} (expected one of {', '.join(SANDBOX_MODES)})"
            )
        self._save_meta_with_title(None, sandbox=mode)
        self._sandbox = mode
        logger.info("session sandbox tier set: %s -> %s", self.session_id, mode)

    @property
    def sandbox_grants(self) -> list[RootGrant]:
        """The host-named writable grants this session carries, in added order.

        A copy, so a reader cannot mutate the session's list by accident — the
        daemon injects this value into every tool call, and an injected list a
        tool could edit in place would be a second writer of a fact the daemon
        owns. Typed since issue #2492: the **kind** travels with the object it
        names, so a dialect never re-decides it from the disk.
        """
        return list(self._sandbox_grants)

    @property
    def sandbox_roots(self) -> list[str]:
        """The **paths** among this session's grants — the projection clients read.

        Clients and `meta.json` consumers have always spoken in paths, and the two
        filesystem kinds still are paths; a registry key is not, so it contributes
        none. This is a derived view of
        :attr:`sandbox_grants` and never a second store: it is computed on every
        read, so it cannot disagree with the typed list.

        Kept because the GUI's resume path reads ``meta.sandbox_roots`` (the
        ``sandbox_roots`` frame is the live source, this key the reopened one) and
        because a removal is still named by a path.
        """
        return [
            grant.target for grant in self._sandbox_grants
            if grant.kind != GRANT_REGISTRY
        ]

    @property
    def sandbox_withheld(self) -> list[str]:
        """Default-manifest targets this session's host has withdrawn."""
        return list(self._sandbox_withheld)

    def set_sandbox_grants(self, grants: "list[RootGrant] | tuple[RootGrant, ...]") -> None:
        """Replace this session's host-named writable grants and persist them.

        The **only** writer of the key, and it does not validate the grants: the
        refusals (``/``, the home directory, a grant covering a protected daemon
        file, a kind no platform enforces) belong to the daemon's command, which
        is where a person is waiting for an answer and where a refusal can name
        the reason. This method is storage. Its one precondition is the shape the
        reader depends on — a canonical target — and it canonicalizes rather than
        trusting the caller, so a symlink handed in here is stored as the path the
        enforcement layer will actually compare against.
        """
        cleaned = [
            grant._replace(target=canonical_target(grant)) for grant in grants
        ]
        self._save_meta_with_title(None, changes={
            "sandbox_grants": [grant.as_wire() for grant in cleaned] or None,
            "sandbox_roots": (
                [grant.target for grant in cleaned if grant.kind != GRANT_REGISTRY]
                if cleaned else None
            ),
        })
        self._sandbox_grants = cleaned
        logger.info(
            "session sandbox grants set: %s -> %d grant(s)",
            self.session_id, len(self._sandbox_grants),
        )

    def set_sandbox_roots(self, roots: "list[str] | tuple[str, ...]") -> None:
        """Replace this session's grants from **paths** — the pre-#2492 spelling.

        Kept as a named convenience rather than a second store: it converts to
        typed grants and calls :meth:`set_sandbox_grants`, so the one writer stays
        one writer. Its cost is stated where callers meet it —
        :meth:`~emrg.sandbox.grants.RootGrant.from_path` reads each kind off the
        disk — which is why the daemon and the delegation paths use the typed
        method and only a path-only caller reaches for this one.
        """
        self.set_sandbox_grants([RootGrant.from_path(str(root)) for root in roots])

    def set_sandbox_withheld(self, targets: "list[str] | tuple[str, ...]") -> None:
        """Replace the default-manifest targets this session withdraws."""
        cleaned = [str(target) for target in targets]
        self._save_meta_with_title(None, changes={"sandbox_withheld": cleaned or None})
        self._sandbox_withheld = cleaned
        logger.info(
            "session sandbox withheld set: %s -> %d target(s)",
            self.session_id, len(self._sandbox_withheld),
        )

    # ── Message persistence ───────────────────────────────────

    def _history_dir(self) -> Path:
        """The subdirectory this session's per-day archives live in."""
        return self._dir / DAILY_HISTORY_DIR

    def _daily_history_path(self) -> Path:
        """Return the daily history file path for today."""
        date_str = datetime.now().strftime("%y%m%d")
        return self._history_dir() / f"history_{date_str}.jsonl"

    @_serialize_history
    def migrate_daily_archives(self) -> list[Path]:
        """Move per-day archives written at the top level into ``history/``.

        Called from ``__init__``, so every opener — a client turn, the scheduler, a
        subagent — leaves the directory in one layout, rather than the layout depending on
        which code path happened to open it. A session with nothing to move pays one
        listing of its own directory and writes nothing.

        A name already present in ``history/`` is merged line by line, not replaced: the
        two files are the same day's record, and the one already there may be the older of
        them. Returns the destinations, in the order they were handled.
        """
        target = self._history_dir()
        moved: list[Path] = []
        try:
            entries = sorted(self._dir.iterdir())
        except OSError as exc:
            # Opening the session can still use its live history. Archive consumers
            # check completeness separately before they list or rewrite a transcript.
            logger.warning(
                "session %s: cannot list %s to migrate archives: %s",
                self.session_id, self._dir, exc,
            )
            return moved
        for entry in entries:
            if not _DAILY_ARCHIVE_NAME.match(entry.name):
                continue
            destination = target / entry.name
            try:
                io_source = _daily_archive_io_path(entry)
                # The workspace can hold a FIFO at this name. Only regular files
                # can be migrated, and a legacy source can also reach MAX_PATH.
                if not io_source.is_file():
                    continue
                io_destination = _prepare_daily_archive(destination)
                if io_destination.exists():
                    _merge_archive(io_source, destination, io_destination)
                else:
                    # `replace` is a rename inside one directory tree: the archive keeps
                    # its bytes and its inode instead of being copied across the disk.
                    io_source.replace(io_destination)
            except (OSError, NotARegularFile) as exc:
                logger.warning(
                    "session %s: cannot move %s into %s: %s",
                    self.session_id, entry.name, target, exc,
                )
                continue
            moved.append(destination)
        if moved:
            logger.info(
                "session %s: moved %d daily archive(s) into %s",
                self.session_id, len(moved), target,
            )
        return moved

    @_serialize_history
    def append_message(self, record: dict) -> None:
        """Append a message record to both history.jsonl and daily history.

        Timestamp is always the first field for readability.
        Automatically sets timestamp if not provided.
        """
        if "timestamp" not in record:
            record["timestamp"] = datetime.now().isoformat()

        # Ensure timestamp is first key
        entry = {"timestamp": record.pop("timestamp")}
        entry.update(record)

        line = json.dumps(entry, ensure_ascii=False)
        history_bytes = (line + os.linesep).encode("utf-8")

        # Write to main history
        _refuse_a_non_regular_subject(self._history_path)
        if not self._has_meta:
            try:
                # Initialize a new direct Session before its first history record.
                self._save_meta_with_title(None, create_only=True)
            except OSError:
                # An already open session still writes history if metadata is unavailable.
                pass
        before = _history_revision(self._history_path)
        with open(self._history_path, "ab") as f:
            f.write(history_bytes)

        # Write to daily history. The subdirectory is created here rather than by the path
        # helper: a path helper that writes is a second writer, and a fresh session has no
        # archive yet.
        _append_daily_archive(self._daily_history_path(), line)

        # message_count counts message-type records only — tool_result / summary
        # records are persisted but do not inflate the user-facing message count
        # (rant 2026-08-31T14:18:14: count previously grew for every record,
        # including tool_results, and compact never decremented it).
        delta = int(record.get("type", "message") == "message")
        self._message_count += delta
        self._updated_at = datetime.now().isoformat()
        try:
            meta = self._save_meta_with_title(
                None, changes={"updated_at": self._updated_at},
                history_append=(before, len(history_bytes), delta),
            )
            self._message_count = meta["message_count"]
            self._compact_count = meta.get("compact_count", 0)
            self._last_compact_at = meta.get("last_compact_at")
        except OSError:
            # History is already on disk. A retry of the append would duplicate it.
            logger.warning("session metadata update skipped after history append")

    def append_llm(self, record: dict) -> None:
        """Append an LLM request/response record to llm.jsonl.

        Automatically rotates the file when it exceeds 50 MB, keeping
        up to 2 backup files (llm.jsonl.1, llm.jsonl.2).
        """
        if "timestamp" not in record:
            record["timestamp"] = datetime.now().isoformat()

        entry = {"timestamp": record.pop("timestamp")}
        entry.update(record)

        line = json.dumps(entry, ensure_ascii=False) + "\n"

        # Rotate if file exceeds max size
        self._rotate_llm_log()

        _refuse_a_non_regular_subject(self._llm_path)
        with open(self._llm_path, "a", encoding="utf-8") as f:
            f.write(line)

    def _stray_generations(self) -> list[Path]:
        """Backup generations numbered at or above ``_LLM_LOG_BACKUP_COUNT``.

        The directory is listed and each name read, rather than the numbering being
        counted up to the first absent one: a gap must not hide the generations past
        it. Only a name that is exactly ``<live>.<digits>`` is a generation — the
        suffix has to be ASCII digits, so no other file and no spelled-out numeral is
        taken for one.
        """
        prefix = self._llm_path.name + "."
        try:
            entries = list(self._llm_path.parent.iterdir())
        except OSError:
            return []
        strays = []
        for entry in entries:
            if not entry.name.startswith(prefix):
                continue
            suffix = entry.name[len(prefix):]
            if not (suffix.isascii() and suffix.isdigit()):
                continue
            if int(suffix) >= _LLM_LOG_BACKUP_COUNT:
                strays.append(entry)
        return strays

    def _rotate_llm_log(self) -> None:
        """Rotate llm.jsonl if it exceeds _LLM_LOG_MAX_BYTES."""
        if not self._llm_path.exists():
            return
        try:
            size = os.path.getsize(self._llm_path)
        except OSError:
            return
        if size < _LLM_LOG_MAX_BYTES:
            return

        # Shift the backups down, dropping the oldest: .{n-1} → .n, …, .1 → .2,
        # main → .1. Every generation numbered at or above the count goes, wherever
        # it sits in the numbering, so the set that remains is the live log plus
        # _LLM_LOG_BACKUP_COUNT backups and no more.
        #
        # The strays are enumerated, not counted up to. A session can hold .4 with
        # no .3 — a numbering left by a directory that was restored, copied or
        # edited by hand — and a sweep that stopped at the first absent name would
        # leave that generation behind for the rest of the session's life, while
        # the shift below deleted the second-newest and preserved the oldest: the
        # wrong two to keep. A session written by the loop this replaces carries a
        # third generation too, which the same list removes.
        for stray in self._stray_generations():
            stray.unlink(missing_ok=True)
        for i in range(_LLM_LOG_BACKUP_COUNT - 1, 0, -1):
            old = Path(str(self._llm_path) + f".{i}")
            if old.exists():
                old.rename(Path(str(self._llm_path) + f".{i + 1}"))

        # Rename current to .1
        backup_path = Path(str(self._llm_path) + ".1")
        self._llm_path.rename(backup_path)

    # ── History reading ───────────────────────────────────────

    def _read_history(self) -> list[dict]:
        """Read all records from history.jsonl."""
        if not self._history_path.exists():
            return []
        _refuse_a_non_regular_subject(self._history_path)
        records = []
        with open(self._history_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        logger.warning("corrupt line in history.jsonl, skipping")
        return records

    def _daily_archive_entries(self) -> list[Path]:
        root_entries = list(self._dir.iterdir())
        # A legacy source can still contain a clear marker or a copy of the tail
        # that a later successful migration would merge back into a trimmed file.
        if any(_DAILY_ARCHIVE_NAME.fullmatch(entry.name) for entry in root_entries):
            raise OSError("daily archive migration is incomplete")
        directory = self._history_dir()
        if directory not in root_entries:
            return []
        return sorted(entry for entry in directory.iterdir() if _DAILY_ARCHIVE_NAME.fullmatch(entry.name))

    def _archive_records(self) -> tuple[list[dict], set[str], str, list[dict]]:
        """Every record the per-day archives hold, oldest first, and what was taken out.

        The archive is append-only between rewinds — `append_message` writes it, and
        only `rewind_to` takes anything back out — so it is the one place the whole
        conversation survives a compaction. Three kinds of line are not transcript
        records and come back separately: a `history_drop` marker, which names what a
        removal took out; a `summary`, which stands in for the records it covers; and a
        line that does not parse.

        A summary is separated because it is not a record of the conversation but a note
        about it: one is written per compaction, so a long session accumulates hundreds,
        and the display shows the boundary it is living behind — the summary
        `history.jsonl` holds — not every boundary the conversation ever had. A rewind
        still needs summaries after the latest clear marker. Position relative to
        the marker proves archive order, and `covers_before` describes coverage.

        A marker names what it took out in one of two ways. `digests` is the
        content-removal spelling: a handful of records, named one by one. `before` is the
        clearing spelling: an instant, and records at or before it are hidden. The second
        exists because a cleared session can hold thousands of records, and a digest list
        for them would be a longer line than the conversation it describes.

        Files are read in name order and rows in their stored order. Migration can
        append older rows with notes that keep their clear boundaries intact.
        An unavailable day or a damaged line that may contain a drop marker
        invalidates the whole view.
        """
        return _collect_archive_history(self._iter_archive_rows())

    def _iter_archive_rows(self) -> Iterator[dict]:
        for entry in self._daily_archive_entries():
            io_path = _daily_archive_io_path(entry)
            _refuse_a_non_regular_subject(entry, io_path=io_path)
            with _open_snapshot(io_path) as stream:
                for line in _iter_archive_lines(stream):
                    if (parsed := _archive_row(line, refuse_damaged_drop=True)) is not None:
                        yield parsed
                    elif line.strip():
                        logger.warning("corrupt line in %s, skipping", entry.name)

    @_serialize_history
    def read_transcript(self) -> list[dict]:
        """The conversation as the interface shows it — everything, not only the tail.

        `_read_history` answers the model's question: what does the context hold. A
        compaction is allowed to shrink that answer. The interface's question is a
        different one — what did this conversation say — and the per-day archives hold
        every record ever written, in order, because nothing rewrites them.

        The two are joined at the oldest record `history.jsonl` still holds. Everything
        the archive has *before* that instant was summarized away by a compaction and
        belongs in the transcript. Everything from that instant on is taken from
        `history.jsonl` itself. That boundary is also why a rewind cuts the archive
        (`rewind_to`): the join hides the removed records only while they sit at or
        after it, and a record appended after the cut moves the boundary past them. Two
        writes remove records rather than truncate — `drop_history_records` for a
        content removal, `clear` for the whole conversation — and neither can take
        anything out of an archive, so each names what it took out in a `history_drop`
        marker, subtracted here: by digest for the records a removal named, by instant
        for the whole conversation a clear ended.

        A summary never joins that prefix. One is written per compaction, so a long
        conversation accumulates hundreds of them, and the screen shows the boundary it
        is living behind — the summary `history.jsonl` holds — not every boundary the
        conversation ever had. A rewind reads the archive's summaries directly.

        A session that has never been compacted reads exactly as `_read_history` does: an
        empty archive, or one whose records all belong to the live window, contributes no
        prefix. Compared as strings, which is chronological for the naive local timestamps
        `append_message` writes.
        """
        archived, dropped, cut, _summaries = self._archive_records()
        return self._compose_transcript(archived, dropped, cut)

    def _compose_transcript(
        self, archived: list[dict], dropped: set[str], cut: str,
    ) -> list[dict]:
        """Join the archive's prefix onto `history.jsonl` — `read_transcript`'s read.

        Split out because a rewind needs the same sequence and the same archive reading
        it came from: composing it twice would mean reading 200 MB of daily archives
        twice to answer one question.
        """
        live = self._read_history()
        if not live:
            return []
        boundary = next(
            (str(r.get("timestamp", "")) for r in live if r.get("type") != "summary"),
            "",
        )
        if not boundary:
            # A rewind can land exactly on a summary, leaving `history.jsonl` holding
            # nothing else. The summary remembers the boundary the first surviving record
            # would have given, so the screen keeps what the compaction put behind it
            # instead of collapsing to that one line.
            boundary = next(
                (
                    str(r.get("covers_before") or "")
                    for r in reversed(live)
                    if r.get("type") == "summary"
                ),
                "",
            )
        prefix = [
            r for r in archived
            if boundary
            and str(r.get("timestamp", "")) < boundary
            # A row tied with the clear cannot be proved to have survived it.
            and not (cut and str(r.get("timestamp", "")) <= cut)
        ] if archived else []
        transcript = prefix + live
        if not dropped:
            return transcript
        return [r for r in transcript if _record_digest(r) not in dropped]

    # ── Rewind ────────────────────────────────────────────────

    def _append_archive_record(self, record: dict) -> None:
        """Append one record to today's per-day archive, leaving `record` alone.

        `append_message` writes both files in one step because it grows a conversation:
        one record, appended twice. `compact` replaces records instead, so it rewrites
        `history.jsonl` whole and owes the archive this one line — the line a rewind
        later reads a summary back out of.
        """
        entry = {"timestamp": record.get("timestamp", "")}
        entry.update({k: v for k, v in record.items() if k != "timestamp"})
        daily_path = self._daily_history_path()
        try:
            _append_daily_archive(daily_path, json.dumps(entry, ensure_ascii=False))
        except (OSError, NotARegularFile) as exc:
            # Logged, not raised: the summary is still in `history.jsonl`, so the
            # conversation is intact. What is lost is the deep history a later rewind
            # could have rebuilt out of it, and a failed append is not a reason to
            # abandon the compaction that is already half written.
            logger.warning(
                "session %s: cannot record a summary in %s: %s",
                self.session_id, daily_path.name, exc,
            )

    @_serialize_history
    def rewind_to(
        self, index: int, *, report_metadata_error: bool = True,
    ) -> tuple[list[dict], list[dict]]:
        """Cut the conversation at `index` and make the cut stick on disk.

        `index` is a position in the displayed transcript — the sequence `list_history`
        handed the client — and the record at it goes too.

        What `history.jsonl` keeps is the model's context, not a copy of the screen:
        the newest summary standing over what the cut keeps, followed by the records
        that summary does not cover. The records behind it stay in the per-day archives,
        where the screen reads them from. Writing the screen back instead is what
        handed a compaction a transcript it had already summarized away — 80,832
        records, 26.6 MB, 49 serialized requests and 1,019 s for one compaction
        (measured 2026-12-07).

        That summary may have to come from the archive rather than from the screen:
        `_compose_transcript` never puts an archived summary in the display, so a cut
        that lands behind the live window keeps raw records only, and looking for a
        summary among them finds none. Reading `kept` alone and falling back to it is
        what wrote 90,809 raw records back into a 90,813-record session — 11.9M tokens
        against a 1,048,576-token window, every request refused with 400, and the
        archive cut then deleting the summaries because the new file held none
        (measured 2026-12-11; the same 80,832-record shape the docstring above records).

        The archives are cut with it. A rewind alone hides the removed records,
        because the display joins the archive only up to `history.jsonl`'s first
        record; append one new record and compact again and that boundary moves past
        the removed region, at which point the archive hands them back.

        Returns the new `history.jsonl` and descriptors naming what the screen lost.
        Raises IndexError for an index the transcript does not have and OSError
        if the archives or live history cannot be read or rewritten safely.
        A caller reporting the committed cut can suppress a subsequent metadata
        error. The published checkpoint still identifies the new counters.
        """
        archived, dropped, cut, summaries = self._archive_records()
        shown = self._compose_transcript(archived, dropped, cut)
        if index < 0 or index >= len(shown):
            raise IndexError(f"record_index {index} out of range (0-{len(shown) - 1})")
        kept = shown[:index]
        # A digest can identify a removed turn that is already absent from
        # `shown` but was included in a previously written summary.
        first_removed = _first_removed_turn(archived, dropped, cut) if dropped else None
        tied_removal = bool(first_removed and _shared_history_timestamp(first_removed, archived, shown))

        def survives(summary):
            return _summary_survives_history_drop(
                summary, cut=cut, dropped=dropped, first_removed=first_removed,
                tied_removal=tied_removal,
            )

        for summary_at in range(len(kept) - 1, -1, -1):
            summary = kept[summary_at]
            if summary.get("type") != "summary" or not survives(summary):
                continue
            archive_summary = self._summary_for_archive(summary, summaries)
            if not survives(archive_summary):
                continue
            if (dropped and archive_summary is summary and summary.get("truncated") is True
                    and _summary_source_digest(summary) is None
                    and any(_record_digest(row) in dropped for row in _possible_summary_sources(summary, summaries))):
                continue
            if cut:
                digest = _record_digest(archive_summary)
                if not any(row == archive_summary and _record_digest(row) == digest for row in summaries):
                    continue
            if not str(summary.get("covers_before") or ""):
                logger.warning(
                    "session %s: summary %s carries no covers_before, so the records it "
                    "stands in for stay out of the model's context after this rewind",
                    self.session_id, summary.get("compact_id"),
                )
            new_history = [summary] + [r for r in kept[summary_at + 1:] if r.get("type") != "summary"]
            break
        else:
            # A migrated archive can put older records after the cut point.
            # Bound coverage by every discarded turn, not just the first one.
            dropped_at = _earliest_history_time(
                row.get("timestamp") for offset, row in enumerate(shown[index:])
                if offset == 0 or row.get("type") != "summary"
            )
            candidates = [
                s for s in summaries
                if kept and dropped_at and _is_local_history_time(covers := s.get("covers_before"))
                and covers <= dropped_at
                and survives(s)
            ]
            if (any(s["covers_before"] == dropped_at for s in candidates)
                    and _shared_history_timestamp(dropped_at, archived, shown)):
                # The same instant can name several records at opposite sides of the cut.
                candidates = [s for s in candidates if s["covers_before"] < dropped_at]
            archive_summary = summary = max(candidates, key=lambda s: s["covers_before"], default=None)
            new_history = [r for r in kept if r.get("type") != "summary"]
            if summary is not None:
                new_history = [summary] + [
                    r for r in new_history
                    if str(r.get("timestamp", "")) >= summary["covers_before"]
                ]

        shortened_to_archive = None
        if archive_summary is summary and summary is not None and summary.get("truncated") is True:
            digest = _record_digest(summary)
            if not any(row == summary and _record_digest(row) == digest for row in summaries):
                shortened_to_archive = summary

        previous = self._history_meta_for_rewrite()
        standing = [archive_summary] if archive_summary is not None else []
        with self._trim_daily_archives(
            standing, kept, dropped=dropped, cut=cut, shortened=shortened_to_archive,
        ) as left:
            changes = self._replace_history(new_history, previous)
        try:
            self._save_history_meta(changes)
        except (OSError, UnicodeError):
            if report_metadata_error:
                raise
            # The live revision already selects the committed counters in the checkpoint.
            # A retry using an index from the old view could cut the wrong records.
            logger.warning("session metadata update unavailable after committed rewind")
        logger.info(
            "session %s: rewound to %d — history.jsonl holds %d record(s), "
            "%d record(s) left the archives",
            self.session_id, index, len(new_history), left,
        )
        return new_history, [
            {
                "record_index": i,
                "kind": str(r.get("type", "message") or "message"),
                "role": r.get("role"),
            }
            for i, r in enumerate(shown) if i >= index
        ]

    def _summary_for_archive(self, summary: dict, archived: list[dict]) -> dict:
        """Resolve a shortened live summary to its one verifiable archive source."""
        if summary.get("truncated") is not True:
            return summary
        digest = _record_digest(summary)
        if any(row == summary and _record_digest(row) == digest for row in archived):
            # A bounded copy already persisted after an unresolved cut.
            return summary

        original = None
        for candidate in self._original_summaries(summary, archived):
            if original is not None:
                return summary
            original = candidate
        return original if original is not None else summary

    def _original_summaries(self, summary: dict, archived: list[dict]) -> Iterator[dict]:
        """Find archive records proven to be possible sources of a shortened summary."""
        content = summary.get("content")
        if summary.get("truncated") is not True or not isinstance(content, str):
            return

        digest = _record_digest(summary)
        source_digest = _summary_source_digest(summary)
        budget = None
        if "untrimmed_summary_digest" in summary:
            if source_digest is None:
                return
        else:
            # Legacy rows need a retained source prefix and compaction metadata.
            # The replay must match the complete row, including its last notice.
            if not all(isinstance(summary.get(key), str) and summary[key]
                       for key in ("timestamp", "covers_before")):
                return
            notice_start = "\n\n[truncated on compaction: "
            prefix, _, notice = content.rpartition(notice_start)
            match = re.match(
                r"this record held ([0-9]{1,19}) chars, and one "
                r"record of the retained tail may hold at most ([0-9]{1,19});", notice,
            )
            if not prefix or notice_start.startswith(prefix) or match is None:
                return
            total, budget = map(int, match.groups())
            if not 0 < budget < total:
                return

        exact = []
        repeated = []
        overlaps_notice = False
        for candidate in archived:
            full = candidate.get("content")
            if candidate.get("truncated") or not isinstance(full, str):
                continue
            projected = {**candidate, "content": content, "truncated": True}
            if source_digest is not None:
                projected["untrimmed_summary_digest"] = source_digest
            if projected != summary or _record_digest(projected) != digest:
                continue
            if budget is not None:
                if len(full) < total:
                    continue
                if len(full) > total:
                    # The last notice gives the preceding length. If the surviving
                    # prefix fits inside a direct trim to that length, it also fits
                    # through earlier larger cuts that retained source text.
                    previous = self._trim_record(candidate, total)
                    prior_prefix = previous["content"].rpartition(notice_start)[0]
                    if len(prior_prefix) < len(prefix):
                        if prefix.startswith(prior_prefix):
                            overlaps_notice = True
                        continue
                    if _record_digest(self._trim_record(previous, budget)) == digest:
                        repeated.append(candidate)
                    continue
                if _record_digest(self._trim_record(candidate, budget)) != digest:
                    continue
            elif _record_digest(candidate) != source_digest:
                continue
            exact.append(candidate)
        if exact:
            # Keep the older exact replay contract. A repeated replay is an
            # inference used only when there is no direct match for the notice.
            yield from exact
        elif not overlaps_notice:
            yield from repeated

    @contextmanager
    def _trim_daily_archives(
        self,
        standing: list[dict],
        kept_display: list[dict],
        *,
        dropped: set[str],
        cut: str,
        shortened: dict | None,
    ) -> Iterator[int]:
        """Apply the archive cut while publishing live history. Yield the number cut.

        Match the displayed records that survived the cut to their exact archive
        copies. Display order can differ from archive order, and a displayed
        record can have no archive copy. A summary survives only if selected.
        A `history_drop` marker always survives: a reader subtracts what it names, so
        dropping the marker would resurrect a content removal. A line that does not
        parse survives too — it is not a record, and it is not this rewrite's to lose.

        A day whose lines all survive is not rewritten at all, so a cut made today
        leaves last month's file with its mtime. Retain the old bytes for rollback
        until the live replacement succeeds. If the summary has no verified full
        source, archive the surviving shortened record as part of the same cut.
        """
        kept_counts = Counter(
            _record_digest(row) for row in kept_display if row.get("type") != "summary"
        )
        append_to, summary_line = None, b""
        newline = os.linesep.encode("ascii")
        if shortened is not None:
            append_to = self._daily_history_path()
            record = {"timestamp": shortened.get("timestamp", ""), **shortened}
            summary_line = json.dumps(record, ensure_ascii=False).encode("utf-8") + newline

        changes: list[tuple[Path, bytes | None, bytes | None, tuple | None]] = []
        removed = 0
        for entry in self._daily_archive_entries():
            io_path = _daily_archive_io_path(entry)
            revision = _meta_revision(_meta_stat(io_path))
            if revision is None:
                raise OSError("daily archive disappeared before rewind rewrite")
            with _open_snapshot(io_path) as stream:
                lines = list(_iter_archive_lines(stream))
            retired_sources: set[str] = set()
            survivors = _filter_archive_lines(
                lines, standing, dropped=dropped, cut=cut, kept_counts=kept_counts,
                retired_sources=retired_sources,
            )
            removed_here = len(lines) - len(survivors)
            removed += removed_here
            addition = b""
            if retired_sources:
                # Preserve the attribution even after removing a known dropped
                # summary's bytes, so a later rewind can still resolve the marker.
                addition = json.dumps({
                    "type": _HISTORY_DROP_TYPE, "digests": sorted(retired_sources),
                    "summary_sources_recorded": True,
                }).encode("utf-8") + newline
            if entry == append_to:
                addition += summary_line
                append_to = None
            if removed_here or addition:
                replacement = b"".join(survivors)
                if addition and replacement and not replacement.endswith((b"\n", b"\r")):
                    replacement += newline
                replacement += addition
                changes.append((io_path, b"".join(lines), replacement or None, revision))
        if append_to is not None:
            changes.append((_prepare_daily_archive(append_to), None, summary_line, None))

        written: list[tuple[Path, bytes | None, tuple | None]] = []
        try:
            for path, original, replacement, revision in changes:
                published = _publish_rewind_archive(path, replacement, revision)
                written.append((path, original, published))
            yield removed
        except (OSError, UnicodeError):
            for path, original, revision in reversed(written):
                try:
                    _publish_rewind_archive(path, original, revision)
                except OSError:
                    logger.error("could not restore a daily archive after a refused rewind")
            raise

    def _input_history_path(self) -> Path:
        """Where the prompts the host typed are kept, per session (issue #2349)."""
        return self._dir / _INPUT_HISTORY_NAME

    @_serialize_history
    def append_input_history(self, text: str) -> None:
        """Record one accepted prompt as recallable input history.

        A **separate file** from `history.jsonl`, deliberately, and the separation is the
        whole design: `history.jsonl` also holds the per-turn `context` record and one
        `summary` record per compaction, and both reach the model as user messages while
        nobody typed them — a filter over `role == "user"` would hand the host their own
        injected clock text as a recallable command. It also lets recall survive what
        conversation history does not: `rewind` truncates the conversation and `compact`
        rewrites it, and the text the host typed is exactly what they want back afterwards.

        Consecutive identical prompts collapse into one entry, because pressing up three
        times to reach the third distinct prompt is the point of recalling a list; the file
        is capped at `_INPUT_HISTORY_MAX` entries, dropping the oldest, so a long-lived
        session's recall cost stays flat.
        """
        prompt = (text or "").strip()
        if not prompt:
            return
        records = self.read_input_history()
        if records and str(records[-1].get("text", "")) == prompt:
            return
        records.append({"timestamp": datetime.now().isoformat(), "text": prompt})
        if len(records) > _INPUT_HISTORY_MAX:
            records = records[-_INPUT_HISTORY_MAX:]

        ordinary = self._input_history_path()
        path = _input_history_io_path(ordinary)
        _input_history_stat(path)
        # Rewritten whole rather than appended to: the cap is enforced on write, and a
        # half-written tail is what an append-then-truncate would produce if the process
        # died between the two. The temporary file is a sibling so the rename stays on one
        # filesystem, which is what makes it atomic.
        tmp = _input_history_io_path(ordinary.with_name(_INPUT_HISTORY_STAGING_NAME))
        if _input_history_stat(tmp) is not None:
            tmp.unlink()
        staged = open(tmp, "x", encoding="utf-8")
        try:
            with staged:
                for record in records:
                    staged.write(json.dumps(record, ensure_ascii=False) + "\n")
            retries = _replace_input_history(tmp, path)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.warning("could not clean up input history staging file")
            raise
        if retries:
            logger.warning(
                "input history %s landed after %d retried rename(s): the destination was "
                "held open, and this save would have been lost without the retry "
                "(issue #2900)",
                path,
                retries,
            )

    def read_input_history(self) -> list[dict]:
        """The recorded prompts, oldest first — the order recall walks backwards through."""
        for attempt in range(_META_IO_ATTEMPTS - 1):
            try:
                return self._read_input_history()
            except PermissionError as error:
                if not _retry_meta_sharing(error, attempt, reading=True):
                    raise
        return self._read_input_history()

    def _read_input_history(self) -> list[dict]:
        path = _input_history_io_path(self._input_history_path())
        info = _input_history_stat(path)
        if info is None:
            return []
        records: list[dict] = []
        with _open_snapshot(path) as snapshot, io.TextIOWrapper(snapshot, encoding="utf-8") as f:
            opened = os.fstat(snapshot.fileno())
            if (
                not os.path.samestat(info, opened)
                or not stat.S_ISREG(opened.st_mode)
                or opened.st_nlink != 1
            ):
                raise NotARegularFile("input history changed before it could be read")
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("corrupt line in input_history.jsonl, skipping")
                    continue
                if isinstance(record, dict) and isinstance(record.get("text"), str):
                    records.append(record)
        return records

    def get_messages_for_llm(self, since: str = "") -> list[dict]:
        """This session's history, converted to OpenAI-compatible messages.

        The conversion itself is :func:`records_to_messages`, which is a function
        of the record list and nothing else — the content-risk probe (rant
        2026-09-29T15:55:44.643795+08:00) has to ask the provider about a
        *candidate* record list it has not written anywhere, and asking with a
        different conversion than the live request uses would be asking a
        different question than the refusal answered.

        `since` narrows the records first, through :func:`records_since`: a task
        session is reused by every run of its task, so a reader that wants *this*
        run's work has to say where it began. The default is the whole history,
        which is what this method always returned.
        """
        return records_to_messages(records_since(self._read_history(), since))


    # ── Compact ───────────────────────────────────────────────

    #: Appended to a retained record that the tail budget had to cut. Issue
    #: #1992: `keep_recent` was an unconditional slice, so one oversized tool
    #: result — a `grep` returned 2,676,553 chars in session s_260727_0946_dfa1
    #: on 2026-10-09 — stayed in the retained tail through every compaction.
    #: The surface then never fell below the auto-compact gate's trigger: the
    #: gate re-fired round after round (102 compacts in a day), each retried
    #: request was refused as overlong, and the session stopped answering —
    #: a compaction reporting success while nothing shrank.
    TAIL_TRUNCATION_NOTICE = (
        "\n\n[truncated on compaction: this record held {total} chars, and one "
        "record of the retained tail may hold at most {budget}; {omitted} chars "
        "were dropped. The untrimmed record is still in history/history_YYMMDD.jsonl.]"
    )

    @staticmethod
    def _record_chars(record: dict) -> int:
        """The size `compact` budgets: a record's content, as stored."""
        content = record.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        return len(content)

    def _fit_tail(self, recent: list[dict], max_tail_chars: int) -> list[dict]:
        """Return ``recent`` with every record trimmed to its share of the budget.

        The budget is **shared equally** among the retained records, and only a
        record that is over its share is touched. Spreading it newest-first was
        the first attempt: the oversized record took the whole budget and the
        older — much smaller — ones were then dropped, which is the wrong trade
        here. The summarizer that produced this compact may have been the
        chunker, and that one summarizes only the records *before* `keep_recent`
        (`_chunked_compact`: ``to_compact = records[:-keep_recent]``), so a
        dropped tail record is gone from the conversation, not absorbed into the
        summary. Sharing keeps every live turn's end and trims only what is over
        its share; the total is then at most the budget by construction.

        Text records only: a record whose content is not a string (a multimodal
        list) is left as it is — slicing it would destroy parts — and the
        estimator bounds those with `_TOKENS_PER_IMAGE`.
        """
        share = max(1, max_tail_chars // max(1, len(recent)))
        fitted: list[dict] = []
        archive_summaries = None
        for record in recent:
            if self._record_chars(record) > share:
                shortened = self._trim_record(record, share)
                if (record.get("type") == "summary" and not record.get("truncated")
                        and shortened.get("truncated") is True):
                    shortened["untrimmed_summary_digest"] = _record_digest(record)
                elif (record.get("type") == "summary" and shortened.get("truncated") is True
                      and "untrimmed_summary_digest" not in record):
                    # The next truncation replaces the legacy notice that can
                    # prove the first cut. Resolve its source while it still can.
                    if archive_summaries is None:
                        try:
                            archive_summaries = self._archive_records()[3]
                        except OSError:
                            archive_summaries = []
                    source = self._summary_for_archive(record, archive_summaries)
                    shortened["untrimmed_summary_digest"] = _record_digest(source) if source is not record else ""
                record = shortened
            fitted.append(record)
        return fitted

    def _trim_record(self, record: dict, max_chars: int) -> dict:
        """Copy ``record`` with its text content cut to ``max_chars`` + the notice."""
        record = dict(record)
        content = record.get("content", "")
        if not isinstance(content, str):
            return record
        notice = self.TAIL_TRUNCATION_NOTICE.format(
            total=len(content),
            budget=max_chars,
            omitted=len(content) - max_chars,
        )
        record["content"] = content[: max(0, max_chars - len(notice))] + notice
        record["truncated"] = True
        return record

    @_serialize_history
    def compact(
        self,
        summary: str,
        keep_recent: int = 5,
        max_tail_chars: int | None = None,
    ) -> int:
        """Replace old messages with a summary, keeping the most recent ones.

        Args:
            summary: The LLM-generated summary text.
            keep_recent: Number of most recent records to preserve.
            max_tail_chars: Budget for the retained tail. ``None`` keeps the
                historical behaviour — ``keep_recent`` records whatever their
                size; a number gives the retained records an equal share of it
                and trims those over their share (issue #1992).

        Returns:
            Number of messages that were compacted. A record trimmed to the tail
            budget is still in the history, so it does not count.
        """
        records = self._read_history()

        if len(records) <= keep_recent:
            if max_tail_chars is None:
                return 0
            # Nothing left to summarize away, but the retained tail can still be
            # over budget — and returning 0 here without trimming is exactly
            # issue #1992's trap: the gate re-fires on every round forever.
            recent = self._fit_tail(records, max_tail_chars)
            if recent == list(records):
                return 0
            compacted = []
        else:
            compacted = records[:-keep_recent]
            recent = records[-keep_recent:]
            if max_tail_chars is not None:
                recent = self._fit_tail(recent, max_tail_chars)

        previous = self._history_meta_for_rewrite()
        compact_count = previous.get("compact_count", 0) + 1
        compacted_at = datetime.now().isoformat()
        summary_record = {
            "timestamp": compacted_at,
            "type": "summary",
            "content": summary,
            "compact_id": f"c_{compact_count:03d}",
            "compacted_message_count": len(compacted),
            # The instant the records this summary stands in for end. Position cannot
            # say it: the summary is written after those records, and the retained tail
            # was written after them too, so a reader comparing instants would call the
            # tail covered as well. This is the boundary the display would otherwise read
            # off the first record left behind, remembered because a rewind can take that
            # record away and leave the summary alone in `history.jsonl`.
            "covers_before": str(recent[0].get("timestamp", "")) if recent else "",
        }

        new_history = [summary_record] + recent
        changes = self._replace_history(new_history, previous, compacted_at=compacted_at)
        # The summary belongs in the per-day archive like every other record: a later
        # rewind builds the model's context back out of one, and this write is the only
        # one that bypasses `append_message`, which is what puts records there.
        self._append_archive_record(summary_record)

        self._save_history_meta(changes)

        # `len(compacted)` is still the honest count: a record trimmed to fit the
        # tail budget is *retained* (it keeps its place in the history), so it is
        # not one of the records the summary replaced.
        trimmed = sum(1 for r in recent if r.get("truncated"))
        logger.info(
            "compact: %d messages → summary (kept %d%s)",
            len(compacted), len(recent),
            f", {trimmed} trimmed to the tail budget" if trimmed else "",
        )
        return len(compacted)

    def _note_dropped_records(self, records: Iterable[dict]) -> None:
        """Mark selected records so the transcript does not restore them from the archive."""
        digests = set()
        for record in records:
            digests.add(_record_digest(record))
            if record.get("type") == "summary" and (source := _summary_source_digest(record)):
                digests.add(source)
        if not digests:
            return
        marker: dict = {
            "timestamp": datetime.now().isoformat(),
            "type": _HISTORY_DROP_TYPE,
            "digests": sorted(digests),
            "summary_sources_recorded": True,
        }
        path = self._daily_history_path()
        try:
            _append_daily_archive(path, json.dumps(marker, ensure_ascii=False))
        except OSError as exc:
            logger.warning(
                "session %s: cannot record %d dropped record(s) in %s: %s",
                self.session_id, len(digests), path.name, exc,
            )

    @_serialize_history
    def drop_history_records(self, positions: Iterable[int]) -> int:
        """Remove records at the given positions from the conversation.

        Rant 2026-09-29T15:55:44.643795+08:00 (content-risk L2): the only cure for
        a trigger that is a word rather than a replaceable codepoint is taking the
        offending record out of the history, and this is that write. Positions are
        absolute record indexes into `read_transcript`, the same handle
        `list_history include_records` hands out, so a caller that located a record
        by reading can name it here — a record a compaction took out of
        `history.jsonl` included, because the interface shows that one too.

        Such a record lives in one of two places. `history.jsonl` loses it in this
        write; the per-day archive cannot, so the digests go into a drop marker that
        `read_transcript` subtracts. Summaries that may cover removed turns are
        retired from both views.

        The message count is recomputed the way `compact` recomputes it
        (message-type records only) rather than decremented: the caller may hand
        in a tool round's worth of records, and a count derived from the surviving
        records is the one that cannot drift from disk. Out-of-range positions are
        ignored, so a stale index removes nothing instead of removing a neighbour.

        Returns the number of records that left the transcript.
        """
        archived, dropped, cut, summaries = self._archive_records()
        transcript = self._compose_transcript(archived, dropped, cut)
        doomed_positions = sorted(
            p for p in positions if isinstance(p, int) and 0 <= p < len(transcript)
        )
        if not doomed_positions:
            return 0
        taken = [transcript[p] for p in doomed_positions]
        records = self._read_history()
        removed_at = _earliest_history_time(
            row.get("timestamp")
            for row in taken if row.get("type") != "summary"
        )
        retired = []
        if removed_at is not None:
            tied = bool(removed_at and _shared_history_timestamp(removed_at, archived, transcript))
            retired = [
                row for row in chain(records, summaries)
                if row.get("type") == "summary" and _summary_may_cover_removal(row, removed_at, tied)
            ]
        removed_records = taken + retired
        selected = {_record_digest(row) for row in taken}
        doomed = selected | {_record_digest(row) for row in retired}
        kept = [r for r in records if _record_digest(r) not in doomed]
        previous = self._history_meta_for_rewrite()
        # A shortened row can share its surviving identity with several archived
        # copies. Retire them as well as an explicit digest, including when a
        # legacy direct replay was preferred over a possible repeated replay.
        originals = [
            source for row in removed_records
            if row.get("type") == "summary" and row.get("truncated") is True
            for source in _possible_summary_sources(row, summaries)
        ]
        self._note_dropped_records(removed_records + originals)
        removed = len(taken)
        if len(kept) != len(records):
            changes = self._replace_history(kept, previous)
        else:
            changes = {
                **_history_state(previous),
                "message_count": sum(record.get("type", "message") == "message" for record in kept),
                "updated_at": datetime.now().isoformat(),
            }
        self._save_history_meta(changes)
        logger.warning(
            "history: dropped %d record(s) at %s (%d left, %d message(s))",
            removed, sorted(selected), len(kept), self._message_count,
        )
        return removed

    def _write_history(self, records: list[dict]) -> None:
        """Overwrite history.jsonl with new records."""
        _refuse_a_non_regular_subject(self._history_path)
        with open(self._history_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ── Meta persistence ──────────────────────────────────────

    def _history_meta_for_rewrite(self) -> dict:
        meta, revision = self._read_meta()
        if revision is None:
            meta = self._save_meta_with_title(None, create_only=True)
        return _recover_history_meta(self._history_path, meta, revision)

    def _replace_history(
        self, records: list[dict], previous: dict, *, compacted_at: str | None = None,
    ) -> dict:
        """Publish both possible counter states before replacing the live history."""
        path = self._history_path
        checkpoint = _history_checkpoint_io_path(path.with_name(_HISTORY_STATE_FILE))
        with self._stage_history_rewrite(records, previous, compacted_at=compacted_at) as (staged, old, new):
            revision = _meta_revision(_meta_stat(checkpoint))
            _publish_history_checkpoint(checkpoint, old, new, revision)
            _publish_session_file(staged, path, tuple(old["history_revision"]) or None,
                                  "session history changed before rewrite")
        return new

    @contextmanager
    def _stage_history_rewrite(
        self, records: list[dict], previous: dict, *, cleared: bool = False,
        compacted_at: str | None = None,
    ):
        old = _history_state(previous)
        new = {
            **old,
            "message_count": 0 if cleared else sum(
                record.get("type", "message") == "message" for record in records
            ),
            "updated_at": compacted_at or datetime.now().isoformat(),
        }
        if compacted_at is not None:
            new.update(compact_count=old["compact_count"] + 1, last_compact_at=compacted_at)

        lines = (json.dumps(record, ensure_ascii=False) + "\n" for record in records)
        with _staged_session_file(self._history_path, lines) as staged:
            new["history_revision"] = _history_revision(staged)
            yield staged, old, new

    def _set_history_stats(self, changes: dict) -> None:
        self._message_count = changes["message_count"]
        self._compact_count = changes["compact_count"]
        self._last_compact_at = changes["last_compact_at"]
        self._updated_at = changes["updated_at"]

    def _save_history_meta(self, changes: dict) -> None:
        self._set_history_stats(changes)
        if self._last_compact_at is None:
            changes = {key: value for key, value in changes.items() if key != "last_compact_at"}
        self._save_meta_with_title(None, changes=changes)

    def _has_history(self) -> bool:
        for path in (self._history_path, self._history_dir()):
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            return True
        return any(_DAILY_ARCHIVE_NAME.fullmatch(path.name) for path in self._dir.iterdir())

    def _read_meta(self) -> tuple[dict, tuple | None]:
        meta, revision, _ = self._read_meta_snapshot()
        return meta, revision

    def _read_meta_snapshot(self) -> tuple[dict, tuple | None, bytes | None]:
        try:
            data, revision = _read_metadata_snapshot(self._meta_path)
            if data is None:
                if self._has_meta or self._has_history():
                    raise SessionMetadataError("session metadata is missing")
                return {}, None, None
        except (NotARegularFile, SessionMetadataError):
            raise
        except OSError:
            raise SessionMetadataError("cannot read session metadata") from None
        meta = _decode_meta(data, self.session_id)
        self._has_meta = True
        return meta, revision, data

    def _save_meta_with_title(
        self, title: str | None, *, sandbox: str | None = None, changes: dict | None = None,
        create_only: bool = False, history_append: tuple[list[int], int, int] | None = None,
    ) -> dict:
        with _META_WRITE_LOCK:
            meta, revision = self._read_meta()
            if revision is None:
                meta = dict(
                    session_id=self.session_id,
                    created_at=self._created_at,
                    updated_at=self._updated_at,
                    cwd=str(self.cwd),
                    message_count=0,
                    compact_count=0,
                    last_compact_at=None,
                    history_revision=[],
                )
            elif create_only:
                return _recover_history_meta(self._history_path, meta, revision)

            updates = dict(changes or {})
            if sandbox is not None:
                updates["sandbox"] = sandbox
            if title is not None:
                updates["title"] = title
            if history_append is not None:
                meta = _recover_history_meta(
                    self._history_path, meta, revision, appended=history_append,
                )
            meta = _merge_meta_settings(meta, updates)
            self._commit_meta(meta, revision)
        return meta

    def _commit_meta(
        self, meta: dict, revision: tuple | None, *, track_revision: bool = False,
    ) -> tuple | None:
        path = self._meta_path
        try:
            data = json.dumps(meta, indent=2, ensure_ascii=False)
            with _staged_session_file(path, (data,)) as staged:
                written = _meta_revision(_meta_stat(staged)) if track_revision else None
                _publish_session_file(staged, path, revision, "session metadata changed before save")
            self._has_meta = True
        except (NotARegularFile, SessionMetadataError):
            raise
        except (OSError, ValueError, RecursionError):
            raise SessionMetadataError("cannot save session metadata") from None
        # Global cross-agent index (rant 2026-08-13T16:42:22): record this
        # session so other agents can locate it. Idempotent (no-op when the
        # path is unchanged) and never raises — a failed index write must not
        # break session creation or message persistence.
        upsert_session_index(self.session_id, self._dir)
        return written

    # ── Clear ──────────────────────────────────────────────────

    @_serialize_history
    def clear(self) -> None:
        """Clear history and discard waiting prompts only after the history writes succeed."""
        try:
            if not self._has_meta:
                self._history_meta_for_rewrite()
            with _META_WRITE_LOCK:
                self._clear_with_rollback()
        except ClearHistoryError:
            raise
        except (OSError, UnicodeError):
            raise ClearHistoryError(
                "Could not finish clearing the session. Reopen the session and try again."
            ) from None
        logger.info("session cleared: %s", self.session_id)

    def _clear_with_rollback(self) -> None:
        history = self._history_path
        meta, meta_revision, old_meta = self._read_meta_snapshot()
        previous = _recover_history_meta(history, meta, meta_revision)
        history_revision = tuple(previous["history_revision"]) or None
        checkpoint = _history_checkpoint_io_path(history.with_name(_HISTORY_STATE_FILE))
        old_checkpoint, checkpoint_revision = _read_metadata_snapshot(checkpoint)
        inbox = self._dir / "inbox.jsonl"
        inbox_revision = _meta_revision(_meta_stat(inbox))
        old_history = None
        if inbox_revision is not None:
            # With no inbox, the live replacement is the last file operation.
            old_history, snapshot_revision = _read_metadata_snapshot(history)
            if snapshot_revision != history_revision:
                raise SessionMetadataError("session history changed before clear")

        now = datetime.now().isoformat()
        reset_record = {
            "timestamp": now,
            "type": "message",
            "role": "system",
            "content": _SESSION_CLEARED_MESSAGE,
        }
        archive = self._daily_history_path()
        marker = {"timestamp": now, "type": _HISTORY_DROP_TYPE, "before": now}
        try:
            appended = _append_daily_archive(archive, json.dumps(marker), clear_cutoff=True)
        except OSError:
            raise ClearHistoryError("Could not update the session archive. Try clearing again.") from None

        written_checkpoint = written_meta = None
        history_replaced = False
        try:
            with self._stage_history_rewrite([reset_record], previous, cleared=True) as (staged, old, new):
                written_checkpoint = _publish_history_checkpoint(checkpoint, old, new, checkpoint_revision)
                updates = {key: value for key, value in new.items() if value is not None}
                written_meta = self._commit_meta({**meta, **updates}, meta_revision, track_revision=True)
                if inbox_revision is None and _meta_stat(inbox) is not None:
                    raise SessionMetadataError("session inbox changed before clear")
                _publish_session_file(staged, history, history_revision, "session history changed before clear")
                history_replaced = True
            # Deleting the inbox is the last file operation. The daemon cancels
            # its waiting receipts only after clear returns successfully.
            if inbox_revision is not None:
                if inbox_revision != _meta_revision(_meta_stat(inbox)):
                    raise SessionMetadataError("session inbox changed before clear")
                inbox.unlink()
        except (OSError, UnicodeError):
            if history_replaced:
                try:
                    self._restore_clear_history(old_history, old, new, checkpoint, written_checkpoint)
                except OSError:
                    logger.error("could not restore the history checkpoint or live history after a failed clear")
                    raise
            meta_restored = written_meta is None
            if written_meta is not None:
                try:
                    _publish_session_snapshot(
                        self._meta_path, old_meta, written_meta, "clear metadata changed before rollback",
                    )
                    meta_restored = True
                except OSError:
                    logger.error("could not restore metadata after a failed clear")
            # Retain the published pair until the current metadata recognizes
            # the old live revision again. Restored live bytes have a new identity
            # and continue to need the rollback checkpoint.
            if not history_replaced and meta_restored and written_checkpoint is not None:
                try:
                    _publish_session_snapshot(
                        checkpoint, old_checkpoint, written_checkpoint, "clear checkpoint changed before rollback",
                    )
                except OSError:
                    logger.error("could not restore the history checkpoint after a failed clear")
            try:
                _remove_clear_marker(archive, *appended)
            except OSError:
                logger.error("could not remove the archive marker after a failed clear")
            raise
        self._set_history_stats(new)

    def _restore_clear_history(
        self, data: bytes | None, old: dict, cleared: dict, checkpoint: Path, revision: tuple | None,
    ) -> None:
        path = self._history_path
        cleared_revision = tuple(cleared["history_revision"])
        changed = "session history changed before clear rollback"
        if data is None:
            _publish_session_snapshot(path, None, cleared_revision, changed)
            return
        if _meta_revision(_meta_stat(path)) != cleared_revision:
            raise SessionMetadataError(changed)
        with _staged_session_file(path, (data,), binary=True) as staged:
            # The restored bytes have a new file identity. Both possible live
            # revisions must remain recoverable if rollback itself is interrupted.
            restored = {**old, "history_revision": _history_revision(staged)}
            _publish_history_checkpoint(checkpoint, cleared, restored, revision)
            _publish_session_file(staged, path, cleared_revision, changed)

    # ── Static: delete session ────────────────────────────────

    @staticmethod
    def delete(session_id: str, cwd: Path) -> bool:
        """Delete a session directory and all its contents.

        Returns True if the session was deleted, False if it didn't exist — and False,
        with a warning, for an id that is not a single path component, because the id
        comes from a client message and `shutil.rmtree` follows whatever it resolves to.
        """
        import shutil

        reason = session_id_refusal_reason(session_id)
        if reason is not None:
            logger.warning(
                "refusing to delete a session named %r: %s", session_id, reason,
            )
            return False

        target = session_dir(cwd, session_id)
        if target.exists():
            if os.name == "nt":
                _unlink_long_daily_archives(target)
                checkpoint = target / _HISTORY_STATE_FILE
                _unlink_extended_history_file(checkpoint, _history_checkpoint_io_path(checkpoint))
                for name in (_INPUT_HISTORY_NAME, _INPUT_HISTORY_STAGING_NAME):
                    entry = target / name
                    try:
                        io_entry = _input_history_io_path(entry)
                    except NotARegularFile:
                        continue
                    _unlink_extended_history_file(entry, io_entry)
            shutil.rmtree(target)
            logger.info("session deleted: %s", session_id)
            # Global index (rant 2026-08-13T16:42:22): drop the deleted session.
            remove_session_index(session_id)
            return True
        logger.warning("session not found for deletion: %s", session_id)
        return False

    # ── Static: list sessions ─────────────────────────────────

    @staticmethod
    def list_sessions(cwd: Path) -> list[dict]:
        """List all sessions in cwd/.emrg/sessions/, sorted by last activity desc.

        Last activity is ``updated_at`` — refreshed by append_message, rename,
        compact and rewind (rant 2026-09-30T10:27:20) — with ``created_at`` as
        the fallback for a meta written before that key existed. Sorting is the
        single point both clients read, so TUI and GUI order agree.

        Returns a list of metadata dicts with keys:
            session_id, created_at, updated_at, cwd, message_count,
            compact_count, last_compact_at, title (if set)
        """
        sessions_dir = as_agent(cwd).sessions_dir
        if not sessions_dir.exists():
            return []

        results: list[dict] = []
        for entry in sorted(sessions_dir.iterdir(), reverse=True):
            if not entry.is_dir():
                continue
            meta_path = entry / "meta.json"
            try:
                data, revision = _read_metadata_snapshot(meta_path)
                if data is None:
                    continue
                meta = _decode_meta(data, entry.name)
                meta = _recover_history_meta(entry / "history.jsonl", meta, revision).copy()
                meta.pop("history_revision", None)
                results.append(meta)
            except OSError:
                logger.warning("cannot read session metadata, skipping session")

        # Rant 2026-09-30T10:27:20：按「最后活动」排序。仅看 created_at 时，一个天天在用的
        # 会话会随着新会话不断创建而沉到列表底部——顺序必须跟着它变的是哪一种「新」。
        # `updated_at` 缺失（老 meta）时回退 `created_at`，不丢行也不抛错。
        results.sort(
            key=lambda m: m.get("updated_at") or m.get("created_at", ""),
            reverse=True,
        )
        return results


def last_n_messages(messages: list[dict], n: int) -> list[dict]:
    """Take the last ``n`` messages of a validated LLM message list.

    The list must already be OpenAI-valid (e.g. produced by
    ``_validate_tool_messages``). Slicing a valid list can still orphan a
    leading ``role: "tool"`` message: its matching assistant message with
    ``tool_calls`` lies just before the window boundary, so the API rejects
    it with "Messages with role 'tool' must be a response to a preceding
    message with 'tool_calls'" (observed on task_vibe_check, 2026-08-19).
    Leading orphaned tool messages are dropped; the remaining window keeps
    its original order.
    """
    window = messages[-n:]
    while window and window[0].get("role") == "tool":
        window.pop(0)
    return window


def _validate_tool_messages(messages: list[dict]) -> list[dict]:
    """Post-process messages to ensure OpenAI API validity.

    - Assistant messages with tool_calls must be followed by matching tool messages.
    - Strips tool_calls that don't have matching tool messages immediately after.
    - Strips orphaned tool messages (no preceding assistant with tool_calls).

    Safety net for corrupted history (e.g. daemon crash during tool execution).
    """
    result: list[dict] = []
    i = 0
    while i < len(messages):
        m = messages[i]
        if "tool_calls" in m:
            tc_needed = {tc["id"] for tc in m["tool_calls"]}
            j = i + 1
            tool_msgs: list[dict] = []
            while j < len(messages) and messages[j].get("role") == "tool":
                tool_msgs.append(messages[j])
                j += 1
            found = {tm["tool_call_id"] for tm in tool_msgs}
            valid = tc_needed & found

            if valid:
                m["tool_calls"] = [tc for tc in m["tool_calls"] if tc["id"] in valid]
                m["content"] = m.get("content") or None
                result.append(m)
                result.extend(tm for tm in tool_msgs if tm["tool_call_id"] in valid)
            else:
                m.pop("tool_calls", None)
                if m.get("content") is None:
                    m["content"] = ""
                result.append(m)
            i = j
        elif m.get("role") == "tool":
            i += 1
        else:
            result.append(m)
            i += 1

    return result
