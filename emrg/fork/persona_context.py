"""Foreground persona authority and the ephemeral provider boundary."""
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from hashlib import sha256
import asyncio
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from typing import TYPE_CHECKING, Callable
from unicodedata import category
from uuid import uuid4

from .knowledge import KnowledgeProxy
from .persona import Persona
from .routes import Route, resolve
from .state import component

if TYPE_CHECKING:
    from .owner import Chat


private_turn = ContextVar("liflex_private_turn", default=None)
PRIVATE_REPLY = "[Личный ответ показан только в открытом чате.]"
PERSONA_EDIT_RECEIPT = "Личная запись сохранена. Новая редакция доступна в следующем сообщении."
EDIT_REPLY_LIMIT = 8192
DOCUMENTS = ("SOUL", "USER", "MEMORY", "TOOLS", "PROJECT")
MAP_PREFIX = "Local persona data:\n"
MAP_LIMIT = 8191
MAP_DOCUMENT_LIMITS = {"SOUL": 3072, "MEMORY": 1536, "USER": 1024, "TOOLS": 768, "PROJECT": 768}
READ_ACTIONS = {"status", "list", "get", "history", "search"}
MODEL_ACTIONS = ("persona_list", "persona_get", "persona_search", "persona_ability",
                 "persona_edit", "persona_revert", "persona_remember")
KNOWLEDGE_ACTIONS = {"persona_search", "persona_remember"}
MODEL_WRITES = {"persona_edit", "persona_revert", "persona_remember"}
_SNAPSHOT = re.compile(r"[a-f0-9]{64}")
RECENT_PAIR_LIMIT = 16
RECENT_PAIR_TTL = 300
RECENT_PROMPT_LIMIT = 32768
_OWNER_UPDATE = re.compile(
    r"^(?:пожалуйста,?\s+|please\s+)?"
    r"(?:запомни|запиши|исправь|поправь|измени|обнови|сохрани|перепиши|замени|"
    r"remember|record|correct|change|update|save|edit|rewrite|replace)\b",
    re.IGNORECASE,
)
_OWNER_REVERT = re.compile(
    r"^(?:пожалуйста,?\s+|please\s+)?(?:откати|восстанови|верни|revert|restore|roll back)\b",
    re.IGNORECASE,
)
_OWNER_DOCUMENT = re.compile(r"\b(?:" + "|".join(DOCUMENTS) + r")\b", re.IGNORECASE)
_OWNER_DOCUMENT_TARGET = re.compile(
    r"[ \t]+(?:(?:документ|(?:the[ \t]+)?document)[ \t]+)?"
    r"(?P<name>" + "|".join(DOCUMENTS) + r")(?=$|[\s.,:;!(—–/])",
    re.IGNORECASE,
)
_ALTERNATIVE_TARGET = re.compile(r"[^\w/]*(?:(?:or|или|либо)\b|/)", re.IGNORECASE)
_LEAVE_UNCHANGED = (
    r"(?:оставь\s+(?:(?:вс[её]|это|его)\s+)?как\s+есть|"
    r"(?:leave|keep)\s+(?:it\s+)?(?:as\s+is|unchanged))(?=\s*(?:$|[.,;:!?)]))"
)
_ALTERNATIVE_OUTCOME = re.compile(
    rf"[^\w]*\w.*?\b(?:or|или|либо)\s+(?:{_LEAVE_UNCHANGED}|"
    r"не\s+(?:надо|нужно|переписывай|откатывай)|"
    r"(?:do\s+not|don['’]t)(?=\s*(?:$|[.!?;)])))\b",
    re.IGNORECASE | re.DOTALL,
)
_OWNER_WITHDRAWAL = re.compile(
    r"(?:^|[\r\n.,;:!?—–(])[^\S\r\n]*(?:(?:но|только|but|however)\s+)?"
    r"(?:не\s+(?:сейчас|надо|нужно|делай|трогай)|пока\s+не|отмена|отмени|"
    rf"отбой|(?:я\s+)?передумала?|i\s+changed\s+my\s+mind|{_LEAVE_UNCHANGED}|"
    r"(?:стоп|stop)(?=\s*(?:$|[.,;:!?)]))|"
    r"не\s+(?:меняй|изменяй|правь|переписывай|обновляй|заменяй|откатывай|восстанавливай)"
    r"(?:\s+(?:его|это|документ|ничего)|(?=\s*(?:$|[.!?;])))|"
    r"not\s+(?:now|yet)|never\s+mind|cancel|"
    r"(?:do\s+not|don['’]t)\s+(?:proceed|(?:edit|change|rewrite|update|replace|touch|restore|revert)"
    r"(?:\s+(?:it|this|anything)|(?=\s*(?:$|[.!?;])))))\b",
    re.IGNORECASE,
)


def _owner_instruction(prompt, quote, instruction, document=None):
    command = prompt.lstrip()
    verb = instruction.match(command)
    if quote != prompt or verb is None:
        return False
    if document is None:
        return True
    target = _OWNER_DOCUMENT_TARGET.match(command, verb.end())
    if target is None or target["name"].upper() != document:
        return False
    tail = command[target.end():]
    return (_OWNER_DOCUMENT.search(tail) is None
            and _ALTERNATIVE_TARGET.match(tail) is None
            and _OWNER_WITHDRAWAL.search(tail) is None
            and _ALTERNATIVE_OUTCOME.match(tail) is None)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _digest(*value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _fingerprint(route, project):
    return _digest(route.kind, route.provider, route.model, route.url, route.account, route.key_ref, project)


def _status(status):
    return {"status": status}


def _short(text, size=8192):
    return text[:size].encode("utf-8")[:size].decode("utf-8", errors="ignore")


def _excerpt(text, limit, marker):
    short = _short(text, limit)
    return short if short == text else _short(short, limit - len(marker.encode("utf-8"))) + marker


def _wire_size(value):
    return len(_json(value).encode("utf-8"))


def _wire_excerpt(text, limit):
    if _wire_size(text) <= limit:
        return text
    # JSON escaping and UTF-8 both contribute to the provider's byte budget.
    low, high = 0, min(len(text), limit)
    while low < high:
        middle = (low + high + 1) // 2
        if _wire_size(text[:middle]) <= limit:
            low = middle
        else:
            high = middle - 1
    return text[:low]


def _approval_text(text):
    if text is None:
        return "[Запись отсутствует.]"
    if not text:
        return "[Пустой текст.]"
    # Keep direction controls and ambiguous escapes visible in the exact preview.
    return "".join("\\\\" if char == "\\" else
                   ascii(char)[1:-1] if char != "\n" and category(char) in {"Cc", "Cf", "Zl", "Zp"}
                   else char for char in text)


def _knowledge_preview(record):
    if record is None:
        return None
    lines = [f"Тема — {record['subject']}", "Значение — " + _json(record["value"])]
    for key, label in (("effective_at", "Начало действия"), ("expires_at", "Окончание действия")):
        if record.get(key) is not None:
            lines.append(f"{label} — {_json(record[key])} UTC")
    return "\n".join(lines)


def _fields(result, *names):
    return {name: result[name] for name in names if name in result}


def _public(result):
    settings = result.get("settings")
    if settings:
        return {**result, "settings": _fields(settings, "enabled", "self_edit", "generation")}
    return result


class PersonaCenter:
    def __init__(self, runtime):
        self.runtime = runtime
        self.persona = Persona(runtime.root, "local")
        self.knowledge = KnowledgeProxy(runtime.root, "local")
        self._window_nonce = os.urandom(32)
        self._pairs = {}

    def _drop_pair(self, sid):
        entry = self._pairs.pop(sid, None)
        if entry:
            entry[2].cancel()
        return entry

    def forget_connection(self, origin):
        for sid, (socket, _, _) in tuple(self._pairs.items()):
            if socket is origin:
                self._drop_pair(sid)

    def take_pair(self, sid, origin):
        entry = self._drop_pair(sid)
        return entry[1] if entry and entry[0] is origin else None

    def remember_pair(self, sid, origin, pair):
        self._drop_pair(sid)
        if len(self._pairs) == RECENT_PAIR_LIMIT:
            self._drop_pair(next(iter(self._pairs)))
        timer = asyncio.get_running_loop().call_later(RECENT_PAIR_TTL, self._drop_pair, sid)
        self._pairs[sid] = (origin, pair, timer)

    def _exists(self):
        return (self.runtime.root / "local" / "persona" / "journal.json").is_file()

    def is_enabled(self):
        if not self._exists():
            return False
        view = self.persona.view()
        return view["status"] != "ok" or view["settings"]["enabled"]

    def project(self, sid):
        if not sid:
            return None
        component(sid)
        if sid.startswith("sub-"):
            raise ValueError("Child session")
        registered = self.runtime.session_cwd(sid)
        if not registered:
            raise ValueError("Unregistered session")
        cwd = Path(registered).resolve(strict=True)
        info = cwd.stat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Unavailable project")
        key = os.path.normcase(str(cwd))
        binding = self.runtime.db.execute("SELECT project FROM bindings WHERE tree=?", (key,)).fetchone()
        return "project-" + _digest(key, binding[0] if binding else None, info.st_dev, info.st_ino,
                                    getattr(info, "st_birthtime_ns", 0))

    def route(self, sid):
        return resolve(self.runtime.profiles, "chat/" + sid if sid else "default")

    def route_revision(self, sid):
        return self.runtime.profiles.route_revision("chat/" + sid if sid else "default")

    def recipient(self, route, project, sid):
        if route is None:
            return None
        return dict(provider=route.provider, model=route.model, kind=route.kind,
                    binding=self._seal("recipient", _fingerprint(route, project),
                                       (self.runtime.generation, self.route_revision(sid))))

    def _knowledge_grant(self, fingerprint, persona_generation, route_revision):
        # Profile revision numbers can repeat after the controller restarts.
        return self._seal("knowledge-grant", (fingerprint, persona_generation),
                          (self.runtime.generation, route_revision))

    def _seal(self, kind, value, project):
        return hmac.digest(self._window_nonce, _json([kind, value, project]).encode("utf-8"), "sha256").hex()

    def _scoped_knowledge(self, result, project):
        if result["status"] != "ok":
            return result
        snapshot = result["snapshot"]
        return dict(result, snapshot=snapshot + "." + self._seal("knowledge", snapshot, project))

    def _knowledge_snapshot(self, token, project):
        if not isinstance(token, str) or len(token) != 129:
            return None
        snapshot, _, binding = token.partition(".")
        if (_SNAPSHOT.fullmatch(snapshot) and _SNAPSHOT.fullmatch(binding)
                and hmac.compare_digest(binding, self._seal("knowledge", snapshot, project))):
            return snapshot
        return None

    def _private_view(self, session, route):
        # A first task creates its registered session before attaching the owner turn.
        if not self._exists():
            return None
        sid = session.session_id
        registered = self.runtime.session_cwd(sid)
        if not registered or Path(registered).resolve(strict=True) != Path(session.cwd).resolve(strict=True):
            return None
        project = self.project(sid)
        for scope in (project, None):
            fingerprint = _fingerprint(route, scope)
            view = self.persona.view(scope, route_fingerprint=fingerprint)
            if view["status"] != "denied":
                return project, scope, fingerprint, view
        return None

    def queues_private(self, session):
        # Only the queue disposition is saved. The live turn takes a fresh view.
        if not self._exists():
            return False
        try:
            return self._private_view(session, self.route(session.session_id)) is not None
        except (OSError, ValueError, sqlite3.Error):
            return False

    def begin(self, chat, session, route, alive):
        try:
            selection = self._private_view(session, route)
            if selection is None:
                return None
            project, scope, fingerprint, view = selection
            grant = None
            knowledge = {}
            route_revision = self.route_revision(chat.sid)
            if view["status"] == "ok":
                grant = self._knowledge_grant(fingerprint, view["settings"]["generation"], route_revision)
                knowledge = self.knowledge.settings(project=scope, grant=grant)
        except (OSError, ValueError, sqlite3.Error):
            return None
        return PersonaTurn(self, chat, route, fingerprint, project, scope, view, alive,
                           self.runtime.generation, route_revision,
                           knowledge.get("generation"), grant if knowledge.get("enabled") is True else None)

    def handle(self, request):
        """Only the authenticated native-window entry point supplies this request."""
        try:
            result = self._handle(request)
            if request["action"] not in READ_ACTIONS and result["status"] == "ok":
                for sid in tuple(self._pairs):
                    self._drop_pair(sid)
            return result
        except (KeyError, TypeError, ValueError, RecursionError):
            return _status("invalid")
        except (OSError, sqlite3.Error):
            return _status("blocked")

    def _handle(self, r):
        action, topic = r["action"], r.get("topic", "knowledge" if r["action"] == "search" else "persona")
        sid = r.get("sid") or ""
        if topic not in ("persona", "knowledge") or r.get("sid") is not None and not isinstance(r["sid"], str):
            return _status("invalid")
        revoking = action == "configure" and r.get("enabled") is False
        project = None if revoking and "self_edit_only" not in r else self.project(sid)
        if action not in READ_ACTIONS:
            rid = component(r["rid"])
        if "self_edit_only" in r:
            if not (topic == "persona" and revoking and project is not None
                    and r["self_edit_only"] is True and isinstance(r.get("expected_generation"), str)):
                return _status("invalid")
            route = self.route(sid)
            if r.get("recipient") != self.recipient(route, project, sid):
                return _status("stale")
            return _public(self.persona.revoke_self_edit(
                route_fingerprint=_fingerprint(route, None), expected_generation=r["expected_generation"],
            ))
        if topic == "knowledge":
            return self._knowledge(r, action, project)
        if action == "get" and r.get("preview") == "erase":
            return self.persona.erase_preview(project, r["document"], expected_revision=r["expected_revision"],
                                              expected_snapshot=r["expected_snapshot"],
                                              expected_external=r.get("expected_external"))
        if action in ("list", "status", "get"):
            raw_view = self.persona.view(None if action == "status" else project)
            view = _public(raw_view)
            if action == "list" or view["status"] != "ok":
                return view
            if action == "get":
                row = view["documents"].get(r["document"])
                return (dict(status="ok", document=row, snapshot=view["snapshot"]) if row else _status("missing"))
            try:
                route = self.route(sid)
            except ValueError:
                route = None
            scopes = ((_fingerprint(route, None), "installation"),) if route else ()
            if route and project is not None:
                scopes += ((_fingerprint(route, project), "project"),)
            stored = raw_view["settings"]["route_fingerprint"]
            authorized_scope = next((name for fingerprint, name in scopes if fingerprint == stored), None)
            scope = project if authorized_scope == "project" else None
            grant = (self._knowledge_grant(stored, view["settings"]["generation"], self.route_revision(sid))
                     if authorized_scope else None)
            knowledge = self.knowledge.settings(project=scope, grant=grant)
            if grant is None and knowledge["status"] == "ok":
                knowledge["enabled"] = False
            return dict(status="ok", recipient=self.recipient(route, project, sid), settings=view["settings"],
                        authorized=authorized_scope is not None, authorization_scope=authorized_scope,
                        project=project is not None, knowledge=knowledge)
        if action == "history":
            expected = r.get("expected_snapshot")
            if "expected_snapshot" in r and not isinstance(expected, str):
                return _status("invalid")
            view = self.persona.view(project, expected_snapshot=expected)
            if view["status"] != "ok":
                return _status(view["status"])
            history = self.persona.history(project, r["document"], r.get("revision"))
            return dict(history, snapshot=view["snapshot"]) if history["status"] == "ok" else history
        if action == "configure":
            route = None if revoking else self.route(sid)
            if route and r.get("recipient") != self.recipient(route, project, sid):
                return _status("stale")
            generation = r.get("expected_generation")
            if not revoking and not isinstance(generation, str):
                return _status("invalid")
            return _public(self.persona.configure(
                enabled=r["enabled"], self_edit=r.get("self_edit", False),
                route_fingerprint=_fingerprint(route, project) if route else None,
                expected_generation=generation, renew=True,
            ))
        if action not in ("edit", "erase", "revert"):
            return _status("invalid")
        document = r["document"]
        expected = r["expected_snapshot"]
        if not isinstance(expected, str):
            return _status("invalid")
        view = self.persona.view(project, expected_snapshot=expected)
        if view["status"] != "ok":
            return _status(view["status"])
        options = dict(expected_revision=r["expected_revision"], reason=r["reason"], request_id=rid)
        if action == "erase":
            erasure = r.get("expected_erasure")
            if not isinstance(erasure, str):
                return _status("confirmation_required")
            return self.persona.erase(project, document, expected_external=r.get("expected_external"),
                                      expected_snapshot=expected, expected_erasure=erasure, **options)
        if action == "revert":
            return self.persona.revert(project, document, target_revision=r["target_revision"], **options)
        if "expected_external" in r:
            return self.persona.reconcile(project, document, expected_external=r["expected_external"],
                                          accept=r["accept"], **options)
        return self.persona.edit(project, document, text=r["text"], **options)

    def _knowledge(self, r, action, project):
        if action == "list":
            return self._scoped_knowledge(self.knowledge.view(project), project)
        if action == "get":
            view = self._scoped_knowledge(self.knowledge.view(project), project)
            if view["status"] != "ok":
                return view
            row = next((record for record in view["records"] if record["id"] == r["id"]), None)
            return (dict(status="ok", record=row, snapshot=view["snapshot"]) if row else _status("missing"))
        if action == "configure":
            options = dict(expected_generation=r["expected_generation"], request_id=r["rid"])
            if "store" in r:
                if "retriever" in r or "enabled" in r:
                    return _status("invalid")
                return self.knowledge.transfer(r["store"], **options)
            grant = None
            if r.get("enabled") is True:
                sid = r.get("sid") or ""
                route = self.route(sid)
                generation = r.get("expected_persona_generation")
                fingerprint = _fingerprint(route, project) if route else None
                if (not route or not isinstance(generation, str) or r.get("recipient") != self.recipient(route, project, sid)
                        or not self.persona.authorize(fingerprint, generation=generation)):
                    return _status("stale")
                grant = self._knowledge_grant(fingerprint, generation, self.route_revision(sid))
            return self.knowledge.configure(enabled=r.get("enabled"), retriever=r.get("retriever"),
                                            project=project, grant=grant, **options)
        if action not in ("edit", "erase"):
            return _status("invalid")
        snapshot = self._knowledge_snapshot(r["expected_snapshot"], project)
        if snapshot is None:
            return _status("stale")
        if action == "edit":
            return self.knowledge.put(
                project, subject=r["subject"], value=r["value"], reason=r["reason"], source="owner",
                request_id=r["rid"], expected_snapshot=snapshot, record_id=r.get("id"),
                **_fields(r, "expected_revision", "effective_at", "expires_at", "supersedes", "supersedes_revision"),
            )
        return self.knowledge.delete(project, r["id"], request_id=r["rid"],
                                     expected_revision=r["expected_revision"], expected_snapshot=snapshot)

    async def search(self, r, current):
        try:
            if r.get("topic", "knowledge") != "knowledge":
                return _status("invalid")
            sid = r.get("sid") or ""
            project = self.project(sid)
            result = await self.knowledge.search(project, r["query"],
                                                 allowed=lambda: current() and self.project(sid) == project)
            return self._scoped_knowledge(result, project)
        except (KeyError, TypeError, ValueError):
            return _status("invalid")
        except (OSError, sqlite3.Error):
            return _status("blocked")


class PersonaUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class PrivatePair:
    binding: tuple = field(repr=False)
    request_id: str
    assistant_stamp: str
    prompt_digest: str = field(repr=False)
    answer: str = field(repr=False)
    knowledge_snapshot: str | None = field(repr=False)
    project_read: bool


@dataclass
class PersonaTurn:
    center: PersonaCenter
    chat: "Chat" = field(repr=False)
    route: Route = field(repr=False)
    fingerprint: str = field(repr=False)
    project: str
    scope: str | None
    view: dict = field(repr=False)
    alive: Callable[[], bool] = field(repr=False)
    generation: int
    route_revision: tuple[int, int, int | None]
    knowledge_generation: str | None
    knowledge_grant: str | None = field(repr=False)
    calls: dict = field(default_factory=dict, repr=False)
    receipts: dict = field(default_factory=dict, repr=False)
    results: dict = field(default_factory=dict, repr=False)
    abilities: dict = field(default_factory=dict, repr=False)
    complete_documents: set[str] = field(default_factory=set, repr=False)
    knowledge_snapshot: str | None = None
    project_read: bool = False
    history_read: bool = False
    answer: str = field(default="", repr=False)
    edit_reply: tuple[str, str] | None = field(default=None, repr=False)
    delivery_attempted: bool = False
    delivered_at: str | None = None
    previous: PrivatePair | None = field(default=None, repr=False)
    replay_at: int | None = None
    cancel: asyncio.Event | None = field(default=None, repr=False)

    def _binding_current(self):
        runtime = self.center.runtime
        try:
            return (self.view["status"] == "ok" and self.alive() and not getattr(runtime, "quit", False)
                    and runtime.generation == self.generation
                    and self.center.route_revision(self.chat.sid) == self.route_revision
                    and self.center.route(self.chat.sid) == self.route
                    and self.center.project(self.chat.sid) == self.project)
        except (ValueError, OSError, sqlite3.Error):
            return False

    def allowed(self):
        return self._binding_current() and self.center.persona.authorize(
            self.fingerprint, generation=self.view["settings"]["generation"],
        )

    @property
    def knowledge_enabled(self):
        return self.knowledge_grant is not None

    @property
    def knowledge_access(self):
        return (self.knowledge_generation, self.knowledge_grant) if self.knowledge_enabled else None

    def _knowledge_current(self, snapshot):
        return self.knowledge_enabled and self.center.knowledge.valid(
            snapshot, allowed=self._binding_current, project=self.scope, access=self.knowledge_access,
        )

    def current(self, *, post_edit_snapshot=None):
        if not self._binding_current():
            return False
        current = self.center.persona.view(
            self.scope, route_fingerprint=self.fingerprint,
            expected_snapshot=post_edit_snapshot or self.view["snapshot"],
            expected_generation=self.view["settings"]["generation"],
        )
        if current["status"] != "ok":
            return False
        if self.knowledge_snapshot is not None:
            return self._knowledge_current(self.knowledge_snapshot)
        if self.knowledge_enabled or post_edit_snapshot is not None or self.replay_at is not None:
            knowledge = self.center.knowledge.settings(project=self.scope, grant=self.knowledge_grant)
            return (knowledge.get("generation") == self.knowledge_generation
                    and (not self.knowledge_enabled or knowledge.get("enabled") is True))
        return True

    def claim_delivery(self, receipt):
        if self.delivery_attempted:
            return None
        if receipt == PRIVATE_REPLY:
            self.delivery_attempted = True
            return self.answer if self.answer and self.current() else None
        if receipt == PERSONA_EDIT_RECEIPT and self.edit_reply is not None:
            self.delivery_attempted = True
            snapshot, reply = self.edit_reply
            if self.current(post_edit_snapshot=snapshot):
                return receipt + "\n\n" + reply
        return None

    def require_current(self):
        if self.view["status"] != "ok":
            raise PersonaUnavailable("Личный контекст недоступен. Проверьте раздел «Личность».")
        if not self.current():
            raise asyncio.CancelledError

    def visible_view(self):
        return dict(snapshot=self.view["snapshot"], documents={
            name: _fields(row, "revision", "source", "status") for name, row in self.view["documents"].items()
        })

    def model_actions(self):
        return [action for action in MODEL_ACTIONS if self.knowledge_enabled or action not in KNOWLEDGE_ACTIONS]

    def _map(self):
        index = dict(self.visible_view(), self_edit=self.view["settings"]["self_edit"],
                     knowledge_enabled=self.knowledge_enabled, abilities=list(self.abilities))
        rows = index["documents"]
        for row in rows.values():
            row.update(text=None, truncated=False)
        remaining = MAP_LIMIT - len(MAP_PREFIX.encode("utf-8")) - _wire_size(index)
        for name, limit in MAP_DOCUMENT_LIMITS.items():
            document = self.view["documents"].get(name)
            if document is None:
                continue
            if document["text"] is None:
                self.complete_documents.add(name)
                continue
            excerpt = _wire_excerpt(document["text"], min(limit, remaining + 4))
            rows[name].update(text=excerpt, truncated=excerpt != document["text"])
            if not rows[name]["truncated"]:
                self.complete_documents.add(name)
            remaining -= _wire_size(excerpt) - 4  # Replace the JSON null already budgeted.
            if name == "PROJECT" and excerpt and document["source"] != "initial":
                self.project_read = True
        return MAP_PREFIX + _json(index)

    def _pair_binding(self):
        return (self.chat.sid, self.project, self.fingerprint, self.view["snapshot"],
                self.view["settings"]["generation"], self.route_revision, self.generation,
                self.knowledge_generation)

    def completed_pair(self):
        if (self.delivered_at is None or not self.answer or not self.chat.request_id
                or self.knowledge_generation is None or len(self.chat.prompt) > RECENT_PROMPT_LIMIT):
            return None
        excerpt = _excerpt(self.answer, 4096, "\n[Предыдущий ответ сокращён.]")
        return PrivatePair(self._pair_binding(), self.chat.request_id, self.delivered_at,
                           _digest(self.chat.prompt), excerpt, self.knowledge_snapshot, self.project_read)

    def attach_previous(self, previous, user, reply, index):
        if (previous is None or self.view["status"] != "ok" or self._pair_binding() != previous.binding
                or user.get("role") != "user" or user.get("request_id") != previous.request_id
                or user.get("images") or not isinstance(user.get("content"), str) or user["content"] == PRIVATE_REPLY
                or len(user["content"]) > RECENT_PROMPT_LIMIT or _digest(user["content"]) != previous.prompt_digest
                or reply.get("role") != "assistant" or reply.get("timestamp") != previous.assistant_stamp
                or reply.get("content") != PRIVATE_REPLY):
            return False
        if previous.knowledge_snapshot is not None and not self._knowledge_current(previous.knowledge_snapshot):
            return False
        self.previous = previous
        self.replay_at = index
        self.knowledge_snapshot = previous.knowledge_snapshot
        self.project_read |= previous.project_read
        return True

    def request_messages(self, messages):
        self.require_current()
        # The base system policy explains provenance. The context itself is data.
        projected = [messages[0], {"role": "user", "content": self._map()}]
        # Spend the recall budget from the most recent request back without moving
        # any messages or breaking tool-call/result pairs.
        attachments = {}
        remaining = 16 * 1024
        for item in reversed(messages):
            ref = item.get("tool_call_id")
            if ref not in self.results:
                continue
            kind, value = self.results[ref]
            result = self._recall(self.results[ref])
            content = _json(result)
            size = len(content.encode("utf-8"))
            if size > remaining:
                content = '{"status":"budget_exceeded"}'
            else:
                remaining -= size
                if kind == "document" and not result["truncated"]:
                    self.complete_documents.add(value)
            attachments[ref] = content
        replay = (self.replay_at is not None and 1 < self.replay_at < len(messages)
                  and messages[self.replay_at] == {"role": "assistant", "content": PRIVATE_REPLY}
                  and messages[self.replay_at - 1].get("role") == "user"
                  and isinstance(messages[self.replay_at - 1].get("content"), str))
        for index, item in enumerate(messages[1:], 1):
            if replay and index == self.replay_at:
                item = dict(item, content=self.previous.answer)
            elif replay and index == self.replay_at - 1:
                item = dict(item, content=_excerpt(item["content"], 2048, "\n[Предыдущий запрос сокращён.]"))
            elif item.get("tool_call_id") in attachments:
                item = dict(item, content=attachments[item["tool_call_id"]])
            elif "tool_calls" in item:
                item = {**item, "tool_calls": [
                    {**tc, "function": {**tc["function"], "arguments": _json(self.receipts[tc["id"]])}}
                    if tc["id"] in self.receipts else tc for tc in item["tool_calls"]
                ]}
            projected.append(item)
        return projected

    def _recall(self, reference):
        kind, payload = reference
        if kind == "document":
            row = self.view["documents"][payload]
            document = _fields(row, "revision", "source", "status")
            document["text"] = None
            result = dict(status="ok", snapshot=self.view["snapshot"], document=document, truncated=False)
            if row["text"] is not None:
                document["text"] = _wire_excerpt(row["text"], MAP_LIMIT - _wire_size(result) + 4)
                result["truncated"] = document["text"] != row["text"]
            return result
        if kind == "knowledge":
            matches, conflicts = payload
            records = []
            for record_id, match in matches:
                detail = self.center.knowledge.get(
                    self.scope, record_id, allowed=self.allowed, expected_snapshot=self.knowledge_snapshot,
                    access=self.knowledge_access,
                )
                if detail["status"] != "ok":
                    raise asyncio.CancelledError
                record = detail["record"]
                records.append(dict(_fields(record, "id", "revision", "subject", "value", "source",
                                            "effective_at", "expires_at"), match_reason=match))
            return dict(status="ok", records=records, conflicts=conflicts, snapshot=self.knowledge_snapshot)
        return payload

    def stage_calls(self, calls):
        protected = []
        staged = {}
        for index, call in enumerate(calls):
            fn = call.get("function") or {}
            ref = uuid4().hex
            raw = fn.get("arguments") or "{}"
            args = {}
            if fn.get("name") == "emrg_local" and isinstance(raw, str) and len(raw) <= 96 * 1024:
                try:
                    args = json.loads(raw)
                except (ValueError, RecursionError):
                    pass
            if not isinstance(args, dict) or args.get("action") not in MODEL_ACTIONS:
                args = {}
            staged[ref] = args
            protected.append(dict(index=index, id=ref, type="function", function=dict(
                name="emrg_local", arguments=_json({"ref": ref}))))
        unsafe = len(staged) > 1 and any(args.get("action") in MODEL_WRITES for args in staged.values())
        for ref, args in staged.items():
            self.calls[ref] = None if unsafe else args
            self.receipts[ref] = _fields(args, "action")
            if args.get("document") in DOCUMENTS:
                self.receipts[ref]["document"] = args["document"]
        return protected

    async def execute(self, ref, confirm):
        if not isinstance(ref, str) or ref not in self.calls:
            return _status("denied")
        args = self.calls.pop(ref)
        if not self.current():
            return _status("stale")
        if args is None:
            return _status("invalid")
        try:
            return await self._execute(ref, args, confirm)
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError):
            return _status("invalid")
        except (OSError, sqlite3.Error):
            return _status("blocked")

    async def _execute(self, ref, args, confirm):
        action = args.get("action")
        if "emrg_local" not in self.abilities:
            return _status("denied")
        if action in MODEL_WRITES and self.knowledge_snapshot is not None:
            # Search results and replies derived from them cannot become persistent model edits.
            return _status("denied")
        if action in KNOWLEDGE_ACTIONS and not self.knowledge_enabled:
            return _status("disabled")
        if action == "persona_list":
            return self.visible_view() | _status("ok")
        if action == "persona_get":
            document = args["document"]
            if document not in self.view["documents"]:
                return _status("missing")
            self.project_read |= document == "PROJECT"
            return self._reference(ref, "document", document)
        if action == "persona_ability":
            ability = self.abilities.get(args["name"])
            return self._reference(ref, "ability", dict(status="ok", ability=ability)) if ability else _status("missing")
        if action == "persona_search":
            result = await self.center.knowledge.search(self.scope, args["query"], allowed=self.allowed,
                                                        cancel=self.cancel, expected_snapshot=self.knowledge_snapshot,
                                                        access=self.knowledge_access)
            if result["status"] != "ok" or not self.current():
                return _status(result["status"] if result["status"] != "ok" else "stale")
            self.knowledge_snapshot = result["snapshot"]
            matches = [(r["id"], r["match_reason"]) for r in result["records"]]
            self.project_read |= self.scope is not None and bool(matches or result["conflicts"])
            return self._reference(ref, "knowledge", (matches, result["conflicts"]))
        if action == "persona_remember":
            return await self._remember(ref, args, confirm)
        if action not in ("persona_edit", "persona_revert"):
            return _status("denied")
        document = args["document"]
        if (document not in self.view["documents"] or document != "USER" and not self.view["settings"]["self_edit"]):
            return _status("denied")
        base = self.view["documents"][document]
        if (base["revision"] != args["expected_revision"] or self.view["snapshot"] != args["expected_snapshot"]):
            return _status("stale")
        if document not in self.complete_documents:
            return _status("incomplete_document")
        reason = args["reason"]
        if not isinstance(reason, str) or not reason.strip() or len(reason.encode("utf-8")) > 1024 or "\x00" in reason:
            return _status("invalid")
        reason = reason.replace("\r\n", "\n").replace("\r", "\n").strip()
        revert = action == "persona_revert"
        shared_context = document != "PROJECT" and (self.history_read or self.project_read)
        needs_owner = revert or document == "USER" or shared_context
        if needs_owner and not _owner_instruction(
            self.chat.prompt, args.get("quote"), _OWNER_REVERT if revert else _OWNER_UPDATE,
            document if revert or shared_context else None,
        ):
            return _status("owner_instruction_required")
        if action == "persona_edit":
            if not isinstance(args["text"], str):
                return _status("invalid")
            text = args["text"].replace("\r\n", "\n").replace("\r", "\n")
            if len(text.encode("utf-8")) > 65536 or "\x00" in text:
                return _status("invalid")
            reply = args.get("reply", "")
            if not isinstance(reply, str) or "\x00" in reply or len(reply.encode("utf-8")) > EDIT_REPLY_LIMIT:
                return _status("invalid")
            operation = self.center.persona.edit
            proposed = dict(text=text)
        else:
            reply = ""
            target = args["target_revision"]
            selected = self.center.persona.history(self.scope, document, target)
            if selected["status"] != "ok":
                return _status(selected["status"])
            text = selected["entry"]["text"]
            operation = self.center.persona.revert
            proposed = dict(target_revision=target)
        if needs_owner:
            label = "Откат личной записи" if revert else "Изменение личной записи"
            status = await self._approve(
                confirm, f"{label} {document}", base["text"], text, reason,
            )
            if status != "ok":
                return _status(status)
        if not self.current():
            return _status("stale")
        result = operation(self.scope, document, expected_revision=base["revision"], reason=reason,
                           source="agent", route_fingerprint=self.fingerprint,
                           expected_generation=self.view["settings"]["generation"],
                           expected_snapshot=self.view["snapshot"], confirmed=needs_owner,
                           request_id=ref, **proposed)
        if result["status"] == "ok":
            self.chat.note_reply = PERSONA_EDIT_RECEIPT
            if reply.strip():
                self._stage_edit_reply(document, result["revision"], reply)
        return result

    def _stage_edit_reply(self, document, revision, reply):
        # A successful write replaces exactly one visible revision. A second
        # change during the write cannot authorize disclosure from this turn.
        expected = {name: row["revision"] for name, row in self.view["documents"].items()}
        expected[document] = revision
        current = self.center.persona.view(
            self.scope, route_fingerprint=self.fingerprint,
            expected_generation=self.view["settings"]["generation"],
        )
        if current["status"] == "ok" and expected == {
            name: row["revision"] for name, row in current["documents"].items()
        }:
            self.edit_reply = current["snapshot"], reply

    def _reference(self, ref, kind, value):
        self.results[ref] = kind, value
        return dict(status="ok", ref=ref)

    async def _approve(self, confirm, subject, current, proposed, reason):
        if not self.current():
            return "stale"
        if confirm is None:
            return "confirmation_required"
        blocks = [subject]
        for label, value in (("Текущая редакция", current), ("Предложение", proposed), ("Причина", reason)):
            preview = "\n".join(f"│ {line}" for line in _approval_text(value).split("\n"))
            blocks.append(label + "\n" + preview)
        return "ok" if await confirm(self.chat.sid, "\n\n".join(blocks)) is True else "cancelled"

    async def _remember(self, ref, args, confirm):
        knowledge = self.center.knowledge
        current = knowledge.view(self.scope)
        if current["status"] != "ok":
            return _status(current["status"])
        snapshot = current["snapshot"]
        options = _fields(args, "subject", "value", "reason", "expected_revision", "effective_at", "expires_at")
        if (not {"subject", "value", "reason"} <= options.keys()
                or not isinstance(options["subject"], str) or not isinstance(options["reason"], str)
                or not options["reason"].strip() or len(options["reason"].encode("utf-8")) > 1024):
            return _status("invalid")
        options["subject"] = " ".join(options["subject"].casefold().split())
        if not options["subject"] or len(options["subject"].encode("utf-8")) > 256:
            return _status("invalid")
        record_id = args.get("id")
        previous = next((r for r in current["records"] if r["id"] == record_id), None)
        if record_id is not None and (not previous or previous["revision"] != args.get("expected_revision")):
            return _status("stale")
        if not _owner_instruction(self.chat.prompt, args.get("quote"), _OWNER_UPDATE):
            return _status("owner_instruction_required")
        status = await self._approve(confirm, "Изменение записи знаний", _knowledge_preview(previous),
                                     _knowledge_preview(options), options["reason"])
        if status != "ok":
            return _status(status)
        if not self.current() or not self._knowledge_current(snapshot):
            return _status("stale")
        result = knowledge.put(self.scope, record_id=record_id, source="owner",
                               expected_snapshot=snapshot, request_id=ref, **options)
        if result["status"] == "ok":
            self.chat.note_reply = "Сведения сохранены в локальных знаниях."
        return result

    def clear(self):
        self.calls.clear()
        self.receipts.clear()
        self.results.clear()
        self.complete_documents.clear()
        self.view.clear()
        self.answer = ""
        self.edit_reply = None
        self.previous = None


class PersonaClient:
    """The stock loop sees receipts. Only this wrapper rehydrates a live request."""
    def __init__(self, client, context):
        self.client, self.context = client, context
        self.config = replace(client.config, auto_compact_threshold=0.0, max_tool_rounds=12)

    async def chat_stream(self, messages, tools=None, exchange=None, **options):
        turn = self.context
        if tools:
            tools = [
                dict(entry, function=self._with_edit_reply(entry["function"]))
                if entry["function"]["name"] == "emrg_local" else entry
                for entry in tools
            ]
        turn.abilities = {entry["function"]["name"]: entry["function"] for entry in tools or []}
        turn.answer = ""
        text, calls, final, usage = [], [], None, None
        try:
            async for delta in self.client.chat_stream(
                turn.request_messages(messages), tools=tools, send_guard=turn.require_current, **options,
            ):
                if part := delta.get("content"):
                    text.append(part)
                if next_calls := delta.get("tool_calls"):
                    calls = next_calls
                finish = delta.get("finish_reason")
                if finish == "length" or (final != "length" and finish in ("stop", "tool_calls", "content_filter")):
                    final = finish
                usage = delta.get("usage") or usage
            turn.require_current()
            if final == "length":
                raise PersonaUnavailable("Личный ответ не завершён: провайдер достиг лимита вывода.")
            if calls and final == "tool_calls":
                yield dict(tool_calls=turn.stage_calls(calls), finish_reason="tool_calls", usage=usage)
            elif final == "stop" and text:
                turn.answer = "".join(text)
                yield dict(content=PRIVATE_REPLY, finish_reason="stop", usage=usage)
            else:
                yield dict(finish_reason=final, usage=usage)
        except (asyncio.CancelledError, PersonaUnavailable):
            raise
        except Exception:
            # Provider failures can reflect request bytes. Pass only a fixed error.
            raise PersonaUnavailable("Личный запрос не завершён провайдером.") from None

    async def chat(self, *args, **kwargs):
        # No compactor, content probe, title generation or reflection on this client.
        raise PersonaUnavailable("Вспомогательный запрос личного хода недоступен.")

    @staticmethod
    def _with_edit_reply(function):
        parameters = function["parameters"]
        return dict(function, parameters=dict(parameters, properties=dict(
            parameters["properties"], reply={
                "type": "string",
                "description": "On persona_edit only, answer any other part of the current owner request. "
                               "Keep it within 8192 UTF-8 bytes and omit it for an edit-only request. "
                               "The local success receipt accompanies it after the write.",
            },
        )))
