"""Derive scoped, copy-only references from the existing initiative card ledger."""

from .bundles import fingerprint
from .variants import parents


def archive_candidate(topic, plan, comparison, sealed, proof, checks, changes):
    variant = comparison["variants"][comparison["choice"]]
    if (variant["revision"] != sealed["revision"] or proof.get("revision") != sealed["revision"]
            or proof.get("ready") is not True or comparison["status"] != "valid"):
        raise ValueError("An archived variant requires a matching comparison and proof")
    outcomes = variant["outcomes"]
    targets = [case["id"] for case in plan["cases"] if case["role"] == "target"]
    controls = [case["id"] for case in plan["cases"] if case["role"] != "target"]
    repeats = plan["repeats"]
    quality = sum(result in {"fixed", "still_ok"} for case in targets for result in outcomes[case])
    resilient = sum(result == "still_ok" for case in controls for result in outcomes[case])
    patch = {row["path"]: fingerprint([row["old"], row["new"], row["operation"]]) for row in changes}
    return dict(id=sealed["commit"], topic=topic, revision=sealed["revision"], base=plan["baseline"]["revision"],
                check_suite=plan["id"], paths=sorted(patch), patch=fingerprint(patch),
                checks=dict.fromkeys(checks, True), isolated=True, allowed=True,
                quality=quality / (len(targets) * repeats), cost=variant["cost"]["tokens"],
                resilience=resilient / (len(controls) * repeats) if controls else 0,
                provenance=dict(evaluator=plan["baseline"]["evaluator"], comparison=fingerprint(comparison),
                                review=fingerprint(proof), control_cases=len(controls), repeats=repeats))


def _record(card):
    if (card.get("source") != "initiative" or card.get("state") not in ("review", "deferred", "applied")
            or card.get("redacted")):
        return None
    evidence, bundle, proof, changes = (card.get(key) for key in ("evidence", "bundle", "proof", "changes"))
    if not all(isinstance(part, dict) for part in (evidence, bundle, proof, changes)) or not changes:
        return None
    record = evidence.get("archive_candidate")
    policy = bundle.get("policy")
    if not isinstance(record, dict) or not isinstance(record.get("provenance"), dict) or not isinstance(policy, dict):
        return None
    provenance = record["provenance"]
    # Mutable readiness checks can be erased on a base change. Only the original
    # bound proof is relevant to copying a historically checked reference.
    if (record.get("id") != bundle.get("commit")
            or card.get("paths") != record.get("paths") or policy.get("base") != record.get("base")
            or record.get("revision") != policy.get("initiative") or policy.get("proof") != provenance.get("review")
            or record.get("patch") != fingerprint(changes) or proof.get("ready") is not True
            or proof.get("revision") != record.get("revision") or provenance.get("review") != fingerprint(proof)
            or provenance.get("comparison") != evidence.get("comparison")):
        return None
    return record


def archive_options(topic, cards, *, base, paths, evaluator, excluded, rejected, candidate=None):
    """Use current card state, keeping linked data in the card subject to revocation."""
    scope = sorted(paths)
    if any(path.casefold() == rule.casefold() or path.casefold().startswith(rule.casefold() + "/")
           for path in scope for rule in excluded):
        return []
    records = [row for card in cards if (row := _record(card)) is not None]
    if candidate is not None and not any(row["id"] == candidate["id"] for row in records):
        records.append(candidate)
    eligible = []
    provenance = {}
    for row in records:
        if (not isinstance(row.get("id"), str) or not isinstance(row.get("patch"), str)
                or row.get("paths") != scope or row["id"] == base or row["patch"] in rejected
                or row["provenance"].get("evaluator") != evaluator):
            continue
        data = row["provenance"]
        if (not all(isinstance(data.get(key), str) and data[key] for key in ("comparison", "review"))
                or type(data.get("control_cases")) is not int or data["control_cases"] < 1
                or type(data.get("repeats")) is not int or data["repeats"] < 2):
            continue
        eligible.append(row)
        provenance[row["id"]] = {key: data[key] for key in ("evaluator", "comparison", "review", "control_cases", "repeats")}
    return [{**row, "provenance": provenance[row["id"]]} for row in parents(topic, eligible)]
