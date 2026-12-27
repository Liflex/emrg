"""Run the frozen, blind pre-edit research protocol."""

from copy import deepcopy
import re

from .precedents import _fingerprint, _packet_valid, _text
from .routes import Route


_WAITING = "Ожидает исследования"
_INSUFFICIENT = "Недостаточно данных"
_REJECTED = "Направление отклонено"
_SUPPORTED = "Обоснован эксперимент"
_PROTOCOL = "council-v2"
_REPORT_IDS = ("r1", "r2", "r3")
_REVIEW_IDS = tuple(f"{a}>{b}" for a in _REPORT_IDS for b in _REPORT_IDS if a != b)
_BLOCKING = frozenset({"evidence", "privacy", "isolation", "testability"})
_FACT_FIELDS = frozenset({"task", "baseline", "sample", "metric", "budget", "result", "limitations"})
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*(?:/[A-Za-z0-9][A-Za-z0-9._:-]*)*")
_UNRESOLVED_MODELS = frozenset({"auto", "default", "latest", "model", "unknown", "unspecified"})


def canonical_model(value):
    """Normalize returned model IDs without counting namespace or latest aliases as distinct."""
    if not isinstance(value, str) or len(value) > 160 or not _MODEL_ID.fullmatch(value):
        return ""
    identifier = re.sub(r"[:-]latest$", "", value.rsplit("/", 1)[-1].casefold())
    return "" if identifier in _UNRESOLVED_MODELS else identifier


def _identity(route, model_ids):
    if not isinstance(route, Route) or not _text(route.provider) or not _text(route.model):
        return ""
    aliases = model_ids.get(route.provider, {})
    if not isinstance(aliases, dict):
        return ""
    value = aliases.get(route.model, route.model.rsplit("/", 1)[-1])
    if not _text(value):
        return ""
    value = value.strip().casefold()
    return canonical_model(value) or re.sub(r"[:-]latest$", "", value)


def _select(routes, model_ids, count):
    if not isinstance(model_ids, dict) or not isinstance(routes, (list, tuple)) or len(routes) != count:
        return []
    identified = [(_identity(route, model_ids), route) for route in routes]
    if any(not model for model, _ in identified) or len({model for model, _ in identified}) != count:
        return []
    return sorted(identified, key=lambda row: row[0])


def _provenance(identifier, route):
    return {"identity": identifier, "provider": route.provider, "model": route.model,
            "kind": route.kind, "effort": route.effort}


def _route_binding(routes):
    # Store only a digest of routing settings in local progress. Reviewer payloads
    # and final reports carry neither transport addresses nor account identifiers.
    return [_fingerprint([model, vars(route)]) for model, route in routes]


def _objections(value, kinds):
    if not isinstance(value, list):
        return None
    cleaned = []
    for row in value:
        if (not isinstance(row, dict) or not _text(row.get("kind"))
                or row["kind"] not in kinds or not _text(row.get("reason"))):
            return None
        item = {"kind": row["kind"], "reason": row["reason"].strip()}
        for key in ("prediction", "source"):
            if key in row:
                if not _text(row[key]):
                    return None
                item[key] = row[key].strip()
        cleaned.append(item)
    return cleaned


def _report(value):
    required = ("alternative", "transfer", "falsifier")
    citations = ("mechanism_source", "corroborating_source")
    if (not isinstance(value, dict) or not isinstance(value.get("prediction", ""), str)
            or not all(_text(value.get(field)) for field in required)
            or not all(isinstance(value.get(field), str) for field in citations)):
        return None
    fields = (*required, *citations)
    details = _review({"assessment": value["transfer"], "objections": value.get("objections"),
                       "facts": value.get("facts", [])})
    if details is None:
        return None
    details.pop("assessment")
    return {**{field: value[field].strip() for field in fields},
            "prediction": value.get("prediction", "").strip(), **details}


def _review(value):
    if not isinstance(value, dict) or not _text(value.get("assessment")):
        return None
    objections = _objections(value.get("objections"), _BLOCKING | {"transfer", "direction"})
    facts = value.get("facts", [])
    if objections is None or not isinstance(facts, list):
        return None
    cleaned_facts = []
    for fact in facts:
        if (not isinstance(fact, dict) or not _text(fact.get("source"))
                or not _text(fact.get("field")) or fact["field"] not in _FACT_FIELDS
                or not _text(fact.get("value"))):
            return None
        cleaned_facts.append({field: fact[field].strip() for field in ("source", "field", "value")})
    return {"assessment": value["assessment"].strip(), "objections": objections, "facts": cleaned_facts}


def _entries_valid(reports, reviews, report_ids, review_ids, review_parser):
    for entries, ids, parser in ((reports, report_ids, _report), (reviews, review_ids, review_parser)):
        if (not isinstance(entries, dict) or set(entries) != set(ids[:len(entries)])
                or any(not isinstance(entry, dict) or parser(entry) != entry for entry in entries.values())):
            return False
    return not reviews or len(reports) == len(report_ids)


def _sealed(state):
    return {**state, "fingerprint": _fingerprint(state)}


def _resume(progress, binding, report_ids, review_ids, review_parser):
    if progress is None or progress == {}:
        return {"binding": binding, "reports": {}, "reviews": {}}
    if not isinstance(progress, dict) or progress.get("binding") != binding:
        return None
    reports, reviews = progress.get("reports"), progress.get("reviews")
    if not _entries_valid(reports, reviews, report_ids, review_ids, review_parser):
        return None
    state = {"binding": binding, "reports": reports, "reviews": reviews}
    if _sealed(state) != progress:
        return None
    return deepcopy(state)


async def _request(context, state, phase, key, selected, role, payload, parser):
    if key in state[phase]:
        return ""
    ask = context.get("ask")
    checkpoint = context.get("checkpoint")
    if not callable(ask) or (checkpoint is not None and not callable(checkpoint)):
        return "callbacks_unavailable"
    try:
        response = await ask(selected, role, deepcopy(payload))
    except Exception as error:
        return f"{role}:{key}:unavailable:{type(error).__name__}"
    if response is None:
        return f"{role}:{key}:no_response"
    clean = parser(response)
    if clean is None:
        return f"{role}:{key}:invalid_response"
    if checkpoint is not None:
        saved = deepcopy(state)
        saved[phase][key] = deepcopy(clean)
        try:
            if checkpoint(_sealed(saved)) is False:
                return f"{role}:{key}:checkpoint_rejected"
        except Exception as error:
            return f"{role}:{key}:checkpoint_failed:{type(error).__name__}"
    state[phase][key] = clean
    return ""


def _outcome(status, reason, *, scope=None, revisit=None, **details):
    return {"status": status, "reason": reason, "scope": scope, "revisit": revisit or reason, **details}


def _assess(packet, reports, reviews):
    entries = {**reports, **reviews}
    dissent = [{"entry": key, **objection} for key in sorted(entries) for objection in entries[key]["objections"]]
    sources = {row["id"]: row for row in packet["records"] if row["primary"]}
    confirmed, excluded = [], []
    for key in sorted(entries):
        for fact in entries[key]["facts"]:
            verified = sources.get(fact["source"], {}).get(fact["field"]) == fact["value"]
            (confirmed if verified else excluded).append({"entry": key, **fact})
    details = {"dissent": dissent, "confirmed_facts": confirmed, "excluded_facts": excluded, "predictions": []}
    kinds = {objection["kind"] for objection in dissent}
    if kinds & _BLOCKING:
        return _outcome(_INSUFFICIENT, "unresolved_mandatory_objection", **details)
    if "direction" in kinds:
        return _outcome(_REJECTED, "direction_objection", **details)
    counters = {row["id"] for row in sources.values() if row["kind"] == "counterexample"}
    if counters - {objection.get("source") for objection in dissent}:
        return _outcome(_INSUFFICIENT, "counterexamples_unaddressed", **details)
    eligible_pairs = packet["evidence_pairs"]
    pairs = [[report["mechanism_source"], report["corroborating_source"]] for report in reports.values()]
    if not any(pair in eligible_pairs for pair in pairs) or any(
        any(pair) and pair not in eligible_pairs for pair in pairs
    ):
        return _outcome(_INSUFFICIENT, "unverified_research_basis", **details)
    if "transfer" not in kinds:
        return _outcome(_SUPPORTED, "verified_protocol", scope="sandbox_trial",
                        revisit="hypothesis_evidence_or_trial_changed", **details)
    positive = {row["prediction"] for row in reports.values() if [
        row["mechanism_source"], row["corroborating_source"],
    ] in eligible_pairs} - {""}
    negative = {objection.get("prediction", "") for objection in dissent}
    if not positive or "" in negative or {item.casefold() for item in negative} & {
        item.casefold() for item in positive
    }:
        return _outcome(_INSUFFICIENT, "no_discriminating_predictions", **details)
    details["predictions"] = sorted(positive) + sorted(negative)
    details["trial"] = {**packet["goal"]["trial"], "for_transfer": sorted(positive),
                        "against_transfer": sorted(negative), "falsifier": packet["goal"]["falsifier"]}
    return _outcome(_SUPPORTED, "transfer_only_dispute", scope="discriminating_trial",
                    revisit="hypothesis_evidence_or_trial_changed", **details)


async def deliberate(job: dict, packet: dict, routes: list[Route]) -> dict:
    """Gather three reports and the six directed blind reviews before deciding."""
    if not _packet_valid(packet) or not packet["sufficient"]:
        return _outcome(_WAITING, "verified_source_basis_missing")
    packet = deepcopy(packet)
    selected = _select(routes, job.get("model_ids", {}), len(_REPORT_IDS))
    if not selected:
        return _outcome(_WAITING, "distinct_research_models_required")
    verified_identity = job.get("verified_identity")
    if not callable(verified_identity):
        return _outcome(_WAITING, "model_identity_unverified")
    participants = {key: _provenance(*row) for key, row in zip(_REPORT_IDS, selected)}
    binding = _fingerprint([_PROTOCOL, job.get("id"), packet["fingerprint"], _route_binding(selected)])
    state = _resume(job.get("progress"), binding, _REPORT_IDS, _REVIEW_IDS, _review)
    if state is None:
        return _outcome(_WAITING, "checkpoint_mismatch")
    route_for = {key: row[1] for key, row in zip(_REPORT_IDS, selected)}
    identities = set()
    for key in _REPORT_IDS:
        reason = await _request(job, state, "reports", key, route_for[key], "research", {"packet": packet}, _report)
        if reason:
            return _outcome(_WAITING, reason)
        identity = canonical_model(verified_identity(route_for[key]))
        if not identity:
            return _outcome(_WAITING, "model_identity_unverified")
        if identity in identities:
            return _outcome(_WAITING, "distinct_research_models_required")
        identities.add(identity)
        participants[key]["identity"] = identity
    for pair in _REVIEW_IDS:
        reviewer, target = pair.split(">")
        payload = {"packet": packet, "target": target, "report": state["reports"][target]}
        reason = await _request(job, state, "reviews", pair, route_for[reviewer], "cross_review", payload, _review)
        if reason:
            return _outcome(_WAITING, reason)
        if canonical_model(verified_identity(route_for[reviewer])) != participants[reviewer]["identity"]:
            return _outcome(_WAITING, "model_identity_changed")
    return _sealed({**_assess(packet, state["reports"], state["reviews"]), "protocol": _PROTOCOL,
                    "packet_fingerprint": packet["fingerprint"], "goal_fingerprint": _fingerprint(packet["goal"]),
                    "reports": state["reports"], "reviews": state["reviews"], "participants": participants})


def permits(verdict: dict, goal: dict, packet: dict) -> bool:
    """Accept only a complete favorable verdict for exactly this frozen hypothesis."""
    if not isinstance(verdict, dict) or not _packet_valid(packet) or not packet["sufficient"]:
        return False
    try:
        if (verdict.get("protocol") != _PROTOCOL
                or verdict != _sealed({key: value for key, value in verdict.items() if key != "fingerprint"})
                or verdict["packet_fingerprint"] != packet["fingerprint"]
                or _fingerprint(goal) != verdict["goal_fingerprint"]
                or _fingerprint(packet["goal"]) != verdict["goal_fingerprint"]):
            return False
        reports, reviews, participants = (verdict[part] for part in ("reports", "reviews", "participants"))
        if (not _entries_valid(reports, reviews, _REPORT_IDS, _REVIEW_IDS, _review)
                or len(reviews) != len(_REVIEW_IDS) or set(participants) != set(_REPORT_IDS)):
            return False
        identities = [row["identity"] for row in participants.values()]
        if (not all(identity and canonical_model(identity) == identity for identity in identities)
                or len(set(identities)) != len(_REPORT_IDS)):
            return False
        expected = _assess(packet, reports, reviews)
        return expected["status"] == _SUPPORTED and all(verdict.get(key) == value for key, value in expected.items())
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
