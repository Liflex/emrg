"""Classify an initiative and freeze its controller-verified evidence."""

from collections import Counter
from copy import deepcopy
from datetime import date
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
from types import MappingProxyType
from urllib.parse import urlsplit


SEARCH_TEMPLATES = MappingProxyType({
    "memory": "agent memory retention summarization controlled evaluation",
    "personality": "conversational agent personalization behavioral evaluation",
    "capability": "software agent tooling controlled evaluation ablation",
    "developer": "software agent self improvement matched budget held out evaluation",
})

_GOAL_TEXT = (
    "task", "mechanism", "effect", "alternative", "error_cost", "falsifier", "held_out",
)
_SOURCE_TEXT = (
    "id", "work", "version", "date", "url", "section", "task", "baseline", "sample",
    "metric", "budget", "result", "limitations", "refutations",
)
_RESEARCH_EFFECT = re.compile(
    r"\b(?:new[ _-]+capability|memory|persona(?:lity)?|personali[sz]\w*|chat[ _-]+inject\w*|reflection|compaction|"
    r"self[ _-]?(?:improvement|evaluation|evolution|review)|evaluat(?:ion|or)|"
    r"памят\w*|личност\w*|нов\w* способност\w*|самооцен\w*|саморазвит\w*)\b",
    re.IGNORECASE,
)
_RESEARCH_PATH = re.compile(
    r"(?:^|[/_.-])(?:memory|persona(?:lity)?|reflection|compaction|evolution|initiative|"
    r"precedents|council|challenge|trials|variants|evaluation|evaluator|prompts?|"
    r"agents?|instructions?|skill)(?:[/_.-]|$)|^emrg/server/.*\.md$",
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _strings(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def _fingerprint(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode("ascii")).hexdigest()


def _path(path):
    if not _text(path):
        return ""
    path = path.replace("\\", "/").casefold()
    if ":" in path or "\0" in path or any(not part or part.endswith((".", " ")) for part in path.split("/")):
        return ""
    return path


def _changes_valid(changes):
    return isinstance(changes, list) and all(
        isinstance(change, dict) and _path(change.get("path"))
        and isinstance(change.get("old"), str) and isinstance(change.get("new"), str)
        for change in changes
    ) and len({_path(change["path"]) for change in changes}) == len(changes)


def _block_headers(lines):
    headers = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            yield ()
            continue
        expanded = line.expandtabs()
        indent = len(expanded) - len(expanded.lstrip())
        while headers and headers[-1][0] >= indent:
            headers.pop()
        yield tuple(header for _, header in headers)
        if text.endswith(":"):
            headers.append((indent, text))


def _touches_lines(change, pattern):
    before, after = (change[key].splitlines() for key in ("old", "new"))
    if before == after:
        return False

    def sensitive(line):
        return pattern.search(_CAMEL_BOUNDARY.sub(" ", line.replace("_", " "))) is not None

    python = _path(change["path"]).endswith(".py")
    old_headers, new_headers = (list(_block_headers(lines)) if python else [()] * len(lines)
                                for lines in (before, after))
    removed, added = {}, {}
    anchors = 0
    for operation, first, last, start, end in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if operation == "equal":
            for old, new in zip(range(first, last), range(start, end), strict=True):
                if sensitive(before[old]):
                    if old_headers[old] != new_headers[new]:
                        return True
                    anchors += 1
            continue
        for edits, lines in ((removed, before[first:last]), (added, after[start:end])):
            for line in lines:
                if sensitive(line):
                    return True
                if line.strip():
                    edits.setdefault(line.strip(), Counter())[anchors] += 1
    # A diff may represent a reorder by retaining the sensitive call and moving
    # its guard. Detect a relocated line crossing any retained sensitive line.
    return any((removed[line] - added[line]) and (added[line] - removed[line])
               for line in removed.keys() & added.keys())


def _research_change(change):
    if _RESEARCH_PATH.search(_path(change["path"])):
        return True
    return _touches_lines(change, _RESEARCH_EFFECT)


def classify(goal: dict, changes: list[dict]) -> str:
    """Classify against expected behavior and the actual cumulative changes."""
    if not isinstance(goal, dict) or not _changes_valid(changes):
        return "research"
    kind = goal.get("kind")
    if kind == "diagnostic" and not changes:
        return kind
    effect = goal.get("effect")
    if kind not in ("defect", "improvement") or not _text(effect):
        return "research"
    affects, paths = goal.get("affects", []), goal.get("paths")
    if (not _strings(affects) or any(area != "solver" for area in affects)
            or _RESEARCH_EFFECT.search(effect.replace("_", " "))):
        return "research"
    if paths is not None:
        if not _strings(paths) or any(not _path(path) for path in paths):
            return "research"
        allowed = {_path(path) for path in paths}
        if any(_path(change["path"]) not in allowed for change in changes):
            return "research"
    if any(_research_change(change) or (not change["old"] and change["new"]) for change in changes):
        return "research"
    return kind


def trusted_search(template, *, enabled=False, approved_templates=(), fetch=None):
    """Pass an approved, fixed public query to the trusted fetch adapter."""
    if (enabled is not True or not isinstance(template, str)
            or not isinstance(approved_templates, (list, tuple, set, frozenset))
            or template not in approved_templates or template not in SEARCH_TEMPLATES
            or not callable(fetch)):
        return []
    return fetch(SEARCH_TEMPLATES[template])


def _validate_goal(goal):
    if not isinstance(goal, dict) or goal.get("kind") not in ("defect", "improvement", "capability"):
        raise ValueError("Invalid hypothesis kind")
    fields = _GOAL_TEXT + (("interference", "disable") if goal["kind"] == "capability" else ())
    if not all(_text(goal.get(field)) for field in fields):
        raise ValueError("Hypothesis fields are incomplete")
    affects = goal.get("affects")
    if (not _strings(affects) or not affects
            or any(area not in ("solver", "experience", "developer") for area in affects)
            or not _strings(goal.get("limitations")) or not goal["limitations"]
            or not _strings(goal.get("permissions"))):
        raise ValueError("Hypothesis scope is incomplete")
    trial = goal.get("trial")
    if (not isinstance(trial, dict) or trial.get("scope") != "copy" or not _text(trial.get("metric"))
            or type(trial.get("max_attempts")) is not int or not 1 <= trial["max_attempts"] <= 2):
        raise ValueError("Hypothesis requires a bounded trial in a copy")


def _source(record):
    if (not isinstance(record, dict) or record.get("verified") is not True
            or type(record.get("primary")) is not bool
            or record.get("kind") not in ("mechanism", "replication", "boundary", "counterexample")
            or not all(_text(record.get(field)) for field in _SOURCE_TEXT)
            or not _strings(record.get("authors")) or not record["authors"]
            or not _strings(record.get("groups")) or not record["groups"]):
        return None
    try:
        date.fromisoformat(record["date"])
        url = urlsplit(record["url"])
        if url.scheme != "https" or not url.hostname or url.username is not None:
            return None
    except ValueError:
        return None
    fields = (*_SOURCE_TEXT, "authors", "groups", "verified", "primary", "kind")
    return {field: deepcopy(record[field]) for field in fields}


def _normalized(value):
    return " ".join(value.casefold().split())


def _publication(record):
    url = urlsplit(record["url"])
    return (url.netloc.lower(), url.path.rstrip("/"))


def _groups(records):
    components = []
    for row in records:
        identity = {("work", _normalized(row["work"])), ("url", _publication(row))}
        identity.update(("group", _normalized(group)) for group in row["groups"])
        identity.update(("author", _normalized(author)) for author in row["authors"])
        ids = {row["id"]}
        disjoint = []
        for keys, previous in components:
            if identity & keys:
                identity.update(keys)
                ids.update(previous)
            else:
                disjoint.append((keys, previous))
        components = [*disjoint, (identity, ids)]
    return sorted(sorted(ids) for _, ids in components)


def _evidence_pairs(records, groups):
    group_for = {identifier: index for index, group in enumerate(groups) for identifier in group}
    mechanisms = [row for row in records if row["kind"] == "mechanism"]
    supporting = [row for row in records if row["kind"] in ("replication", "boundary")]
    return [[mechanism["id"], support["id"]] for mechanism in mechanisms for support in supporting
            if _normalized(mechanism["work"]) != _normalized(support["work"])
            and _publication(mechanism) != _publication(support)
            and (support["kind"] == "boundary" or group_for[mechanism["id"]] != group_for[support["id"]])]


def freeze_sources(goal: dict, records: list[dict]) -> dict:
    """Seal checked, structured evidence. Unverified records give no support."""
    _validate_goal(goal)
    if not isinstance(records, list):
        raise ValueError("Evidence must be a list of records")
    checked = [row for record in records if (row := _source(record)) is not None]
    checked.sort(key=lambda row: row["id"])
    if len({row["id"] for row in checked}) != len(checked):
        raise ValueError("Duplicate evidence identifier")
    primary = [row for row in checked if row["primary"]]
    groups = _groups(primary)
    pairs = _evidence_pairs(primary, groups)
    packet = {
        "goal": deepcopy(goal), "records": checked, "groups": groups, "evidence_pairs": pairs,
        "independent_groups": len(groups), "unverified": len(records) - len(checked), "sufficient": bool(pairs),
    }
    return {**packet, "fingerprint": _fingerprint(packet)}


def _packet_valid(packet):
    if not isinstance(packet, dict):
        return False
    try:
        omitted = packet["unverified"]
        if type(omitted) is not int or omitted < 0:
            return False
        expected = freeze_sources(packet["goal"], packet["records"])
        expected.pop("fingerprint")
        expected["unverified"] = omitted
        return packet == {**expected, "fingerprint": _fingerprint(expected)}
    except (KeyError, TypeError, ValueError):
        return False
