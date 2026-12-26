"""Convert an explicit owner instruction into a local, project-scoped note."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .notes import Notes
    from .owner import Chat


def project_key(cwd: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.normcase(str(cwd.resolve())))).hexdigest()


_REQUEST = re.compile(
    r"(?:(?:да|пожалуйста|окей)[, ]+)?(?:разбери(?: это)? (?:потом|позже)|"
    r"запиши(?: это)? на разбор|отложи на разбор|save for review|look into this later)"
    r"(?:[.:, —-]+\s*([^\r\n]+?))?[.! ]*", re.I)
_PROPOSAL = re.compile(r"(?:Разобрать потом|Записать на разбор|Save for review):\s*([^?\n]+)\?", re.I)


def standalone(prompt: str) -> bool:
    return isinstance(prompt, str) and bool(_REQUEST.fullmatch(prompt.strip()))


def previous_proposal(session) -> str:
    """Only a single explicit offer from the immediately preceding assistant."""
    messages = session.get_messages_for_llm()
    if not messages or messages[-1].get("role") != "assistant":
        return ""
    content = messages[-1].get("content")
    if not isinstance(content, str):
        return ""
    match = _PROPOSAL.fullmatch(content.strip())
    return match[1].strip() if match else ""


def record_note(notes: Notes, chat: Chat, args: dict, mode: str) -> dict:
    if notes is None or not chat.request_id:
        return {"status": "unavailable"}
    ambiguous = False
    if args["action"] == "observe":
        if mode not in ("local", "auto"):
            return {"status": "disabled"}
        text, source, index = args.get("text"), "agent", 0
    else:
        # A quoted example or an instruction embedded in arbitrary text is not consent.
        lines = [line.strip() for line in chat.prompt.splitlines() if line.strip()]
        quote = args.get("quote")
        if not isinstance(quote, str) or not lines or not all(_REQUEST.fullmatch(s) for s in lines):
            return {"status": "clarify"}
        if lines.count(quote.strip()) != 1:
            return {"status": "clarify"}
        index = lines.index(quote.strip())
        match = _REQUEST.fullmatch(lines[index])
        text = match[1] or (chat.proposal if len(lines) == 1 else "")
        if not text:
            ambiguous = True
            text = lines[index]
        source = "owner"
    if not isinstance(text, str) or not text.strip():
        return {"status": "clarify"}
    rid = hashlib.sha256(f"{chat.sid}\0{chat.request_id}\0{source}\0{index}".encode()).hexdigest()
    try:
        number = notes.put(project_key(chat.cwd), rid, source, text.strip(),
                           sid=chat.sid, message=chat.request_id, clarify=ambiguous)
        current = notes.act(project_key(chat.cwd), {"action":"get", "id":number})
    except ValueError:
        return {"status": "conflict"}
    except (OSError, sqlite3.Error):
        return {"status": "failed"}
    if current["status"] != "ok" or current["note"]["state"] in {"cancelled", "forbidden"}:
        return {"status": "inactive", "id": number}
    if ambiguous:
        return dict(status="clarify", id=number,
                    message=f"Нужна тема для №{number}. Дополните запись в разделе «На разбор».")
    return dict(status="ok", id=number, message=f"Записал на разбор №{number}. Продолжаем")
