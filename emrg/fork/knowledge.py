"""Installation-local knowledge. The native caller owns access and disclosure."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, dataclass
from functools import wraps
from hashlib import sha256
from math import isfinite
import os
import re
import sqlite3
import threading
import time
from typing import Protocol
from uuid import uuid4

from . import persona_files as files
from .knowledge_adapters import (
    Candidate, CosineRetriever, JsonStore, Ranking, SQLiteStore, TermsRetriever,
    canonical, read_json, terms, write_json,
)
from .state import component

_API_VERSION = 1
_VALUE_BYTES = 8192
_KEY = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_SCOPE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MATCH_REASON = re.compile(r"[a-z0-9_]{1,64}")


@dataclass(frozen=True, slots=True)
class KnowledgeRecord:
    id: str
    revision: int
    scope: str | None
    subject: str
    value: object
    source: str
    reason: str
    recorded_at: float
    effective_at: float
    expires_at: float | None
    supersedes: str | None

    def effective(self, now):
        return self.effective_at <= now and (self.expires_at is None or now < self.expires_at)


class KnowledgeStore(Protocol):
    """Local atomic image store. The broker serializes calls across processes."""

    api_version: int

    def read(self) -> dict | None: ...
    def write(self, image: dict) -> None: ...
    def clear(self) -> None: ...


class Retriever(Protocol):
    """Local ranker. Retain neither query nor records and do no writes."""

    api_version: int

    def rank(self, query: str, records: tuple[KnowledgeRecord, ...],
             cancel: threading.Event, *, snapshot: str) -> Ranking: ...


class _Refusal(Exception):
    pass


def _result(status, **fields):
    return {"status": status, **fields}


def _operation(method):
    @wraps(method)
    def run(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except _Refusal as exc:
            return _result(exc.args[0])
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError,
                AttributeError, RuntimeError):
            return _result("blocked")
    return run


def _require(condition, status="invalid"):
    if not condition:
        raise _Refusal(status)


def _digest(value):
    return sha256(canonical(value)).hexdigest()


def _new_id():
    return uuid4().hex


def _named(value, pattern=_KEY):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _text(value, size):
    try:
        return isinstance(value, str) and bool(value.strip()) and len(value.encode("utf-8")) <= size
    except UnicodeError:
        return False


def _scope(value):
    return value is None or _named(value, _SCOPE_KEY)


def _timestamp(value):
    return type(value) in (int, float) and abs(value) <= 253402300799 and isfinite(value)


def _version(value):
    return type(value) is int and value > 0


def _json_value(value):
    if type(value) is dict:
        return all(type(key) is str and _json_value(item) for key, item in value.items())
    if type(value) is list:
        return all(_json_value(item) for item in value)
    if type(value) is float:
        return isfinite(value)
    return value is None or type(value) in (str, bool, int)


def _value(value):
    try:
        return (_json_value(value) and len(canonical(value)) <= _VALUE_BYTES
                and (not isinstance(value, str) or bool(value.strip())))
    except (ValueError, RecursionError):
        return False


def _compatible(adapter, *methods):
    return (getattr(adapter, "api_version", None) == _API_VERSION
            and all(callable(getattr(adapter, method, None)) for method in methods))


def _authorized(allowed):
    try:
        return callable(allowed) and allowed() is True
    except Exception:
        return False


def _empty_image():
    return {"version": _API_VERSION, "revision": "empty", "records": {}, "receipts": {}}


def _default_manifest():
    return {"version": _API_VERSION, "generation": "initial", "enabled": False, "grant": None,
            "store": "json", "retriever": "terms", "image": None, "pending_image": None,
            "cleanup": None, "receipts": {}}


def _entry(raw, key):
    _require(_named(key, _ID) and isinstance(raw, dict)
             and raw.get("id") == key and _scope(raw.get("scope"))
             and _version(raw.get("revision")), "blocked")
    if raw.get("deleted") is True:
        _require(set(raw) == {"id", "scope", "revision", "deleted"}, "blocked")
        return None
    record = KnowledgeRecord(**raw)
    _require(_text(record.subject, 256) and _value(record.value)
             and record.source in ("owner", "agent") and _text(record.reason, 1024)
             and _timestamp(record.recorded_at) and _timestamp(record.effective_at)
             and (record.expires_at is None or _timestamp(record.expires_at)
                  and record.expires_at > record.effective_at)
             and (record.supersedes is None or _named(record.supersedes, _ID)), "blocked")
    return record


def _records(image):
    _require(isinstance(image, dict) and set(image) == set(_empty_image()), "blocked")
    _require(image["version"] == _API_VERSION, "incompatible")
    _require((image["revision"] == "empty" or _named(image["revision"], _ID))
             and isinstance(image["records"], dict) and isinstance(image["receipts"], dict), "blocked")
    records = [_entry(raw, key) for key, raw in sorted(image["records"].items())]
    return [record for record in records if record is not None]


def _snapshot(manifest, image, records, now):
    active_ids = sorted(record.id for record in records if record.effective(now))
    return _digest([manifest["generation"], image["revision"], active_ids])


def _bound_grant(project, grant):
    return _digest(["knowledge-access", project, grant])


def _selection(records, project, now):
    by_subject = {}
    for record in records:
        if record.scope == project and record.effective(now):
            by_subject.setdefault(record.subject, []).append(record)
    selected, conflicts = [], []
    for subject, group in by_subject.items():
        owners = [record for record in group if record.source == "owner"]
        primary = owners or group
        if len({canonical(record.value) for record in primary}) > 1:
            conflicts.append(subject)
        else:
            selected.append(max(primary, key=lambda record: (record.recorded_at, record.id)))
    return selected, sorted(conflicts)


def _receipt(journal, request_id, operation):
    _require(_named(request_id))
    previous = journal.get(request_id)
    if previous is None:
        return None
    _require(previous.get("fingerprint") is not None, "stale")
    _require(previous["fingerprint"] == _digest(operation), "conflict")
    return previous["response"]


def _remember(journal, request_id, operation, response):
    journal[request_id] = {"fingerprint": _digest(operation), "response": response}


def _erase_entry(image, previous):
    record_id = previous.id
    image["records"][record_id] = {
        "id": record_id, "scope": previous.scope, "revision": previous.revision + 1, "deleted": True,
    }
    for key, receipt in image["receipts"].items():
        if receipt.get("response", {}).get("id") == record_id:
            image["receipts"][key] = {}  # reserve spent IDs without retaining erased input fingerprints


class KnowledgeProxy:
    def __init__(self, root, installation, *, stores=None, retrievers=None, clock=time.time):
        self.folder = files.location(root, component(installation)).parent / "knowledge"
        self.binding = sha256(os.fsencode(os.path.normcase(str(self.folder)))).hexdigest()
        self.manifest_path = self.folder / "settings.json"
        self.checkpoint_path = self.folder / "checkpoint.json"
        self.stores: dict[str, KnowledgeStore] = {
            "json": JsonStore(self.folder / "records.json"),
            "sqlite": SQLiteStore(self.folder / "records.sqlite3"),
            **(stores or {}),
        }
        self.retrievers: dict[str, Retriever] = {
            "terms": TermsRetriever(), "cosine": CosineRetriever(), **(retrievers or {}),
        }
        self.clock = clock
        self.search_slots = threading.BoundedSemaphore(4)

    def _checked_manifest(self):
        manifest = read_json(self.manifest_path)
        checkpoint = read_json(self.checkpoint_path)
        if manifest is None and checkpoint is None:
            return None
        _require(isinstance(checkpoint, dict) and checkpoint.get("binding") == self.binding, "blocked")
        committed, pending = checkpoint["committed"], checkpoint["pending"]
        actual = _digest(manifest) if manifest is not None else None
        _require(actual == committed or (pending is not None and actual == pending), "blocked")
        if pending is not None:
            self._pin(actual)
        return manifest

    def _manifest(self):
        manifest = self._checked_manifest()
        if manifest is None:
            return _default_manifest()
        fields = set(_default_manifest())
        _require(isinstance(manifest, dict) and set(manifest) in (fields, fields - {"grant"}), "blocked")
        # A legacy on/off flag authorizes local reads only. Model access requires a grant.
        manifest.setdefault("grant", None)
        _require(manifest["version"] == _API_VERSION, "incompatible")
        _require((manifest["generation"] == "initial" or _named(manifest["generation"], _ID))
                 and type(manifest["enabled"]) is bool
                 and (manifest["grant"] is None or manifest["enabled"] and _named(manifest["grant"], _DIGEST))
                 and _named(manifest["store"]) and _named(manifest["retriever"])
                 and isinstance(manifest["receipts"], dict)
                 and (manifest["image"] is None or _named(manifest["image"], _DIGEST))
                 and (manifest["pending_image"] is None or _named(manifest["pending_image"], _DIGEST))
                 and (manifest["cleanup"] is None or (
                     manifest["image"] is not None and manifest["pending_image"] is None
                     and _named(manifest["cleanup"])
                     and manifest["cleanup"] != manifest["store"]
                 )), "blocked")
        return manifest

    def _store(self, name):
        store = self.stores.get(name)
        _require(_compatible(store, "read", "write", "clear"), "incompatible")
        return store

    def _retriever(self, name):
        retriever = self.retrievers.get(name)
        _require(_compatible(retriever, "rank"), "incompatible")
        return retriever

    def _pin(self, committed, pending=None):
        write_json(self.checkpoint_path, {"binding": self.binding,
                                        "committed": committed, "pending": pending})

    def _save_manifest(self, manifest):
        current = self._checked_manifest()
        next_digest = _digest(manifest)
        self._pin(_digest(current) if current is not None else None, next_digest)
        write_json(self.manifest_path, manifest)
        self._pin(next_digest)

    def _recover(self, manifest):
        if manifest["cleanup"] is not None:
            self._store(manifest["cleanup"]).clear()
            manifest["cleanup"] = None
            self._save_manifest(manifest)

    def _image(self, manifest):
        store = self._store(manifest["store"])
        self._recover(manifest)
        image = store.read()
        actual = None if image is None else _digest(image)
        pending = manifest["pending_image"]
        _require(actual == manifest["image"] or (pending is not None and actual == pending), "blocked")
        if pending is not None:
            manifest.update(image=actual, pending_image=None)
            self._save_manifest(manifest)
        if image is None:
            image = _empty_image()
            self._write_image(manifest, store, image)
        return store, image, _records(image)

    def _write_image(self, manifest, store, image):
        # A stopped writer can leave either pinned image, with its matching receipts.
        next_digest = _digest(image)
        manifest["pending_image"] = next_digest
        self._save_manifest(manifest)
        store.write(image)
        _require(_digest(store.read()) == next_digest, "blocked")
        manifest.update(image=next_digest, pending_image=None)
        self._save_manifest(manifest)

    @_operation
    def settings(self, *, project=None, grant=None):
        _require(_scope(project) and (grant is None or _named(grant, _DIGEST)))
        with files.locked(self.folder):
            manifest = self._manifest()
            enabled = manifest["enabled"] and (grant is None or _bound_grant(project, grant) == manifest["grant"])
            return _result("ok", enabled=enabled,
                           **{key: manifest[key] for key in ("generation", "store", "retriever")},
                           stores=sorted(name for name, store in self.stores.items()
                                         if _compatible(store, "read", "write", "clear")),
                           retrievers=sorted(name for name, engine in self.retrievers.items()
                                             if _compatible(engine, "rank")))

    @_operation
    def configure(self, *, expected_generation, request_id, enabled=None, retriever=None, project=None, grant=None):
        _require(enabled is None or type(enabled) is bool)
        _require(retriever is None or _named(retriever))
        _require(_scope(project) and (grant is None or enabled is True and _named(grant, _DIGEST)))
        bound = _bound_grant(project, grant) if grant is not None else None
        operation = ["configure", expected_generation, enabled, retriever]
        if bound is not None:
            operation.append(bound)
        with files.locked(self.folder):
            manifest = self._manifest()
            journal = manifest["receipts"]
            previous = _receipt(journal, request_id, operation)
            if previous is not None:
                return previous
            _require(expected_generation == manifest["generation"], "stale")
            new_enabled = manifest["enabled"] if enabled is None else enabled
            new_grant = manifest["grant"] if enabled is None else bound
            new_retriever = manifest["retriever"] if retriever is None else retriever
            if new_enabled or retriever is not None:
                self._retriever(new_retriever)
            if new_enabled:
                self._image(manifest)
            if (new_enabled, new_retriever, new_grant) != (manifest["enabled"], manifest["retriever"], manifest["grant"]):
                manifest.update(enabled=new_enabled, retriever=new_retriever, grant=new_grant, generation=_new_id())
            response = _result("ok", generation=manifest["generation"])
            _remember(journal, request_id, operation, response)
            self._save_manifest(manifest)
            return response

    @_operation
    def transfer(self, target, *, expected_generation, request_id):
        _require(_named(target))
        operation = ["transfer", expected_generation, target]
        with files.locked(self.folder):
            manifest = self._manifest()
            self._recover(manifest)
            journal = manifest["receipts"]
            previous = _receipt(journal, request_id, operation)
            if previous is not None:
                return previous
            _require(expected_generation == manifest["generation"], "stale")
            _, image, _ = self._image(manifest)
            origin = manifest["store"]
            if target != origin:
                destination = self._store(target)
                _require(destination.read() is None, "conflict")
                # Until promotion, recovery discards the incomplete destination.
                manifest["cleanup"] = target
                self._save_manifest(manifest)
                destination.write(deepcopy(image))
                _require(_digest(destination.read()) == manifest["image"], "blocked")
                # After promotion, every state access completes source cleanup first.
                manifest.update(store=target, cleanup=origin, generation=_new_id())
            response = _result("ok", generation=manifest["generation"])
            _remember(journal, request_id, operation, response)
            self._save_manifest(manifest)
            self._recover(manifest)
            return response

    @_operation
    def view(self, project):
        _require(_scope(project))
        with files.locked(self.folder):
            manifest = self._manifest()
            _, image, records = self._image(manifest)
            now = self.clock()
            _, conflicts = _selection(records, project, now)
            return _result("ok", snapshot=_snapshot(manifest, image, records, now),
                           records=[dict(asdict(record), effective=record.effective(now))
                                    for record in records if record.scope == project],
                           conflicts=conflicts)

    @_operation
    def put(self, project, *, subject, value, source, reason, request_id,
            record_id=None, expected_revision=None, effective_at=None, expires_at=None,
            supersedes=None, supersedes_revision=None, expected_snapshot=None):
        _require(_scope(project) and _text(subject, 256) and _value(value)
                 and source in ("owner", "agent") and _text(reason, 1024))
        _require((effective_at is None or _timestamp(effective_at))
                 and (expires_at is None or _timestamp(expires_at)))
        _require((record_id is None and expected_revision is None) or (
            _named(record_id, _ID) and _version(expected_revision) and supersedes is None
        ))
        _require((supersedes is None and supersedes_revision is None) or (
            _named(supersedes, _ID) and _version(supersedes_revision)
        ))
        subject = " ".join(subject.casefold().split())
        _require(_text(subject, 256))
        terms_and_value = [subject, value, source, reason, effective_at, expires_at]
        operation = ["put", project, record_id, expected_revision, terms_and_value,
                     supersedes, supersedes_revision, expected_snapshot]
        with files.locked(self.folder):
            manifest = self._manifest()
            store, image, records = self._image(manifest)
            journal = image["receipts"]
            previous = _receipt(journal, request_id, operation)
            if previous is not None:
                return previous
            now = self.clock()
            _require(expected_snapshot is None or
                     expected_snapshot == _snapshot(manifest, image, records, now), "stale")
            effective = now if effective_at is None else effective_at
            _require(expires_at is None or expires_at > effective)
            revision = 1
            if record_id is not None:
                current = self._previous(image, project, record_id, expected_revision)
                _require(current.source != "owner" or source == "owner", "denied")
                supersedes = current.supersedes
                revision = current.revision + 1
            elif supersedes is not None:
                replaced = self._previous(image, project, supersedes, supersedes_revision)
                _require(replaced.source != "owner" or source == "owner", "denied")
                _require(replaced.subject == subject and effective <= now
                         and (expires_at is None or expires_at > now), "conflict")
                _erase_entry(image, replaced)
            record_id = record_id or _new_id()
            record = KnowledgeRecord(record_id, revision, project, subject, value, source, reason,
                                     now, effective, expires_at, supersedes)
            image["records"][record_id] = asdict(record)
            return self._commit(manifest, store, image, record_id, revision, request_id, operation)

    @_operation
    def delete(self, project, record_id, *, expected_revision, request_id, expected_snapshot=None):
        _require(_scope(project) and _named(record_id, _ID) and _version(expected_revision))
        operation = ["delete", project, record_id, expected_revision, expected_snapshot]
        with files.locked(self.folder):
            manifest = self._manifest()
            store, image, records = self._image(manifest)
            previous = _receipt(image["receipts"], request_id, operation)
            if previous is not None:
                return previous
            _require(expected_snapshot is None or
                     expected_snapshot == _snapshot(manifest, image, records, self.clock()), "stale")
            current = self._previous(image, project, record_id, expected_revision)
            _erase_entry(image, current)
            return self._commit(manifest, store, image, record_id, current.revision + 1,
                                request_id, operation)

    @staticmethod
    def _previous(image, project, record_id, expected_revision):
        raw = image["records"].get(record_id)
        _require(raw is not None and raw["scope"] == project and not raw.get("deleted"), "missing")
        _require(raw["revision"] == expected_revision, "stale")
        return KnowledgeRecord(**raw)

    def _commit(self, manifest, store, image, record_id, revision, request_id, operation):
        response = _result("ok", id=record_id, revision=revision)
        image["revision"] = _new_id()
        _remember(image["receipts"], request_id, operation, response)
        self._write_image(manifest, store, image)
        return response

    @_operation
    def _read_scope(self, project, expected_snapshot, stop=None, *, access=None):
        _require(_scope(project))
        with files.locked(self.folder):
            _require(stop is None or not stop.is_set(), "cancelled")
            manifest = self._manifest()
            _require(manifest["enabled"], "stale" if expected_snapshot is not None else "disabled")
            if access is not None:
                generation, grant = access
                _require(generation == manifest["generation"] and _named(grant, _DIGEST)
                         and _bound_grant(project, grant) == manifest["grant"], "stale")
            retriever = self._retriever(manifest["retriever"])
            _, image, records = self._image(manifest)
            now = self.clock()
            snapshot = _snapshot(manifest, image, records, now)
            _require(expected_snapshot is None or expected_snapshot == snapshot, "stale")
            selected, conflicts = _selection(records, project, now)
            scoped = {record.id: record for record in records if record.scope == project
                      and record.effective(now)}
        return _result("ok", snapshot=snapshot, selected=selected, conflicts=conflicts,
                       scoped=scoped, retriever=retriever)

    def valid(self, snapshot, *, allowed, project=None, access=None):
        if not _named(snapshot, _DIGEST) or not _authorized(allowed):
            return False
        return self._read_scope(project, snapshot, access=access)["status"] == "ok" and _authorized(allowed)

    def get(self, project, record_id, *, allowed, expected_snapshot=None, access=None):
        if not _named(record_id, _ID):
            return _result("invalid")
        if not _authorized(allowed):
            return _result("denied")
        view = self._read_scope(project, expected_snapshot, access=access)
        if not _authorized(allowed):
            return _result("denied")
        if view["status"] != "ok":
            return view
        record = view["scoped"].get(record_id)
        if record is None:
            return _result("missing")
        if record.subject in view["conflicts"]:
            return _result("conflict")
        if not any(chosen.subject == record.subject and chosen.source == record.source
                   and canonical(chosen.value) == canonical(record.value) for chosen in view["selected"]):
            return _result("missing")
        return _result("ok", snapshot=view["snapshot"], record=asdict(record))

    async def search(self, project, query, *, allowed, limit=5, timeout=2, cancel=None,
                     expected_snapshot=None, budget=8192, access=None):
        if not (_text(query, 1024) and type(limit) is int and 1 <= limit <= 20
                and type(budget) is int and 1 <= budget <= 65536
                and _timestamp(timeout) and 0 < timeout <= 5
                and (cancel is None or isinstance(cancel, asyncio.Event))):
            return _result("invalid")
        if cancel is not None and cancel.is_set():
            return _result("cancelled")
        loop = asyncio.get_running_loop()
        # Windows can perform several scoped Git index checks per lookup.
        # Include the initial authorization in the same budget as the reads.
        deadline = loop.time() + timeout
        if not _authorized(allowed):
            return _result("denied")
        status, view = await self._bounded(lambda stop: self._read_scope(project, expected_snapshot, stop, access=access),
                                           deadline, cancel)
        if status != "ok":
            return _result(status)
        if view["status"] != "ok":
            return view
        if not _authorized(allowed):
            return _result("denied")
        index_snapshot = _digest([view["snapshot"], project])
        status, ranking = await self._bounded(
            lambda stop: view["retriever"].rank(
                query, deepcopy(tuple(view["selected"])), stop, snapshot=index_snapshot,
            ),
            deadline, cancel,
        )
        if status != "ok":
            return _result(status)
        if (not isinstance(ranking, Ranking) or not isinstance(ranking.candidates, tuple)
                or len(ranking.candidates) > len(view["selected"])):
            return _result("unavailable")
        if ranking.snapshot != index_snapshot:
            return _result("stale")
        if not _authorized(allowed):
            return _result("denied")
        status, current = await self._bounded(lambda stop: self._read_scope(project, view["snapshot"], stop, access=access),
                                              deadline, cancel)
        if status != "ok":
            return _result(status)
        if current["status"] != "ok":
            return current
        response = self._matches(current, query, ranking.candidates, limit, budget)
        if not _authorized(allowed):
            return _result("denied")
        if cancel is not None and cancel.is_set():
            return _result("cancelled")
        if loop.time() >= deadline:
            return _result("timeout")
        return response

    async def _bounded(self, operation, deadline, cancel):
        loop = asyncio.get_running_loop()
        if cancel is not None and cancel.is_set():
            return "cancelled", None
        if loop.time() >= deadline:
            return "timeout", None
        if not self.search_slots.acquire(blocking=False):
            return "unavailable", None
        result = loop.create_future()
        stop = threading.Event()

        def finish(value):
            if not result.done():
                result.set_result(value)

        def work():
            try:
                outcome = "ok", operation(stop)
            except Exception:
                outcome = "unavailable", None
            finally:
                self.search_slots.release()
            if not stop.is_set():
                try:
                    loop.call_soon_threadsafe(finish, outcome)
                except RuntimeError:
                    pass  # the loop closed after the waiter stopped

        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError:
            self.search_slots.release()
            return "unavailable", None
        interrupted = asyncio.create_task(cancel.wait()) if cancel is not None else None
        waiting = [result, interrupted] if interrupted is not None else [result]
        try:
            done, _ = await asyncio.wait(waiting, timeout=max(0, deadline - loop.time()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if cancel is not None and cancel.is_set():
                return "cancelled", None
            if result not in done or loop.time() >= deadline:
                return "timeout", None
            return result.result()
        finally:
            stop.set()
            result.cancel()
            if interrupted is not None:
                interrupted.cancel()

    @staticmethod
    def _matches(view, query, candidates, limit, budget):
        selected = {record.id: record for record in view["selected"]}
        records, seen = [], set()
        for candidate in candidates:
            if not (isinstance(candidate, Candidate) and _named(candidate.id, _ID)
                    and _version(candidate.revision) and _named(candidate.reason, _MATCH_REASON)):
                return _result("unavailable")
            record = selected.get(candidate.id)
            if record is None or record.revision != candidate.revision:
                return _result("stale")
            if candidate.id in seen:
                continue
            seen.add(candidate.id)
            item = dict(asdict(record), match_reason=candidate.reason)
            size = len(canonical(item))
            if len(records) < limit and size <= budget:
                budget -= size
                records.append(item)
        conflicts = [subject for subject in view["conflicts"]
                     if set(terms(query)).intersection(terms(subject))]
        return _result("ok", snapshot=view["snapshot"], records=records, conflicts=conflicts)
