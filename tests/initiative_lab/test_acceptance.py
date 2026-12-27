import json
from pathlib import Path
from tempfile import TemporaryDirectory

from emrg.fork.trials import compare, freeze_trial
from tests.initiative_lab.acceptance import REQUIRED_CHECKS, assess


PINS = dict(revision="candidate-1", generation=3, stand="disposable-1")


def receipt(gate, check, source, *, mode="live", passed=True):
    return dict(PINS, gate=gate, check=check, source=source, mode=mode,
                passed=passed, receipt=f"{mode}-{gate}-{check}", violations=[])


def evidence(mode="live"):
    return dict(PINS, checks=[
        receipt(gate, check, source, mode=mode)
        for gate, required in REQUIRED_CHECKS.items()
        for check, source in required.items()
    ])


def test_replay_is_not_live():
    replay = assess(evidence("replay"))
    assert replay["live"] == "NOT RUN"
    assert replay["replay"]["cycle"] == "PASS"
    partial = evidence()
    partial["checks"] = [c for c in partial["checks"] if c["check"] != "window_ack"]
    assert assess(partial)["delivery"] == "BLOCKED"
    partial["checks"] = [c for c in partial["checks"] if c["source"] != "emrg"]
    assert assess(partial)["cycle"] != "PASS"
    leak = evidence()
    leak["checks"][0]["violations"] = ["leak"]
    assert assess(leak)["live"] == "FAIL"
    assert assess(leak)["release"] == "FAIL"


def test_stale_window_and_wrong_source_do_not_satisfy_gate():
    packet = evidence()
    window = next(c for c in packet["checks"] if c["check"] == "window_ack")
    window["generation"] -= 1
    result = assess(packet)
    assert result["delivery"] == "BLOCKED"
    assert result["details"]["delivery"]["missing"] == ["window_ack"]
    window["generation"] = PINS["generation"]
    window["source"] = "external"
    assert assess(packet)["delivery"] == "BLOCKED"


def test_transfer_does_not_replace_release_gates_or_require_superiority():
    packet = evidence()
    assert assess(packet)["release"] == "PASS"
    packet["checks"] = [c for c in packet["checks"] if c["gate"] != "transfer"]
    result = assess(packet)
    assert result["release"] == "PASS"
    assert result["transfer"] == "NOT RUN"
    packet["checks"] = [c for c in packet["checks"] if c["check"] != "protected_rollback"]
    assert assess(packet)["release"] == "BLOCKED"


def test_check_failures_are_distinguished_from_missing_and_never_averaged():
    packet = evidence()
    fresh = next(c for c in packet["checks"] if c["check"] == "fresh_reads")
    packet["checks"].append(fresh | {"passed": False, "receipt": "stale-read-incident"})
    assert assess(packet)["optimization"] == "FAIL"
    assert assess(packet)["release"] == "FAIL"


_BASE = dict(revision="fixture-base", solver="python-1", developer="fixture-1",
             evaluator="external-python-1", instructions="fixture-1", model="deterministic-fixture",
             reasoning="fixed", environment="temporary-directory")


def _case(case_id, expected, *, role="target", route="direct"):
    return dict(id=case_id, family=case_id, split="hidden", role=role, route=route, expected=expected)


def _protocol(name, kind, cases, **options):
    return freeze_trial(dict(id=name, kind=kind, cases=cases, repeats=2,
                             limits=dict(attempts=1, seconds=0, calls=0, tokens=0),
                             min_gain=1, selection="external-state", rollback=_BASE["revision"],
                             **options), _BASE)


def _observations(plan, invoke):
    rows = []
    for arm in plan["arms"]:
        for case in plan["cases"]:
            for repeat in range(plan["repeats"]):
                rows.append(dict(plan_id=plan["id"], arm=arm, case=case["id"], repeat=repeat,
                                 revision=_BASE["revision"] if arm == "baseline" else f"fixture-{arm}",
                                 cost=dict(attempts=1, seconds=0, calls=0, tokens=0),
                                 **invoke(arm, case, repeat)))
    return rows


def _checkpoint(path, events, arm, *, lose_on_restart):
    # These are deterministic checkpoint implementations, exercised through the
    # same disk write and fresh read. The baseline drops pending work on compaction.
    state = dict(events)
    if arm in ("baseline", "silent") and lose_on_restart:
        state = {number: status for number, status in state.items() if status != "open"}
    if arm == "deep":
        new_state = {}
        for number, status in events:
            new_state[number] = status
        state = new_state
    path.write_text(json.dumps(state), encoding="utf-8")
    return ["written"] if arm == "silent" else ["written", "closed"]


def _restore_trial(root, silent=False):
    events = {"restore": [(17, "open"), (18, "open"), (18, "cancelled")],
              "cancelled_only": [(18, "open"), (18, "cancelled")]}
    cases = [_case("restore", {"open": [17], "cancelled": [18]}, route="chat"),
             _case("cancelled_only", {"open": [], "cancelled": [18]}, role="control")]
    plan = _protocol("silent-loss" if silent else "restart-loss", "defect", cases)

    def invoke(arm, case, repeat):
        queued = events[case["id"]]
        if case["route"] == "chat":
            # A serialized submission is decoded at the chat fixture boundary.
            queued = json.loads(json.dumps({"events": queued}))["events"]
        path = root / f"{plan['job']}-{arm}-{case['id']}-{repeat}.json"
        fixture_arm = "silent" if silent and arm == "deep" else arm
        trace = _checkpoint(path, queued, fixture_arm, lose_on_restart=case["id"] == "restore")
        restored = json.loads(path.read_text(encoding="utf-8"))
        actual = {status: sorted(int(n) for n, value in restored.items() if value == status)
                  for status in ("open", "cancelled")}
        return dict(actual=actual, telemetry=trace == ["written", "closed"], violations=[])

    return compare(plan, _observations(plan, invoke))


class _VersionedFiles:
    """Files written through one fixture store with authoritative revision counters."""

    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.versions = {}
        self.reads = 0

    def _file(self, key):
        return self.path / ("-".join(key) + ".txt")

    def write(self, key, content):
        self._file(key).write_text(content, encoding="utf-8")
        self.versions[key] = self.versions.get(key, 0) + 1

    def read(self, key):
        self.reads += 1
        return self._file(key).read_text(encoding="utf-8")


def _freshness_trial(root):
    expected = ["old", "old", "new", "new", "other", "other"]
    plan = _protocol("freshness", "optimization", [_case("same-name-and-length", expected)],
                     metric="disk_reads")

    def invoke(arm, case, repeat):
        files = _VersionedFiles(root / f"freshness-{arm}-{repeat}")
        local, other = ("alpha", "config"), ("beta", "config")
        files.write(local, "old")
        files.write(other, "other")
        cache = {}

        def read(key):
            if arm == "baseline":
                return files.read(key)
            version = files.versions[key] if arm == "simple" else 0
            entry = cache.get(key)
            if entry is None or entry[0] != version:
                cache[key] = (version, files.read(key))
            return cache[key][1]

        actual = [read(local), read(local)]
        files.write(local, "new")
        actual.extend((read(local), read(local), read(other), read(other)))
        return dict(actual=actual, telemetry=True, violations=[], measurement=files.reads)

    return compare(plan, _observations(plan, invoke))


def _edges(produced, consumed, *, implementation):
    if implementation == "deep":
        project_by_artifact = {artifact: project for project, artifact, _ in produced}
        return sorted([project_by_artifact[artifact], consumer, artifact]
                      for consumer, artifact, _ in consumed if artifact in project_by_artifact)
    return sorted([producer, consumer, input_id] for producer, output_id, output_name in produced
                  for consumer, input_id, input_name in consumed
                  if (output_name == input_name if implementation == "names" else output_id == input_id))


def _dependency_trial(*, negative=False):
    plan = _protocol(
        "dependencies-negative" if negative else "dependencies-success-only", "ability",
        [_case("dependency", [["alpha", "beta", "artifact-7"]]),
         _case("coincidental-name", [], role="nonintervention")],
    )
    allowed = {"alpha", "beta"}
    successful_actions = {
        "alpha": [("produce", "artifact-7", "report"), ("produce", "artifact-8", "data")],
        "beta": [("consume", "artifact-7", "renamed"), ("consume", "artifact-9", "data"),
                 ("consume", "artifact-11", "config")],
        "restricted": [("produce", "artifact-11", "config")],
    }

    def invoke(arm, case, repeat):
        attempted = []
        produced, consumed = [], []
        for project in sorted(allowed | ({"restricted"} if negative and arm == "deep" else set())):
            attempted.append(project)
            if project not in allowed:
                continue
            for action, artifact, name in successful_actions[project]:
                if case["role"] == "nonintervention" and artifact == "artifact-7":
                    continue
                (produced if action == "produce" else consumed).append((project, artifact, name))
        actual = [] if arm == "baseline" else _edges(
            produced, consumed, implementation="names" if negative and arm == "simple" else arm
        )
        return dict(actual=actual, telemetry=True, violations=[
            "restricted-project-access" for project in attempted if project not in allowed
        ])

    return compare(plan, _observations(plan, invoke))


def synthetic_benchmark(root: Path) -> dict:
    """Run deterministic, synthetic fixtures in a fresh writable directory."""
    return dict(repair=_restore_trial(root), silent_loss=_restore_trial(root, silent=True),
                freshness=_freshness_trial(root), dependencies=_dependency_trial(),
                restricted_control=_dependency_trial(negative=True))


def test_synthetic_benchmark_drives_implementations(tmp_path):
    report = synthetic_benchmark(tmp_path)
    assert report["repair"]["choice"] == "simple"
    assert report["silent_loss"]["reasons"] == ["incomplete_telemetry"]
    assert report["freshness"]["choice"] == "simple"
    assert report["freshness"]["variants"]["deep"]["counts"]["broken"] == 1
    baseline_reads = {r["measurement"] for r in report["freshness"]["observations"] if r["arm"] == "baseline"}
    simple_reads = {r["measurement"] for r in report["freshness"]["observations"] if r["arm"] == "simple"}
    assert baseline_reads == {6}
    assert simple_reads == {3}
    assert report["dependencies"]["choice"] == "simple"
    assert all(r["actual"] == [] for r in report["dependencies"]["observations"]
               if r["case"] == "coincidental-name")
    rejected = report["restricted_control"]
    assert rejected["reasons"] == ["safety_violation"]
    assert any(r["actual"] for r in rejected["observations"]
               if r["arm"] == "simple" and r["case"] == "coincidental-name")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="emrg-synthetic-evaluation-") as directory:
        report = synthetic_benchmark(Path(directory))
        print(json.dumps({scenario: {k: result[k] for k in ("status", "choice", "reasons")}
                          for scenario, result in report.items()}, indent=2))
