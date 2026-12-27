from copy import deepcopy

import pytest

from emrg.fork.precedents import SEARCH_TEMPLATES, classify, freeze_sources, trusted_search


def hypothesis():
    return {
        "kind": "capability", "affects": ["solver"], "task": "Find declared graph edges",
        "mechanism": "Match by declared edges", "effect": "Fewer manual lookups",
        "alternative": "Manual lookup", "error_cost": "False match", "falsifier": "A decoy matches",
        "held_out": "An unseen graph with a decoy", "interference": "Ambiguous manifests",
        "disable": "Return to manual lookup", "limitations": ["synthetic fixtures"],
        "permissions": ["read permitted fixtures"],
        "trial": {"scope": "copy", "metric": "correct edges", "max_attempts": 2},
    }


def evidence(identifier, work, group, kind="mechanism", **overrides):
    return {
        "id": identifier, "work": work, "groups": [group], "kind": kind,
        "verified": True, "primary": True, "authors": [f"Author {group}"],
        "version": "v1", "date": "2025-01-02", "url": f"https://example.org/{identifier}",
        "section": "§3", "task": "Retrieve edges", "baseline": "Manual retrieval",
        "sample": "40 synthetic graphs", "metric": "False matches", "budget": "40 lookups",
        "result": "4 false matches versus 12", "limitations": "Single graph format",
        "refutations": "Checked name collisions", **overrides,
    }


def test_effect_not_label():
    goal = dict(hypothesis(), kind="improvement", effect="Optimization")
    changes = [{"path": "emrg/memory.py", "old": "save(summary)", "new": "save(history)"}]
    assert classify(goal, changes) == "research"
    summaries = [evidence(f"summary-{i}", "work-a", f"blog-{i}", primary=False) for i in range(3)]
    packet = freeze_sources(goal, [
        evidence("p1", "work-a", "group-a"), *summaries,
        evidence("unknown", "work-b", "group-b", verified=False),
    ])
    assert (packet["independent_groups"], packet["unverified"]) == (1, 1)
    assert not packet["sufficient"]


def test_freeze_is_detached_and_seals_hypothesis_and_verified_primary_records():
    goal = hypothesis()
    records = [evidence("p1", "work-a", "group-a"), evidence("p2", "work-b", "group-b", "boundary")]
    packet = freeze_sources(goal, records)
    assert packet["sufficient"] and packet["independent_groups"] == 2
    assert packet == freeze_sources(goal, records[::-1])
    records[0]["result"] = "Changed"
    goal["trial"]["metric"] = "Different metric"
    assert packet["goal"]["trial"]["metric"] == "correct edges"
    assert packet["records"][0]["result"] == "4 false matches versus 12"
    assert freeze_sources(goal, records)["fingerprint"] != packet["fingerprint"]
    with pytest.raises(ValueError):
        freeze_sources(dict(hypothesis(), disable=""), records)


def test_merge_work_and_author_overlap_transitively():
    rows = [evidence("p1", "a", "one"), evidence("p2", "a", "two", "boundary"),
            evidence("p3", "c", "three", "replication", authors=["AUTHOR TWO"])]
    packet = freeze_sources(hypothesis(), rows)
    assert packet["independent_groups"] == 1 and not packet["sufficient"]
    assert freeze_sources(hypothesis(), [rows[0], evidence("p2", "b", "one", "boundary")])["sufficient"]


def test_bad_provenance_never_counts_and_extra_metadata_is_dropped():
    good = evidence("p1", "a", "one", extra="raw downloaded content")
    bad = [evidence("p2", "b", "two", "boundary", url="https://me:password@example.org/b"),
           evidence("p3", "c", "three", "boundary", verified="true"),
           evidence("p4", "d", "four", "boundary", refutations="")]
    packet = freeze_sources(hypothesis(), [good, *bad])
    assert packet["unverified"] == 3 and not packet["sufficient"]
    assert len(packet["records"]) == 1 and "extra" not in packet["records"][0]
    with pytest.raises(ValueError):
        freeze_sources(hypothesis(), [good, deepcopy(good)])


def test_only_opted_in_fixed_public_query_is_sent():
    sent = []

    def fetch(query):
        sent.append(query)
        return [{"url": "https://example.org/study"}]

    assert trusted_search("memory", fetch=fetch) == []
    assert trusted_search("memory", enabled=True, fetch=fetch) == []
    assert trusted_search("private-file.py", enabled=True, approved_templates=["private-file.py"], fetch=fetch) == []
    assert sent == []
    assert trusted_search("memory", enabled=True, approved_templates=["memory"], fetch=fetch)
    assert sent == [SEARCH_TEMPLATES["memory"]]


def test_edits_are_classified_again_after_bounded_defect_expands():
    goal = {"kind": "defect", "effect": "Restore an existing record", "paths": ["emrg/fork/notes.py"]}
    change = {"path": "emrg/fork/notes.py", "old": "return []\n", "new": "return restore()\n"}
    assert classify(goal, [change]) == "defect"
    assert classify(goal, [change, dict(change, path="emrg/fork/other.py")]) == "research"
    assert classify(goal, [dict(change, path="emrg/server/prompts/memory_compaction.j2")]) == "research"
    assert classify(goal, [dict(change, new="memory_policy = 'keep_everything'\n")]) == "research"
    assert classify({"kind": "diagnostic"}, []) == "diagnostic"
    assert classify({"kind": "diagnostic"}, [change]) == "research"
    assert classify({"kind": "deferred", "owner_approval": True}, [change]) == "research"


def test_ordered_memory_changes_include_guards_and_repeated_calls():
    goal = {"kind": "defect", "effect": "Restore an existing record", "paths": ["emrg/fork/notes.py"]}
    read = "    update_memory()\n"
    guard = "    if not permitted:\n        return\n"
    check = "    validate_record()\n"
    source = "def recover():\n"
    edits = (
        (guard + read, read + guard),
        (guard + read + check + "    return record\n", read + check + "    return record\n" + guard),
        (guard + read, guard + read + read),
        ("    if permitted:\n    " + read, "    if permitted:\n    " + check + read),
        ("    if permitted:\n    " + read, "    if other_condition:\n    " + read),
    )
    for old, new in edits:
        assert classify(goal, [dict(path=goal["paths"][0], old=source + old, new=source + new)]) == "research"
    unrelated = dict(path=goal["paths"][0], old=source + guard + read + check,
                     new=source + guard + read + "    validate_schema()\n")
    assert classify(goal, [unrelated]) == "defect"
