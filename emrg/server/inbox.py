"""The session inbox file: ``<session dir>/inbox.jsonl``.

One line is one letter not yet handled. The file is the only state of the queue: every
reader counts rows from it, every writer rewrites it whole through a temp file and
``os.replace``. All functions here are synchronous on purpose — a read-modify-write with
an await inside lets another coroutine overwrite a row appended meanwhile.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from emrg.server.atomic import atomic_write_bytes
from emrg.tools.base import non_regular_kind

logger = logging.getLogger(__name__)

#: The file's name inside a session directory, beside ``history.jsonl``.
INBOX_FILENAME = "inbox.jsonl"

#: Same permission as ``history.jsonl`` and ``meta.json``.
INBOX_MODE = 0o644

#: The fields a row carries, as documented in the design (§03).
ROW_FIELDS = (
    "request_id", "prompt", "images", "sandbox", "tools",
    "timestamp", "sender", "recipient", "input_history", "touched",
)


class InboxUnwritable(Exception):
    """The inbox could not be read for an update or the update could not be written."""


class InboxNotRegular(Exception):
    """There is something at the path that is not a regular file."""

    def __init__(self, path: Path, kind: str) -> None:
        self.path = path
        self.kind = kind
        super().__init__(
            f"{path} is {kind}, not a regular file — refusing to open it"
        )


def inbox_path(session_dir: Path) -> Path:
    """The inbox file of one session directory."""
    return Path(session_dir) / INBOX_FILENAME


def _read_raw(path: Path, *, for_update: bool = False) -> list[str]:
    """Return inbox lines, refusing updates if an existing inbox cannot be read."""
    try:
        try:
            opened_kind = non_regular_kind(path)
        except FileNotFoundError:
            return []
        if opened_kind is not None:
            raise InboxNotRegular(path, opened_kind)
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        if for_update:
            raise InboxUnwritable(f"{path}: could not read inbox") from None
        logger.warning("inbox: could not read %s", path)
        return []
    return [line for line in text.splitlines() if line.strip()]


def _parse_lines(lines: list[str]) -> list[tuple[Optional[dict], str]]:
    """Pair each line with its parsed record (``None`` when it does not parse).

    An unparseable line is kept verbatim by every rewrite: this file is the letter's
    receipt, and a reader must not delete a letter it could not read.
    """
    out: list[tuple[Optional[dict], str]] = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            logger.warning("inbox: unparseable line skipped")
            out.append((None, line))
            continue
        if not isinstance(record, dict) or not isinstance(record.get("request_id"), str):
            logger.warning("inbox: row without request_id skipped")
            out.append((None, line))
            continue
        out.append((record, line))
    return out


def _write(path: Path, pairs: list[tuple[Optional[dict], str]]) -> None:
    """Rewrite the whole file: parsed rows re-serialised, unparseable lines verbatim."""
    chunks: list[str] = []
    for record, raw in pairs:
        if record is None:
            chunks.append(raw.rstrip("\n") + "\n")
        else:
            chunks.append(json.dumps(record, ensure_ascii=False) + "\n")
    try:
        # Keep the scratch name shorter than inbox.jsonl near Windows path limits.
        atomic_write_bytes(
            "".join(chunks),
            path,
            mode=INBOX_MODE,
            prefix=".",
            suffix="",
            raise_on_error=True,
        )
    except OSError as exc:
        raise InboxUnwritable(f"{path}: {exc}") from exc


def read_rows(path: Path) -> list[dict]:
    """Every parsed row, in file order."""
    return [record for record, _ in _parse_lines(_read_raw(path)) if record is not None]


def append_row(path: Path, row: dict, *, wake: bool = False) -> bool:
    """Append once per request ID. When waking, mark the queue in the same write."""
    pairs = _parse_lines(_read_raw(path, for_update=True))
    rid = row.get("request_id")
    appended = all(record is None or record["request_id"] != rid for record, _ in pairs)
    if appended:
        pairs.append((dict(row), ""))
    marked = _mark_touched(pairs) if wake else 0
    if appended or marked:
        _write(path, pairs)
    return appended


def _mark_touched(pairs: list[tuple[Optional[dict], str]]) -> int:
    count = 0
    for record, _ in pairs:
        if record is not None:
            record["touched"] = True
            count += 1
    return count


def mark_all_touched(path: Path) -> int:
    """Set the ``touched`` flag on every row; answers how many rows were there."""
    pairs = _parse_lines(_read_raw(path, for_update=True))
    count = _mark_touched(pairs)
    if count:
        _write(path, pairs)
    return count


def remove_row(path: Path, request_id: str, *, sender: Optional[str] = None) -> bool:
    """Delete the row named by ``request_id`` (and, when named, written by ``sender``)."""
    pairs = _parse_lines(_read_raw(path, for_update=True))
    kept: list[tuple[Optional[dict], str]] = []
    removed = False
    for record, raw in pairs:
        if (
            record is not None
            and record.get("request_id") == request_id
            and (sender is None or record.get("sender") == sender)
        ):
            removed = True
            continue
        kept.append((record, raw))
    if removed:
        _write(path, kept)
    return removed


def drop_touched(path: Path, *, count_request_ids: set[str] | None = None) -> int:
    """Delete every touched row, optionally counting only the specified requests."""
    pairs = _parse_lines(_read_raw(path, for_update=True))
    kept, dropped = _partition_touched(pairs, count_request_ids)
    if len(kept) != len(pairs):
        _write(path, kept)
    return dropped


def _partition_touched(pairs, count_request_ids):
    kept = []
    dropped = 0
    for record, raw in pairs:
        if record is not None and record.get("touched"):
            if count_request_ids is None or record["request_id"] in count_request_ids:
                dropped += 1
        else:
            kept.append((record, raw))
    return kept, dropped


def clear_rows(path: Path) -> int:
    """Delete the whole file; answers how many rows it held."""
    try:
        pairs = _parse_lines(_read_raw(path, for_update=True))
    except InboxNotRegular:
        return 0
    try:
        path.unlink()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        raise InboxUnwritable(f"{path}: {exc}") from exc
    return sum(1 for record, _ in pairs if record is not None)


def queue_view(path: Path) -> list[dict[str, Any]]:
    """The queue as a client draws it: ``request_id``, ``position``, ``preview``.

    Positions are counted here, now — the row's place in the file is the only
    algorithm there is.
    """
    from emrg.server.daemon import _queue_preview  # one place cuts a preview

    out: list[dict[str, Any]] = []
    for index, row in enumerate(read_rows(path), start=1):
        out.append({
            "request_id": row.get("request_id", ""),
            "position": index,
            "preview": _queue_preview(row.get("prompt", "")),
        })
    return out


def earliest_touched(path: Path) -> Optional[dict]:
    """The oldest touched row, or ``None`` when none is marked."""
    for row in read_rows(path):
        if row.get("touched"):
            return row
    return None
