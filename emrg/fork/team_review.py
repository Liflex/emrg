"""The native two-reviewer turn and its text-only child transport."""

import asyncio
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256

from .owner_skills import team_brief_error, team_reviewers
from .routes import LocalClient


NO_HERDR = "AI TEAM встроена в EMRG. Подключение к внешнему Herdr отсутствует."
ROUTE_CHANGED = "маршрут, разрешение на делегирование или режим чата изменились."
FAILED = "провайдер или дочерний сеанс не вернул завершённый текстовый ответ."
MAX_ANSWER = 5000  # Below the native subagent result's truncation bound.
OUTCOMES = {
    "complete": "Разбор AI TEAM завершён. Отчёт сохранён в истории чата.",
    "interrupted": "Разбор AI TEAM прерван. Результат неполный. Для нового ревью отправьте новую команду.",
    "cancelled": "Запрос AI TEAM отменён владельцем.",
    "unknown": "Исход прежнего запроса AI TEAM не подтверждён. Проверьте историю чата.",
}
PENDING = "state IN ('running','ready','interrupt_pending','cancel_pending')"


def report_digest(content):
    return sha256(content.encode("utf-8")).hexdigest()


class ReviewJournal:
    """Local request receipts and short-lived checkpoints from ordinary chats."""

    def __init__(self, db):
        self.db = db
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS team_requests (
                    scope TEXT NOT NULL, request_id TEXT NOT NULL, state TEXT NOT NULL,
                    digest TEXT, sol TEXT, astra TEXT, PRIMARY KEY (scope, request_id)
                )
            """)

    def get(self, scope, request_id):
        return self.db.execute(
            "SELECT * FROM team_requests WHERE scope=? AND request_id=?", (scope, request_id)
        ).fetchone()

    def begin(self, scope, request_id):
        with self.db:
            return self.db.execute(
                "INSERT OR IGNORE INTO team_requests(scope,request_id,state) VALUES (?,?,'running')",
                (scope, request_id),
            ).rowcount == 1

    def checkpoint(self, scope, request_id, role, finding):
        column = {"SOL": "sol", "ASTRA": "astra"}[role]
        with self.db:
            self.db.execute(f"UPDATE team_requests SET {column}=? WHERE scope=? AND request_id=? AND state='running'",
                            (finding, scope, request_id))

    def ready(self, scope, request_id, report):
        with self.db:
            self.db.execute("UPDATE team_requests SET state='ready',digest=? "
                            "WHERE scope=? AND request_id=? AND state='running'",
                            (report_digest(report), scope, request_id))

    def settle(self, scope, request_id, state):
        with self.db:
            self.db.execute("UPDATE team_requests SET state=?,digest=NULL,sol=NULL,astra=NULL "
                            f"WHERE scope=? AND request_id=? AND {PENDING}",
                            (state, scope, request_id))

    def interrupt(self, scope, request_id):
        with self.db:
            self.db.execute("UPDATE team_requests SET state='interrupt_pending' "
                            "WHERE scope=? AND request_id=? AND state IN ('running','ready')",
                            (scope, request_id))

    def pending(self, scope):
        return self.db.execute(f"SELECT 1 FROM team_requests WHERE scope=? AND {PENDING} LIMIT 1",
                               (scope,)).fetchone() is not None

    def recover(self, scope, session, allow_partial):
        pending = self.db.execute(f"SELECT * FROM team_requests WHERE scope=? AND {PENDING} ORDER BY rowid",
                                  (scope,)).fetchall()
        if not pending:
            return {}
        records = session.read_transcript()
        recovered = {}
        for item in pending:
            rid = item["request_id"]
            state = "cancelled" if item["state"] == "cancel_pending" else "interrupted"
            user = next((i for i, row in enumerate(records)
                         if row.get("role") == "user" and row.get("request_id") == rid), None)
            if user is not None:
                reply = next((row for row in records[user + 1:] if row.get("role") in ("user", "assistant")), {})
                content = reply.get("content")
                if (item["digest"] and reply.get("role") == "assistant" and isinstance(content, str)
                        and report_digest(content) == item["digest"]):
                    state = "complete"
                elif not any(row.get("team_request_id") == rid for row in records):
                    content = OUTCOMES[state]
                    if state == "interrupted" and allow_partial:
                        parts = [item[role] for role in ("sol", "astra") if item[role]]
                        if parts:
                            content += "\n\nЗавершённые заключения:\n\n" + "\n\n".join(parts)
                    stamp = datetime.now().isoformat()
                    session.append_message(dict(type="message", role="assistant", content=content, timestamp=stamp,
                                                team_request_id=rid, team_outcome=state))
                    recovered[rid] = (content, stamp)
            self.settle(scope, rid, state)
        return recovered


class ReviewDenied(RuntimeError):
    """A fixed diagnostic safe for the owner transcript."""


@dataclass(frozen=True)
class ReviewRequest:
    brief: str
    revision: tuple
    tool_enabled: bool

    async def report(self, chat, req, dispatch, checkpoint):
        if chat.sandbox != "read-only":
            error = "Включите режим «Только чтение»."
        elif not self.tool_enabled:
            error = "Штатные подзадачи недоступны для этого запроса."
        elif req.images:
            error = "Отправьте синтетический текст без вложений."
        else:
            error = team_brief_error(self.brief)
        if error:
            return f"AI TEAM не запущена. {error}\n\n{NO_HERDR}"

        reviewers = team_reviewers(chat.pool)

        async def review(entry):
            role = entry["role"]
            if entry.get("status") == "ambiguous":
                return f"**{role}** — несколько подходящих маршрутов. Доступные варианты: " + ", ".join(entry["choices"])
            if "model" not in entry:
                return f"**{role}** — доступный маршрут не найден."
            label = f'**{role} · {entry["model"]}**'
            try:
                result = await dispatch(model=entry["model"], team_review=self, team_role=role)
                finding = f'{label}\n\n{result["answer"]}'
            except ReviewDenied as exc:
                return f"{label} — {exc}"
            except Exception:
                return f"{label} — {FAILED}"
            checkpoint(role, finding)
            return finding

        # Neither child receives the other's result. The ordinary parent turn
        # owns cancellation and the native subagent handler joins each child.
        findings = await asyncio.gather(*(review(entry) for entry in reviewers))
        return "## AI TEAM\n\n" + "\n\n".join([NO_HERDR, *findings])


class ReviewTurnClient:
    """Complete an owner turn locally through the normal stream and history."""

    def __init__(self, client, run, key):
        self.client, self.run, self.key = client, run, key
        self.config = replace(client.config, auto_compact_threshold=0.0)
        self.started = False

    async def chat_stream(self, *args, **kwargs):
        if self.started:
            answer = "Этот запрос AI TEAM уже обработан."
        else:
            self.started = True
            answer = await self.run()
        yield dict(content=answer, finish_reason="stop")

    async def chat(self, *args, **kwargs):
        raise ReviewDenied("Дополнительный вызов для AI TEAM недоступен.")

    async def close(self):
        await self.client.close()


class ReviewerClient:
    """Only these two messages may reach this model, and only once."""

    def __init__(self, client, brief, reviewer, require_current):
        self.client = client
        self.config = replace(client.config, auto_compact_threshold=0.0)
        self.require_current = require_current
        self.system = (
            "Ты независимый рецензент AI TEAM. " + reviewer["brief"]
            + " Используй только переданный синтетический текст. Укажи риск, способ проверки "
              "и пределы выводов. Не запрашивай инструменты и дополнительные материалы."
        )
        self.messages = [{"role": "system", "content": self.system}, {"role": "user", "content": brief}]
        self.read_only = False
        self.started = False
        self.answer = ""
        self.failure = FAILED

    async def chat_stream(self, *args, **kwargs):
        if self.started or not self.read_only:
            raise ReviewDenied(ROUTE_CHANGED)
        self.started = True

        async def before_http_send(_request):
            nonlocal sent
            self.require_current()
            if sent:
                raise ReviewDenied(FAILED)
            sent = True

        sent = False
        try:
            self.require_current()
            if isinstance(self.client, LocalClient):
                # This client is exclusive to the child. Stop existing transport
                # retries before a second HTTP request can send the brief.
                http = await self.client._get_client()
                http.event_hooks["request"].append(before_http_send)
            stream = self.client.chat_stream(self.messages, tools=[], send_guard=self.require_current)
            parts, finish, usage = [], None, None
            async with aclosing(stream):
                async for delta in stream:
                    if delta.get("tool_calls") or delta.get("finish_reason") == "tool_calls":
                        raise ReviewDenied("модель запросила недоступный инструмент.")
                    if part := delta.get("content"):
                        parts.append(part)
                    finish = delta.get("finish_reason") or finish
                    usage = delta.get("usage") or usage
            self.require_current()
            answer = "".join(parts).strip()
            if finish != "stop" or not answer:
                raise ReviewDenied(FAILED)
        except ReviewDenied as exc:
            self.failure = str(exc)
            raise
        except Exception:
            raise ReviewDenied(FAILED) from None
        self.answer = answer[:MAX_ANSWER] + ("\n\n[Ответ сокращён.]" if len(answer) > MAX_ANSWER else "")
        yield dict(content=self.answer, finish_reason="stop", usage=usage)

    async def chat(self, *args, **kwargs):
        raise ReviewDenied(FAILED)

    async def close(self):
        await self.client.close()
