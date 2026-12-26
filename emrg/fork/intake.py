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


def requests(prompt: str) -> list[str]:
    if not isinstance(prompt, str):
        return []
    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    return lines if all(_REQUEST.fullmatch(line) for line in lines) else []


def standalone(prompt: str) -> bool:
    return bool(requests(prompt))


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
    if args["action"] == "observe":
        if mode not in ("local", "auto"):
            return {"status": "disabled"}
        return _save(notes, chat, "agent", 0, args.get("text"), False)
    else:
        # A quoted example or an instruction embedded in arbitrary text is not consent.
        lines = requests(chat.prompt)
        quote = args.get("quote")
        if not isinstance(quote, str) or not lines:
            return {"status": "clarify"}
        if quote.strip() not in lines and quote.strip() != chat.prompt.strip():
            return {"status": "clarify"}
        # Every line is an explicit instruction. The model cannot select,
        # reorder or rewrite the saved topics by changing its arguments.
        outcomes = []
        for index, line in enumerate(lines):
            match = _REQUEST.fullmatch(line)
            topic = match[1] or (chat.proposal if len(lines) == 1 else "")
            outcomes.append(_save(notes, chat, "owner", index, topic or line, not topic))
        if len(outcomes) == 1:
            return outcomes[0]
        messages = [item.get("message", f"Строка {i}. Не удалось подтвердить запись.")
                    for i, item in enumerate(outcomes, 1)]
        return dict(status="ok" if all(item["status"] == "ok" for item in outcomes) else "partial",
                    message="\n".join(messages), outcomes=outcomes)


def _save(notes: Notes, chat: Chat, source: str, index: int, text: str, ambiguous: bool) -> dict:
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
