"""The native two-reviewer turn and its text-only child transport."""

import asyncio
from contextlib import aclosing
from dataclasses import dataclass, replace

from .owner_skills import team_brief_error, team_reviewers
from .routes import LocalClient


NO_HERDR = "AI TEAM встроена в EMRG. Подключение к внешнему Herdr отсутствует."
ROUTE_CHANGED = "маршрут, разрешение на делегирование или режим чата изменились."
FAILED = "провайдер или дочерний сеанс не вернул завершённый текстовый ответ."
MAX_ANSWER = 5000  # Below the native subagent result's truncation bound.


class ReviewDenied(RuntimeError):
    """A fixed diagnostic safe for the owner transcript."""


@dataclass(frozen=True)
class ReviewRequest:
    brief: str
    revision: tuple
    tool_enabled: bool

    async def report(self, chat, req, dispatch):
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
                return f'{label}\n\n{result["answer"]}'
            except ReviewDenied as exc:
                return f"{label} — {exc}"
            except Exception:
                return f"{label} — {FAILED}"

        # Neither child receives the other's result. The ordinary parent turn
        # owns cancellation and the native subagent handler joins each child.
        findings = await asyncio.gather(*(review(entry) for entry in reviewers))
        return "## AI TEAM\n\n" + "\n\n".join([NO_HERDR, *findings])


class ReviewTurnClient:
    """Complete an owner turn locally through the normal stream and history."""

    def __init__(self, client, run):
        self.client, self.run = client, run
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
