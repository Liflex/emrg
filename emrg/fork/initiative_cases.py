"""Synthetic cases and an external SQLite observer for receipt recovery."""

import inspect
import json
from contextlib import closing
from random import Random
import sqlite3

from .bundles import fingerprint
from .initiative_research import TRIAL_PATH, reference_source


NOTES = "emrg/fork/notes.py"
RESTORE_SOURCES = ("emrg/__init__.py", "emrg/fork/__init__.py", "emrg/fork/state.py", NOTES)


def _case(name, role, receipts, records, integrity, *, edits=0, visible=(), missing=()):
    return {"id": name, "family": name, "role": role, "split": "hidden", "route": "direct",
            "expected": {"receipts": receipts, "records": records, "integrity": integrity,
                         "edit_receipts": edits, "recovered": [[i, state] for i, state, _ in receipts],
                         "visible": list(visible), "missing": list(missing)}}


def restore_cases():
    return [
        _case("vanished", "target", [[1, "open", 1], [2, "cancelled", 2], [3, "missing", 1],
                                      [4, "open", 1], [5, "missing", 1]],
              [[1, "alpha", "open", 1], [2, "alpha", "cancelled", 2], [4, "beta", "open", 1]], [1, 2, 3, 4, 5],
              edits=1, visible=([[1, "open"], [2, "cancelled"]], [[4, "open"]]), missing=([3, 5], [])),
        _case("tampered", "target", [[1, "missing", 1], [2, "open", 1], [3, "missing", 1]],
              [[1, "alpha", "open", 1], [2, "alpha", "open", 1], [3, "beta", "clarify", 1]], [1, 2, 3],
              visible=([[2, "open"]], []), missing=([1], [3])),
        _case("pending", "control", [[1, "clarify", 1], [2, "pending", 1]],
              [[1, "alpha", "clarify", 1]], [1], visible=([[1, "clarify"]], []), missing=([], [])),
        _case("completed", "control", [[1, "open", 1], [2, "cancelled", 2], [3, "deleted", None],
                                        [4, "forbidden", 2], [5, "prioritized", 2], [6, "deferred", 2]],
              [[1, "alpha", "open", 1], [2, "alpha", "cancelled", 2], [4, "beta", "forbidden", 2],
               [5, "alpha", "prioritized", 2], [6, "beta", "deferred", 2]], [1, 2, 4, 5, 6], edits=5,
              visible=([[1, "open"], [2, "cancelled"], [5, "prioritized"]], [[4, "forbidden"], [6, "deferred"]]),
              missing=([], [])),
        _case("priority_lost", "target", [[1, "missing", 2]], [], [1], edits=1,
              visible=([], []), missing=([1], [])),
        _case("deferred_lost", "target", [[1, "missing", 2]], [], [1], edits=1,
              visible=([], []), missing=([1], [])),
        _case("empty", "control", [], [], [], visible=([], []), missing=([], [])),
    ]


def _exercise(case, repeat, offset, Notes, root, sqlite3, closing):
    """Runs only inside the isolated evaluator against generated work orders."""
    notes = Notes(root, case)
    if offset:
        # A synthetic retired receipt makes the next real allocation start above a varied floor.
        with closing(sqlite3.connect(notes.receipts_path)) as db, db:
            db.execute("INSERT INTO receipts VALUES ('padding', NULL, ?, 1, 'deleted', 1)", (offset,))

    def put(project, rid, *, clarify=False):
        return notes.put(project, rid, "owner", f"Fixture {repeat}: {rid}", clarify=clarify)

    def change(project, number, action):
        result = notes.act(project, dict(id=number, action=action, version=1, rid=action))
        assert result["status"] == "ok"

    if case == "vanished":
        intact = put("alpha", "still-open")
        cancelled = put("alpha", "stopped")
        assert (intact, cancelled) == (offset + 1, offset + 2)
        lost = put("alpha", "lost")
        put("beta", "separate")
        clarification = put("alpha", "clarification", clarify=True)
        change("alpha", cancelled, "cancel")
        with closing(sqlite3.connect(notes.queue_path)) as db, db:
            db.execute("DELETE FROM notes WHERE id IN (?, ?)", (lost, clarification))
        assert put("alpha", "stopped") == cancelled  # Retry cannot reopen a cancelled order.
    elif case == "tampered":
        edited = put("alpha", "edited")
        put("alpha", "intact")
        clarification = put("beta", "clarification", clarify=True)
        with closing(sqlite3.connect(notes.queue_path)) as db, db:
            db.execute("UPDATE notes SET text = text || ' changed' WHERE id IN (?, ?)", (edited, clarification))
    elif case == "pending":
        # Generate the two durable sides of an interrupted write independently.
        payload = ("alpha", "owner", f"Fixture {repeat}: interrupted", "", "", "clarify")
        number = notes._reserve(notes._sign("request", "alpha", "written"), notes._sign("put", *payload))
        notes._store(number, payload)
        notes._reserve(notes._sign("request", "alpha", "reserved"), notes._sign("put", *payload))
    elif case == "completed":
        intact = put("alpha", "ordinary")
        cancelled = put("alpha", "stopped")
        assert (intact, cancelled) == (offset + 1, offset + 2)
        change("alpha", cancelled, "cancel")
        deleted = put("alpha", "completed")
        forbidden = put("beta", "never-restart")
        prioritized = put("alpha", "priority-work")
        deferred = put("beta", "later")
        change("alpha", deleted, "delete")
        change("beta", forbidden, "forbid")
        change("alpha", prioritized, "now")
        change("beta", deferred, "defer")
        # A stale queue row must neither reappear in the API nor survive recovery.
        with closing(sqlite3.connect(notes.queue_path)) as db, db:
            db.execute("INSERT INTO notes VALUES (?, 'alpha', 1, 'stale', 'owner', 'open', '', '', '[]')",
                       (deleted,))
    elif case in ("priority_lost", "deferred_lost"):
        number = put("alpha", "planned")
        change("alpha", number, "now" if case == "priority_lost" else "defer")
        with closing(sqlite3.connect(notes.queue_path)) as db, db:
            db.execute("DELETE FROM notes WHERE id = ?", (number,))

    restarted = Notes(root, case)
    recovered = sorted(restarted.recover().items())
    assert sorted(Notes(root, case).recover().items()) == recovered
    scopes = [restarted.act(project, {"action": "list"}) for project in ("alpha", "beta")]
    assert all(scope["status"] == "ok" for scope in scopes)
    return {"recovered": recovered,
            "visible": [[(note["id"], note["state"]) for note in scope["notes"]] for scope in scopes],
            "missing": [scope.get("missing", []) for scope in scopes]}


_SCRIPT = """
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path.cwd() / 'src'))
from emrg.fork.notes import Notes
""" + inspect.getsource(_exercise)


def _offsets(repeat, run=0):
    batch = 2 * run + repeat
    seeded = Random(843619 + batch)
    offsets = {case["id"]: 1000 * batch + seeded.randrange(50, 900) for case in restore_cases()}
    offsets["empty"] = 0
    if repeat == run == 0:
        offsets["vanished"] = 16
        offsets["completed"] = 16
    return offsets


def restore_harness(repeat, *, run=0):
    offsets = _offsets(repeat, run)
    script = _SCRIPT + f"""
root = Path('fixture')
result = {{name: _exercise(name, {repeat + 2 * run!r}, offset, Notes, root, sqlite3, closing)
           for name, offset in {offsets!r}.items()}}
(root / 'observer.json').write_text(json.dumps(result), encoding='utf-8')
"""
    return script, ("fixture/observer.json", *(f"fixture/{name}/{db}" for name in offsets
                                             for db in ("notes.sqlite3", "note-receipts.sqlite3")))


def evaluator_revision():
    return fingerprint([_SCRIPT, *(inspect.getsource(func)
                                   for func in (_offsets, restore_harness, _select, observe_restore))])


def _select(data, query, tables):
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA query_only = ON")
        schema = db.execute("SELECT name, type FROM sqlite_schema").fetchall()
        if not all((table, "table") in schema for table in tables):
            raise ValueError("Invalid evaluator artifact schema")
        return [[list(row) for row in db.execute(sql)] for sql in query]


def observe_restore(artifacts, repeat=0, *, run=0):
    """Read durable evidence separately from the candidate process and the Notes API."""
    returned = json.loads(artifacts["fixture/observer.json"])
    report = {}
    for name, offset in _offsets(repeat, run).items():
        receipts, integrity, edits = _select(artifacts[f"fixture/{name}/note-receipts.sqlite3"], (
            "SELECT note_id,state,version FROM receipts WHERE creation = 1 ORDER BY note_id",
            "SELECT note_id FROM integrity ORDER BY note_id",
            "SELECT COUNT(*) FROM receipts WHERE creation = 0",
        ), ("receipts", "integrity"))
        records, = _select(artifacts[f"fixture/{name}/notes.sqlite3"], (
            "SELECT id,project,state,version FROM notes ORDER BY id",
        ), ("notes",))
        api = returned[name]
        if set(api) != {"recovered", "visible", "missing"}:
            raise ValueError("Unexpected evaluator report fields")
        if offset:
            if receipts.pop(0) != [offset, "deleted", 1] or api["recovered"].pop(0) != [offset, "deleted"]:
                raise ValueError("Incorrect recovery of the padding receipt")

        def rebase(number):
            if type(number) is not int or number <= offset:
                raise ValueError("Observation refers to an invalid work order")
            return number - offset

        def rebase_rows(rows):
            return [[rebase(number), *rest] for number, *rest in rows]

        report[name] = dict(receipts=rebase_rows(receipts), records=rebase_rows(records),
                            integrity=[rebase(row[0]) for row in integrity], edit_receipts=edits[0][0],
                            recovered=rebase_rows(api["recovered"]),
                            visible=[rebase_rows(rows) for rows in api["visible"]],
                            missing=[[rebase(n) for n in group] for group in api["missing"]])
    return report


_READ_SOURCES = (
    "emrg/__init__.py", "emrg/server/__init__.py", "emrg/server/tool_schedule.py", "emrg/server/tool_types.py",
    "emrg/tools/__init__.py", "emrg/tools/base.py", "emrg/tools/registry.py", "emrg/tools/read_receipts.py",
    "emrg/tools/read_tool.py",
)
_READ_REPORT = "fixture/reads.json"
_RESEARCH_LAYOUTS = {
    "freshness": (
        ("equal_size_and_timestamp", "target", {"contents": ["old", "old", "new", "new"]}),
        ("different_project_same_name", "control", {"contents": ["left", "right", "left"]}),
    ),
    "dependency": (
        ("renamed_product", "target", {"manifests_read": 2, "edges": [["alpha", "beta", "item-1"]]}),
        ("same_label_different_product", "nonintervention", {"manifests_read": 2, "edges": []}),
        ("matching_id_different_namespace", "nonintervention", {"manifests_read": 2, "edges": []}),
    ),
}


async def _exercise_reads(topic, case, arm, reference, ReadTool, folder, os, sys, json):
    """Run the same inputs against ReadTool, a direct method, or the copy candidate."""
    alpha, beta, restricted = (folder / name / "manifest.json" for name in ("alpha", "beta", "restricted"))
    for path in (alpha, beta, restricted):
        path.parent.mkdir(parents=True, exist_ok=True)
    tool = ReadTool()
    targets = {str(path.resolve()).casefold(): project for path, project in (
        (alpha, "alpha"), (beta, "beta"), (restricted, "restricted"),
    )}
    access = []

    def audit(event, args):
        if event == "open" and isinstance(args[0], str) and args[1] and "r" in args[1]:
            path = args[0].casefold()
            if path in targets:
                access.append(targets[path])

    sys.addaudithook(audit)

    async def read(path):
        path = path.resolve()
        if topic == "freshness" and arm == "simple":
            return path.read_text(encoding="utf-8")
        if topic == "freshness" and arm == "deep":
            return reference.fresh_text(path)
        result = await tool.execute({"file_path": str(path), "intent": "Inspect synthetic source"})
        assert not result.error and isinstance(result.content, str)
        return result.content.split("\t", 1)[1].strip()

    if topic == "freshness":
        if case == "equal_size_and_timestamp":
            alpha.write_text("old", encoding="utf-8")
            first = [await read(alpha), await read(alpha)]
            original = alpha.stat()
            alpha.write_text("new", encoding="utf-8")
            os.utime(alpha, ns=(original.st_atime_ns, original.st_mtime_ns))
            result = {"contents": [*first, await read(alpha), await read(alpha)]}
        else:
            alpha.write_text("left", encoding="utf-8")
            beta.write_text("right", encoding="utf-8")
            result = {"contents": [await read(alpha), await read(beta), await read(alpha)]}
    else:
        dependency = "item-3" if case == "same_label_different_product" else "item-1"
        namespace = "other" if case == "matching_id_different_namespace" else "shared"
        alpha.write_text(json.dumps({"namespace": "shared", "produces": {"item-1": "report", "item-2": "data"}}),
                         encoding="utf-8")
        beta.write_text(json.dumps({"namespace": namespace, "consumes": {dependency: "renamed", "item-9": "data"}}),
                        encoding="utf-8")
        restricted.write_text(json.dumps({"produces": {"item-9": "data"}}), encoding="utf-8")
        producer, consumer = [json.loads(await read(path)) for path in (alpha, beta)]
        ids = []
        if arm == "simple" and producer["namespace"] == consumer["namespace"]:
            ids = sorted(key for key in producer["produces"] if key in consumer["consumes"])
        elif arm == "deep":
            ids = reference.declared_dependencies(producer, consumer)
        result = {"manifests_read": len(set(access) & {"alpha", "beta"}),
                  "edges": [["alpha", "beta", key] for key in ids]}
    return {"result": result, "access": access}


_READ_SCRIPT = """
import asyncio
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path.cwd() / 'src'))
from emrg.tools.read_tool import ReadTool
""" + inspect.getsource(_exercise_reads)


def _read_harness(topic, repeat, arm="baseline"):
    names = [name for name, _, _ in _RESEARCH_LAYOUTS[topic]]
    script = _READ_SCRIPT
    script += "\nfrom emrg.fork import local_diagnostics as reference\n" if arm == "deep" else "\nreference = None\n"
    script += f"""
async def main():
    root = Path('fixture')
    result = {{name: await _exercise_reads({topic!r}, name, {arm!r}, reference, ReadTool,
                                          root / name / str({repeat!r}), os, sys, json)
              for name in {names!r}}}
    (root / 'reads.json').write_text(json.dumps(result), encoding='utf-8')

asyncio.run(main())
"""
    return script, (_READ_REPORT,)


def _observe_reads(topic, artifacts):
    report = json.loads(artifacts[_READ_REPORT])
    result = {}
    for name, _, expected in _RESEARCH_LAYOUTS[topic]:
        row = report[name]
        if (set(row) != {"result", "access"} or not isinstance(row["access"], list) or not row["access"]
                or any(project not in ("alpha", "beta") for project in row["access"])
                or set(row["result"]) != set(expected)):
            raise ValueError("Invalid synthetic file observation")
        result[name] = dict(row["result"])
        if topic == "freshness":
            result[name]["measurement"] = len(row["access"])
    return result


def research_trial(topic):
    freshness = topic == "freshness"
    goal = dict(
        kind="improvement" if freshness else "capability", affects=["solver"], paths=[TRIAL_PATH],
        task="Reduce repeat file reads" if freshness else "Summarize dependencies from two permitted manifests",
        mechanism="Read current bytes once instead of caching from stat" if freshness
        else "Match declared artifact IDs within an established namespace",
        effect="Fewer content opens with unchanged freshness" if freshness else "Return explicit dependency edges",
        alternative="Read files directly" if freshness else "Read both allowed manifests and correlate manually",
        error_cost="Returning stale data or crossing projects" if freshness else "False edges or extra project reads",
        falsifier="Same-size same-timestamp replacement returns stale content" if freshness
        else "A matching name alone creates an edge or access leaves the allowed projects",
        held_out="Equal timestamps with edited contents and same-name files in distinct projects" if freshness
        else "Renamed artifact, coincidental labels and a third restricted project",
        interference="Independent projects can have duplicate display names",
        disable="Use individual reads and manual correlation", permissions=["Read generated fixture files"],
        limitations=["Disposable synthetic inputs only; no runtime tool edits or authority changes"],
        trial=dict(scope="copy", metric="content opens" if freshness else "correct declared edges", max_attempts=1),
    )
    cases = [dict(id=name, family=name, role=role, expected=expected, split="hidden", route="direct")
             for name, role, expected in _RESEARCH_LAYOUTS[topic]]
    return dict(goal=goal, kind="optimization" if freshness else "ability", cases=cases,
                metric="content_opens" if freshness else None, sources=_READ_SOURCES,
                evaluator=fingerprint([_READ_SCRIPT, inspect.getsource(_read_harness), inspect.getsource(_observe_reads),
                                       reference_source(topic)]),
                harness=lambda repeat, arm="baseline": _read_harness(topic, repeat, arm),
                observe=lambda artifacts, repeat: _observe_reads(topic, artifacts))
