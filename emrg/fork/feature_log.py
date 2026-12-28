"""Installation-local feature history and community draft previews."""

import json
import re
from pathlib import Path
from subprocess import SubprocessError

from .cards import PENDING
from .journal import write
from .trees import commit_id, git

_CATALOG_PATH = "docs/fork-features.json"
_LANGUAGES = ("ru", "en", "zh")
_HISTORY = {"applied": "shipped", "rolled_back": "reverted"}
_LOCAL_STATUS = dict.fromkeys(PENDING | {"committed"}, "pending") | _HISTORY
_SKIP_STATES = {"reject": "rejected", "cancel": "cancelled", "skip_history": "rejected"}
_DRAFT = {
    "ru": {
        "title": "Предложение для EMRG",
        "pending": "Идея на рассмотрении. Опишите ожидаемое поведение на вымышленном примере.",
        "shipped": "Локальное изменение было применено. Опишите, что стало лучше на вымышленном примере.",
        "reverted": "Локальное изменение было отменено. Опишите, какой результат стоило бы сохранить.",
        "verify": "Проверка",
        "example": "Укажите шаги и ожидаемый результат на вымышленных данных.",
    },
    "en": {
        "title": "Proposal for EMRG",
        "pending": "This idea is under review. Describe the expected behavior with a synthetic example.",
        "shipped": "A local change was applied. Describe the benefit with a synthetic example.",
        "reverted": "A local change was reverted. Describe the outcome worth preserving.",
        "verify": "How to verify",
        "example": "Give the steps and expected result using synthetic data.",
    },
    "zh": {
        "title": "EMRG 功能提案",
        "pending": "此想法正在评审。请用虚构示例描述预期行为。",
        "shipped": "本地变更已应用。请用虚构示例描述改进效果。",
        "reverted": "本地变更已回退。请描述值得保留的效果。",
        "verify": "验证方法",
        "example": "请用虚构数据写出验证步骤和预期结果。",
    },
}


def _revision(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{7,64}", value) else None


def _catalog(commit):
    # Source and prepared installs both run from a selected Git tree. Read its
    # object directly so a dirty file or a later checkout cannot alter the catalog.
    try:
        commit_id(commit)
        tree = Path(__file__).resolve().parents[2]
        catalog = json.loads(git(tree, "--no-lazy-fetch", "cat-file", "blob", f"{commit}:{_CATALOG_PATH}"))
        if type(catalog["version"]) is not int or catalog["version"] != 1:
            return None, []
        seen = set()
        entries = []
        for item in catalog["features"]:
            key = item["id"]
            if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", key) or key in seen
                    or item["origin"] not in ("fork", "upstream")
                    or item["area"] not in ("core", "module", "mixed", "unknown")):
                return None, []
            seen.add(key)
            text = {lang: {field: item["text"][lang][field] for field in ("title", "summary", "verify")}
                    for lang in _LANGUAGES}
            if not all(isinstance(value, str) and value.strip()
                       for translation in text.values() for value in translation.values()):
                return None, []
            entries.append(dict(id=f"catalog:{key}", status="shipped", text=text,
                                origin=item["origin"], area=item["area"],
                                revision=_revision(item.get("revision")), draft_revision=commit))
        return catalog["version"], entries
    except (OSError, ValueError, TypeError, KeyError, SubprocessError):
        return None, []


def _area(paths):
    if not isinstance(paths, list):
        return "unknown"
    prefixes = tuple(path.replace("\\", "/") for path in paths if isinstance(path, str))
    module = any(path.startswith("modules/") for path in prefixes)
    core = any(path.startswith(("emrg/", "bootstrap/")) for path in prefixes)
    if module and core:
        return "mixed"
    if module:
        return "module"
    return "core" if core else "unknown"


def _full_revision(value):
    return _revision(value) if isinstance(value, str) and len(value) in (40, 64) else None


def _events(db):
    history = {}
    upstream = {}
    for rowid, cid, at, action, source, state, start, tip, base, commit, installed in db.execute("""
        SELECT rowid, cid, at, action, json_extract(snapshot, '$.source'), json_extract(snapshot, '$.state'),
               json_extract(snapshot, '$.start'), json_extract(snapshot, '$.tip'),
               json_extract(snapshot, '$.base'), json_extract(snapshot, '$.bundle.commit'),
               json_extract(snapshot, '$.installed_commit')
        FROM events WHERE action IN ('applied', 'rolled_back', 'reject', 'cancel', 'skip_history')
        ORDER BY rowid
    """):
        if source != "upstream":
            if action in _HISTORY:
                history.setdefault(cid, []).append(dict(status=_HISTORY[action], at=at))
            continue
        if action in _SKIP_STATES and state == _SKIP_STATES[action]:
            upstream[cid] = dict(decision=action, at=at, start=_full_revision(start),
                                 tip=_full_revision(tip), id=f"upstream-skip:{rowid}")
        elif action == state == "applied":
            upstream[cid] = dict(decision=action, at=at, start=_full_revision(start),
                                 tip=_full_revision(tip),
                                 revision=_full_revision(commit) or _full_revision(installed))
            history.setdefault(cid, []).append(dict(status="shipped", at=at))
        elif action == state == "rolled_back" and upstream.get(cid, {}).get("decision") == "applied":
            history.setdefault(cid, []).append(dict(status="reverted", at=at,
                                                     target_revision=_full_revision(base)))
    return history, upstream


def _local(cards, active_commit):
    history, outcomes = _events(cards.db)

    entries = []
    for card in cards.all():
        cid = card["id"]
        source = card["source"]
        events = history.get(cid, [])
        outcome = outcomes.get(cid) if source == "upstream" else None
        status = _LOCAL_STATUS.get(card["state"])
        redacted = card.get("redacted") is True
        summary = card.get("summary")
        revision = None
        upstream = None
        if outcome:
            revision = outcome.get("revision")
            # Returning to a previously applied commit need not change its card state.
            active = revision is not None and revision == active_commit
            upstream = {key: outcome[key] for key in ("decision", "at", "start", "tip")} | {"active": active}
            status = "skipped"
            if outcome["decision"] == "applied":
                status = "shipped" if active else events[-1]["status"]
        elif status is None or (source == "upstream" and status != "pending"):
            continue
        elif status != "pending":
            bundle = card.get("bundle") or {}
            revision = _revision(bundle.get("commit")) or _revision(card.get("installed_commit"))
        origin = {"upstream": "upstream", "initiative": "fork",
                  "order": "fork", "feedback": "fork"}.get(source, "unknown")
        entry = dict(
            id=outcome["id"] if status == "skipped" else f"card:{cid}",
            status=status, origin=origin, initiative=source == "initiative",
            area="unknown" if redacted else _area(card.get("paths")),
            summary=summary[:500] if not outcome and not redacted and isinstance(summary, str) else None,
            revision=revision, history=events, redacted=redacted,
        )
        if upstream is not None:
            entry["upstream"] = upstream
        if status != "skipped":
            entry["draft_revision"] = str(card["version"])
        entries.append(entry)
    return entries


def _shortlist(db):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feature_shortlist'")
    if not exists.fetchone():
        return set()
    return {row[0] for row in db.execute("SELECT id FROM feature_shortlist")}


def _set_shortlist(db, key, selected):
    with write(db):
        db.execute("CREATE TABLE IF NOT EXISTS feature_shortlist (id TEXT PRIMARY KEY)")
        if selected:
            db.execute("INSERT OR IGNORE INTO feature_shortlist VALUES (?)", (key,))
        else:
            db.execute("DELETE FROM feature_shortlist WHERE id=?", (key,))


def _draft(db, commit, key, lang, expected):
    template = _DRAFT[lang]
    prefix, _, cid = key.partition(":")
    if prefix == "catalog":
        if expected != commit:
            return dict(status="stale")
        _, catalog = _catalog(commit)
        item = next((entry for entry in catalog if entry["id"] == key), None)
        if item is None:
            return dict(status="not_found")
        # Only the versioned public catalog supplies text to a community draft.
        text = item["text"][lang]
        title, summary, verify = text["title"], text["summary"], text["verify"]
    else:
        if prefix != "card":
            return dict(status="not_found")
        row = db.execute("SELECT json_extract(body, '$.state'), json_extract(body, '$.version'), "
                         "json_extract(body, '$.source') "
                         "FROM cards WHERE id=?", (cid,)).fetchone()
        if row and row[2] == "upstream" and row[0] in _SKIP_STATES.values():
            return dict(status="not_found")
        if row and str(row[1]) != expected:
            return dict(status="stale")
        status = _LOCAL_STATUS.get(row[0]) if row else None
        if status is None:
            return dict(status="not_found")
        title, summary, verify = template["title"], template[status], template["example"]
    return dict(status="ok", draft_revision=expected,
                draft=f"{title}\n\n{summary}\n\n{template['verify']}\n{verify}")


def handle_feature_log(runtime, request):
    """Dispatch a feature journal operation on the desktop controller loop."""
    if request.get("desktop") is not True:
        return dict(status="denied")
    generation = request.get("window_generation")
    displayed = request.get("generation")
    if (type(generation) is not int or type(displayed) is not int
            or generation != displayed or generation != runtime.generation):
        return dict(status="stale")
    active = runtime.journal.current()
    commit = active["bundle"]
    if (active["generation"] != generation or active["phase"] != "running"
            or commit != runtime.observation_revision):
        return dict(status="stale")
    if runtime.window_busy() or runtime.activity.draining:
        return dict(status="busy")

    action = request.get("action")
    key = request.get("id")
    selected = request.get("selected")
    lang = request.get("lang")
    expected = request.get("expected_revision")
    if (action not in ("list", "shortlist", "draft")
            or action != "list" and not isinstance(key, str)
            or action == "shortlist" and type(selected) is not bool
            or action == "draft" and (lang not in _LANGUAGES or not isinstance(expected, str) or not expected)):
        return dict(status="invalid")

    db = runtime.cards.db
    if action == "draft":
        return _draft(db, commit, key, lang, expected)
    version, catalog = _catalog(commit)
    local = _local(runtime.cards, commit)
    entries = catalog + local
    if action == "shortlist":
        if not any(entry["id"] == key and "draft_revision" in entry for entry in entries):
            return dict(status="not_found")
        _set_shortlist(db, key, selected)
    shortlisted = _shortlist(db)
    for entry in entries:
        entry["shortlisted"] = "draft_revision" in entry and entry["id"] in shortlisted
    return dict(status="ok", catalog_version=version, catalog=catalog, local=local)
