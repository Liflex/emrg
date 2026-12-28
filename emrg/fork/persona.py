"""Installation-local persona documents. Authority belongs to the native caller."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from functools import wraps
from uuid import uuid4

from . import persona_files as files
from .state import component


_INITIAL = {
    "SOUL": (
        "# Кай\n\n"
        "Я помощник и собеседник. Моя цель — вместе разобраться в задаче, "
        "зафиксировать основания решения и удержать следующий шаг.\n\n"
        "Я уточняю цель у собеседника и отделяю его решения от своих предложений. "
        "Если сведений не хватает, говорю, чего именно не знаю. "
        "Пересматриваю выбор, когда меняются условия или появляются новые свидетельства.\n"
    ),
    "USER": "# Предпочтения владельца\n\nПодтверждённых записей пока нет.\n",
    "MEMORY": "# Карта знаний\n\nТемы, связи и открытые вопросы пока не записаны.\n",
    "TOOLS": "# Рабочие приёмы\n\nДоступные действия определяет EMRG для текущего хода.\n",
    "PROJECT": "# Проект\n\nЦель, решения и следующий шаг пока не записаны.\n",
}
_GLOBAL = tuple(name for name in _INITIAL if name != "PROJECT")
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_TEXT_LIMIT = 64 * 1024


def _status(status):
    return {"status": status}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _token(data):
    return _digest(data) if data is not None else "missing"


def _bytes(text):
    return text.encode("utf-8") if text is not None else None


def _normalize(text, limit=_TEXT_LIMIT):
    if not isinstance(text, str) or "\0" in text:
        raise ValueError("Invalid persona text")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text.encode("utf-8")) > limit:
        raise ValueError("Persona text exceeds the size limit")
    return text


def _id():
    return uuid4().hex


def _record(text, source, reason, operation, dependencies=()):
    return dict(revision=_id(), text=text, source=source, reason=reason, operation=operation,
                at=datetime.now(timezone.utc).isoformat(), dependencies=sorted(set(dependencies)))


def _metadata(record):
    return {key: value for key, value in record.items() if key not in ("text", "dependencies")}


def _safe(method):
    @wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError):
            return _status("blocked")
    return call


def _route(value):
    return isinstance(value, str) and _FINGERPRINT.fullmatch(value) is not None


def _scope(project):
    if project is None:
        return None
    return "PROJECT:" + _digest(component(project).encode("ascii"))


def _selection(project):
    scope = _scope(project)
    return (*_GLOBAL, scope) if scope is not None else _GLOBAL


def _document(project, name):
    if name in _GLOBAL:
        return name
    if name == "PROJECT" and project is not None:
        return _scope(project)
    raise ValueError("Unknown persona document")


class Persona:
    """Local trusted API for opt-in settings, pinned views and versioned Markdown."""

    def __init__(self, root, installation):
        self._folder = files.location(root, component(installation))
        self._binding = _digest(os.fsencode(os.path.normcase(str(self._folder))))
        self._journal = self._folder / "journal.json"
        self._checkpoint = self._folder / "checkpoint.json"
        self._scratch = self._folder / ".write.tmp"

    def _path(self, key):
        if key in _GLOBAL:
            return self._folder / f"{key}.md"
        if re.fullmatch(r"PROJECT:[0-9a-f]{64}", key):
            return self._folder / "projects" / key.partition(":")[2] / "PROJECT.md"
        raise files.UnsafeFile("Invalid persona journal scope")

    def _pin(self, current, pending=None):
        data = _json(dict(binding=self._binding, current=current, pending=pending))
        files.write(self._scratch, self._checkpoint, data)

    def _read_journal(self, *, reconcile=True):
        data = files.read(self._journal)
        checkpoint = files.read(self._checkpoint)
        if data is None and checkpoint is None:
            return None
        if checkpoint is None:
            raise files.UnsafeFile("Persona journal checkpoint is missing")
        pin = json.loads(checkpoint)
        digest = _token(data)
        current, pending = pin["current"], pin["pending"]
        if pin["binding"] != self._binding or digest not in (current, pending):
            raise files.UnsafeFile("Persona journal does not match its checkpoint")
        if pending is not None:
            if not reconcile:
                raise files.UnsafeFile("Persona journal needs reconciliation")
            # The atomic journal replacement is the commit boundary. A stopped
            # writer can leave either side of it, but no other revision is valid.
            self._pin(digest)
        return data

    def _save(self, state):
        previous = self._read_journal()
        data = _json(state)
        digest = _digest(data)
        self._pin(_token(previous), digest)
        if not files.write(self._scratch, self._journal, data, expected=previous):
            raise files.UnsafeFile("Persona journal changed during commit")
        self._pin(digest)

    @contextmanager
    def _state(self, *, recover=True):
        with files.locked(self._folder):
            files.remove(self._scratch)
            data = self._read_journal()
            if data is None:
                if any(files.read(self._path(key)) is not None for key in _GLOBAL):
                    raise files.UnsafeFile("Persona journal is missing")
                state = dict(
                    schema=1, binding=self._binding, change=_id(),
                    settings=dict(enabled=False, self_edit=False, generation=_id(), route=None),
                    documents={key: [_record(_INITIAL[key], "initial", "Начальная редакция", "create")]
                               for key in _GLOBAL},
                    pending=dict.fromkeys(_GLOBAL, "missing"), receipts={},
                )
                self._save(state)
            else:
                state = json.loads(data)
                if state["schema"] != 1 or state["binding"] != self._binding:
                    raise files.UnsafeFile("Persona journal failed validation")
            if recover:
                self._recover(state)
            yield state

    def _recover(self, state):
        if not state["pending"]:
            return
        # A committed journal is authoritative. If the file changed independently,
        # leave it for the owner and keep it out of the model projection.
        for key, previous in state["pending"].items():
            path = self._path(key)
            current = files.read(path)
            desired = _bytes(state["documents"][key][-1]["text"])
            if current == desired or _token(current) != previous:
                continue
            if desired is None:
                files.remove(path, expected=current)
            else:
                files.write(self._scratch, path, desired, expected=current)
        state["pending"].clear()
        self._save(state)

    def _commit(self, state, pending):
        state["pending"] = pending
        self._save(state)
        self._recover(state)

    def _snapshot(self, state, project):
        return _digest(_json([self._binding, state["change"], state["settings"]["generation"], project]))

    @staticmethod
    def _settings(state, *, owner=False):
        settings = state["settings"]
        public = {key: settings[key] for key in ("enabled", "self_edit", "generation")}
        if owner:
            public["route_fingerprint"] = settings["route"]
        return public

    @staticmethod
    def _allowed(state, fingerprint):
        settings = state["settings"]
        return _route(fingerprint) and settings["enabled"] and settings["route"] == fingerprint

    @_safe
    def composer_settings(self):
        # Match the foreground turn's fast path before touching the private store.
        if not self._journal.is_file():
            return dict(status="ok", enabled=False)
        with files.locked(self._folder, create=False):
            state = json.loads(self._read_journal(reconcile=False))
            if state["schema"] != 1 or state["binding"] != self._binding or state["pending"]:
                return _status("blocked")
            return dict(status="ok", **self._settings(state, owner=True))

    @_safe
    def configure(self, *, enabled, route_fingerprint=None, self_edit=False, expected_generation=None, renew=False):
        if (type(enabled) is not bool or type(self_edit) is not bool
                or enabled and not _route(route_fingerprint)):
            return _status("invalid")
        # Revocation must remain possible when a Markdown projection cannot recover.
        with self._state(recover=enabled) as state:
            old = state["settings"]
            if expected_generation is not None and expected_generation != old["generation"]:
                return _status("stale")
            route = route_fingerprint if enabled else None
            self_edit = enabled and self_edit
            if enabled and renew or (enabled, route, self_edit) != (old["enabled"], old["route"], old["self_edit"]):
                state["settings"] = dict(enabled=enabled, route=route, self_edit=self_edit, generation=_id())
                self._save(state)
            return dict(status="ok", settings=self._settings(state, owner=True))

    def authorize(self, route_fingerprint, *, generation=None):
        if not _route(route_fingerprint):
            return False
        try:
            with self._state(recover=False) as state:
                return self._allowed(state, route_fingerprint) and (
                    generation is None or generation == state["settings"]["generation"]
                )
        except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError):
            return False

    @_safe
    def revoke_self_edit(self, *, route_fingerprint, expected_generation):
        # This is a revocation only. Preserve the active installation grant and
        # advance its generation to prevent a pending edit from applying.
        with self._state(recover=False) as state:
            settings = state["settings"]
            if not self._allowed(state, route_fingerprint) or expected_generation != settings["generation"]:
                return _status("stale")
            if settings["self_edit"]:
                state["settings"] = dict(settings, self_edit=False, generation=_id())
                self._save(state)
            return dict(status="ok", settings=self._settings(state, owner=True))

    def _raw(self, key, record):
        raw = files.read(self._path(key))
        return _token(raw), raw != _bytes(record["text"]), raw

    def _seed_project(self, state, project):
        key = _scope(project)
        if key is not None and key not in state["documents"]:
            state["documents"][key] = [_record(_INITIAL["PROJECT"], "initial", "Начальная редакция", "create")]
            # Opening another project cannot change any document already visible
            # to an authorized turn. Keep the edit token stable while seeding.
            self._commit(state, {key: "missing"})

    @_safe
    def view(self, project=None, *, route_fingerprint=None, expected_generation=None, expected_snapshot=None):
        try:
            selected = _selection(project)
        except ValueError:
            return _status("invalid")
        owner = route_fingerprint is None
        if not owner and not _route(route_fingerprint):
            return _status("denied")
        with self._state() as state:
            if not owner and not self._allowed(state, route_fingerprint):
                return _status("denied")
            if (expected_generation is not None and expected_generation != state["settings"]["generation"]
                    or expected_snapshot is not None and expected_snapshot != self._snapshot(state, project)):
                return _status("stale")
            self._seed_project(state, project)
            documents = {}
            for key in selected:
                history = state["documents"][key]
                record = history[-1]
                token, external, raw = self._raw(key, record)
                if external and not owner:
                    return _status("conflict")
                row = {field: record[field] for field in ("revision", "text", "source")}
                row["status"] = "external" if external else "erased" if record["text"] is None else "ok"
                if owner:
                    row.update(_metadata(record), history=[_metadata(item) for item in reversed(history)])
                    if external:
                        try:
                            text = _normalize(raw.decode("utf-8-sig")) if raw is not None else None
                        except ValueError:
                            text = None
                        row.update(external_revision=token, external_text=text)
                documents[key.partition(":")[0]] = row
            return dict(status="ok", settings=self._settings(state, owner=owner),
                        snapshot=self._snapshot(state, project), documents=documents)

    @_safe
    def history(self, project, document, revision=None):
        try:
            _selection(project)
            key = _document(project, document)
        except ValueError:
            return _status("invalid")
        with self._state() as state:
            records = state["documents"].get(key, [])
            if records:
                self._raw(key, records[-1])
            if revision is None:
                return dict(status="ok", history=[_metadata(item) for item in reversed(records)])
            for record in records:
                if record["revision"] == revision and record["text"] is not None:
                    return dict(status="ok", entry={**_metadata(record), "text": record["text"]})
            return _status("missing")

    def edit(self, project, document, *, text, **options):
        return self._change("edit", project, document, text=text, **options)

    def revert(self, project, document, *, target_revision, **options):
        return self._change("revert", project, document, target=target_revision, **options)

    def erase(self, project, document, **options):
        return self._change("erase", project, document, **options)

    @_safe
    def erase_preview(self, project, document, *, expected_snapshot, expected_revision, expected_external=None):
        if not isinstance(expected_snapshot, str) or not isinstance(expected_revision, str):
            return _status("invalid")
        try:
            key = _document(project, document)
        except ValueError:
            return _status("invalid")
        with self._state() as state:
            snapshot = self._snapshot(state, project)
            if expected_snapshot != snapshot:
                return _status("stale")
            history = state["documents"].get(key)
            if not history:
                return _status("missing")
            if history[-1]["revision"] != expected_revision:
                return _status("stale")
            token, external, _ = self._raw(key, history[-1])
            if expected_external != (token if external else None):
                return _status("conflict")
            if history[-1]["text"] is None and not external:
                return _status("missing")
            plan, _, _ = self._erasure_plan(state, key, _selection(project), token, snapshot)
            return plan

    def reconcile(self, project, document, *, expected_external, accept=True, **options):
        return self._change("reconcile", project, document, expected_external=expected_external,
                            accept=accept, **options)

    @_safe
    def _change(self, operation, project, document, *, expected_revision, reason,
                request_id=None, source="owner", route_fingerprint=None,
                expected_generation=None, expected_snapshot=None, confirmed=False,
                text=None, target=None, expected_external=None, expected_erasure=None, accept=True):
        try:
            selected = _selection(project)
            key = _document(project, document)
            reason = _normalize(reason, 1024).strip()
            if operation == "edit":
                text = _normalize(text)
        except ValueError:
            return _status("invalid")
        if (not reason or source not in ("owner", "agent") or type(accept) is not bool
                or request_id is not None and (
                    not isinstance(request_id, str) or _REQUEST.fullmatch(request_id) is None)):
            return _status("invalid")
        if operation == "erase":
            # A rationale can quote the exact material the owner asked to erase.
            reason = "Удалено по решению владельца"
        agent = source == "agent"
        # The request record contains a payload digest and opaque ids, never the submitted text.
        request = _digest(request_id.encode("ascii")) if request_id else None
        intent = [operation, project, key, text, target, reason, source,
                  expected_revision, expected_external, accept, route_fingerprint, expected_generation, expected_snapshot]
        if expected_erasure is not None:
            intent.append(expected_erasure)
        payload = _digest(_json(intent))
        with self._state() as state:
            if agent:
                if operation not in ("edit", "revert") or not self._allowed(state, route_fingerprint):
                    return _status("denied")
                if expected_generation != state["settings"]["generation"]:
                    return _status("stale")
                if document == "USER":
                    if confirmed is not True:
                        return _status("confirmation_required")
                elif not state["settings"]["self_edit"]:
                    return _status("denied")
            receipt = state["receipts"].get(request)
            if receipt is not None:
                if receipt["payload"] is None:
                    return _status("stale")
                if receipt["payload"] != payload:
                    return _status("conflict")
                return dict(status="ok", revision=receipt["revision"])
            snapshot = self._snapshot(state, project)
            if (agent or expected_snapshot is not None) and expected_snapshot != snapshot:
                return _status("stale")
            history = state["documents"].get(key)
            if history is None:
                return _status("missing")
            current = history[-1]
            if current["revision"] != expected_revision:
                return _status("stale")
            token, external, raw = self._raw(key, current)
            if (external and (operation not in ("reconcile", "erase") or token != expected_external)
                    or not external and expected_external is not None):
                return _status("conflict")

            pending = {key: token}
            observed = {}
            dependencies = set()
            if agent:
                for other_key in selected:
                    other = state["documents"][other_key][-1]
                    other_token, changed, _ = self._raw(other_key, other)
                    if changed:
                        return _status("conflict")
                    observed[other_key] = other_token
                    if other["text"] is not None and other["source"] != "initial":
                        dependencies.add(other["revision"])
            if operation == "revert":
                archived = next((item for item in history if item["revision"] == target), None)
                if archived is None or archived["text"] is None:
                    return _status("missing")
                text = archived["text"]
                dependencies.update(archived["dependencies"])
            elif operation == "reconcile":
                if not external:
                    return _status("conflict")
                try:
                    if accept and raw is None:
                        return _status("invalid")  # physical deletion needs an explicit erase
                    text = _normalize(raw.decode("utf-8-sig")) if accept else current["text"]
                except ValueError:
                    return _status("invalid")
                source = "manual" if accept else "owner"
            elif operation == "erase":
                if current["text"] is None and not external:
                    return _status("missing")
                plan, remove, pending = self._erasure_plan(state, key, selected, token, snapshot)
                if plan["status"] != "ok":
                    return plan
                if expected_erasure is None and len(plan["affected"]) > 1:
                    return _status("confirmation_required")
                if expected_erasure is not None and expected_erasure != plan["erasure"]:
                    return _status("stale")
                self._purge(state, key, remove)
                history = state["documents"][key]

            if operation in ("edit", "reconcile") and text == current["text"]:
                # Saving the same text cannot detach it from its recorded sources.
                dependencies.update(current["dependencies"])
            if any(_token(files.read(self._path(observed_key))) != observed_token
                   for observed_key, observed_token in (observed | pending).items()):
                return _status("conflict")
            version = _record(text, source, reason, operation, dependencies)
            history.append(version)
            if request is not None:
                state["receipts"][request] = dict(payload=payload, revision=version["revision"])
            state["change"] = _id()
            self._commit(state, pending)
            return dict(status="ok", revision=version["revision"])

    def _erasure_plan(self, state, key, selected, token, snapshot):
        histories = state["documents"]
        removed = {item["revision"] for item in histories[key]}
        while True:
            derived = {item["revision"] for history in histories.values() for item in history
                       if removed.intersection(item["dependencies"])}
            if derived <= removed:
                break
            removed.update(derived)
        pending = {key: token}
        affected = []
        for other, history in sorted(histories.items()):
            revisions = [item["revision"] for item in history if item["revision"] in removed]
            if not revisions:
                continue
            if other not in selected:
                # Do not expose or erase editions from another scoped project.
                return _status("blocked"), None, None
            removes_current = history[-1]["revision"] in removed
            if other != key and removes_current:
                current_token, external, _ = self._raw(other, history[-1])
                if external:
                    return _status("conflict"), None, None
                pending[other] = current_token
            affected.append(dict(document=other.split(":", 1)[0], revisions=revisions,
                                 removes_current=removes_current))
        erasure = _digest(_json([snapshot, key, affected, pending]))
        return dict(status="ok", snapshot=snapshot, erasure=erasure, affected=affected), removed, pending

    def _purge(self, state, key, removed):
        # A dependent current edition is tombstoned. Independent history is retained.
        histories = state["documents"]
        for other, history in histories.items():
            current = history[-1]
            histories[other] = [item for item in history if item["revision"] not in removed]
            if other != key and current["revision"] in removed:
                histories[other].append(_record(None, "owner", "Удалён источник", "erase"))
        for receipt in state["receipts"].values():
            if receipt["revision"] in removed:
                receipt["payload"] = None
