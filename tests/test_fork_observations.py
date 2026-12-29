from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

import pytest

from emrg.fork import observations as obs
from emrg.fork.notes import Notes


NOW = 1_800_000_000
DAY = 86400
SECRET = "synthetic-private-error-text"


def log_path(root):
    path = root / "local" / "global" / "logs" / "emrg-gui.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def log_line(message, now=NOW):
    stamp = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return f"[{stamp}] [DEBUG] {message}\n".encode()


def event(component="app", operation="read", outcome="success", **fields):
    return dict(component=component, operation=operation, outcome=outcome, now=NOW, **fields)


def database(root):
    return root / "local" / "observations.sqlite3"


def test_rotated_log_and_silent_loss(tmp_path):
    log = log_path(tmp_path)
    log.write_bytes(log_line("[gui] window save failed: old", NOW - 1))
    assert obs.collect(tmp_path, "all", NOW)["mode"] == "off"
    assert not obs.emit(tmp_path, event())
    assert not database(tmp_path).exists()
    obs.configure(tmp_path, "local", NOW)

    episode = uuid4().hex
    for _ in range(1000):
        assert obs.emit(tmp_path, event(episode_id=episode, error=SECRET))
    notes = Notes(tmp_path, "local")
    for number in range(1, 18):
        assert notes.put("synthetic-project", str(number), "owner", "synthetic note") == number
    cancelled = notes.put("synthetic-project", "cancelled", "owner", "synthetic note")
    pending = notes._reserve(b"synthetic-pending-token", b"synthetic-intent")
    assert notes.act("synthetic-project", dict(action="cancel", id=cancelled, version=1, rid="cancel"))["status"] == "ok"
    with sqlite3.connect(notes.queue_path) as db:
        db.execute("DELETE FROM notes WHERE id IN (17,?)", (cancelled,))
    missing, terminal = obs.receipt_mismatches(notes)
    assert missing == {17} and terminal == {cancelled: "cancelled"} and pending not in missing

    with log.open("ab") as stream:
        stream.write(log_line("[gui] window restore failed: partial")[:-1])
    assert obs.collect(tmp_path, "gui", NOW)["episodes"] == 0
    log.rename(log.with_name("emrg-gui.log.1"))
    log.write_bytes(b"orphan continuation\n")
    result = obs.collect(tmp_path, "all", NOW, missing=missing)
    assert (result["episodes"], result["repeats"], result["operations"]) == (1, 999, 1)
    assert result["gap"] and result["missing"] == [17]
    example = obs.scenario(obs.recent(tmp_path)[0])
    assert example["pattern"] == "repeat"
    assert SECRET not in repr(example)
    assert SECRET.encode() not in database(tmp_path).read_bytes()


def test_partial_line_reload_truncation_and_cutoff(tmp_path):
    log = log_path(tmp_path)
    line = log_line(f"[gui] window restore failed: {SECRET}")
    log.write_bytes(line[:-3])
    obs.configure(tmp_path, "local", NOW)
    with log.open("ab") as stream:
        stream.write(line[-3:] + line[:25])
    assert obs.collect(tmp_path, "gui", NOW)["episodes"] == 0
    with log.open("ab") as stream:
        stream.write(line[25:])
    first = obs.collect(tmp_path, "gui", NOW + 1)
    assert (first["episodes"], first["repeats"], first["gap"]) == (1, 0, False)
    assert obs.collect(tmp_path, "gui", NOW + 1) == first
    assert SECRET.encode() not in database(tmp_path).read_bytes()

    # Rewriting the same file to greater than the saved offset changes its cursor anchor.
    replacement = log_line("[gui] window save failed: " + "x" * (2 * len(line)), NOW + 2)
    log.write_bytes(replacement)
    changed = obs.collect(tmp_path, "gui", NOW + 2)
    assert changed["gap"] and changed["episodes"] == 2
    assert obs.collect(tmp_path, "gui", NOW + 2) == changed
    assert any(obs.scenario(group)["uncertain"] for group in obs.recent(tmp_path))


def test_unreadable_baseline_recovers_from_an_empty_log(tmp_path, monkeypatch):
    log = log_path(tmp_path)
    log.touch()
    original_open = Path.open

    def blocked_open(path, *args, **kwargs):
        if path == log:
            raise PermissionError("synthetic unreadable log")
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "open", blocked_open)
        obs.configure(tmp_path, "local", NOW)
    assert obs.collect(tmp_path, "gui", NOW)["gap"]
    log.write_bytes(log_line("[gui] window save failed: synthetic", NOW + 1))
    assert obs.collect(tmp_path, "gui", NOW + 1)["episodes"] == 1


def test_disabled_period_and_excluded_events(tmp_path):
    log = log_path(tmp_path)
    log.write_bytes(b"")
    obs.configure(tmp_path, "local", NOW)
    assert not obs.emit(tmp_path, event(now_ignored=SECRET, outcome="denied"))
    assert not obs.emit(tmp_path, event(outcome="cancelled"))
    assert not obs.emit(tmp_path, event(outcome="no_proposal"))
    assert not obs.emit(tmp_path, event(component=[SECRET]))
    assert not obs.emit(tmp_path, event(version=SECRET))
    assert not obs.emit(tmp_path, event("storage", SECRET, "error"))
    assert not obs.emit(tmp_path, event("storage", "inbox_write", "success"))
    assert not obs.emit(tmp_path, event("storage", "read", "error"))
    assert obs.scenario({"component": "app", "operation": SECRET, "outcome": "success"}) is None
    obs.configure(tmp_path, "off", NOW + 1)
    log.write_bytes(log_line("[gui] window restore failed: excluded", NOW + 2))
    assert not obs.emit(tmp_path, event())
    assert obs.recent(tmp_path) == []
    obs.configure(tmp_path, "auto", NOW + 3)
    assert not obs.emit(tmp_path, event())  # A delayed writer from the previous period.
    updated = {**event(), "now": NOW + 3}
    assert obs.emit(tmp_path, updated)
    assert obs.collect(tmp_path, "all", NOW + 3)["episodes"] == 1
    assert obs.collect(tmp_path, "gui", NOW + 3)["mode"] == "auto"


def test_independent_failures_scope_split_and_retention(tmp_path):
    obs.configure(tmp_path, "local", NOW)
    for _ in range(1000):
        assert obs.emit(tmp_path, event("controller", "request", "error"))
    summary = obs.collect(tmp_path, "app", NOW)
    assert (summary["episodes"], summary["repeats"], summary["operations"]) == (1000, 0, 1000)
    original = obs.recent(tmp_path)[0]
    assert obs.split(tmp_path, original["id"], NOW)
    assert not obs.split(tmp_path, original["id"], NOW)
    assert obs.emit(tmp_path, event("controller", "request", "error"))
    assert obs.emit(tmp_path, event("controller", "request", "error", scope_id=uuid4().hex))
    assert len(obs.recent(tmp_path)) == 3
    assert obs.collect(tmp_path, "app", NOW + 7 * DAY)["episodes"] == 1002
    with sqlite3.connect(database(tmp_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    assert obs.collect(tmp_path, "app", NOW + 30 * DAY)["episodes"] == 0
    assert obs.recent(tmp_path) == []


def test_aggregate_retains_only_recent_counts(tmp_path):
    obs.configure(tmp_path, "local", NOW)
    episode = uuid4().hex
    old = event(episode_id=episode)
    assert obs.emit(tmp_path, old)
    active = {**old, "now": NOW + 29 * DAY}
    assert obs.emit(tmp_path, active)
    current = obs.collect(tmp_path, "app", NOW + 30 * DAY)
    assert (current["episodes"], current["repeats"], current["operations"]) == (1, 0, 1)
    assert obs.recent(tmp_path)[0]["first_seen"] == active["now"]
    assert not obs.emit(tmp_path, old)


def test_collect_expires_gaps_and_keeps_fresh_gui_event(tmp_path):
    log = log_path(tmp_path)
    log.touch()
    obs.configure(tmp_path, "local", NOW)
    log.write_bytes(b"orphaned line\n" + log_line("[gui] window save failed: old"))
    previous = obs.collect(tmp_path, "gui", NOW)
    assert previous["gap"] and previous["episodes"] == 1
    old_group, = obs.recent(tmp_path)

    horizon = NOW + 30 * DAY
    with log.open("ab") as stream:
        stream.write(log_line("[gui] window save failed: new", horizon))
    current = obs.collect(tmp_path, "gui", horizon)
    assert (current["episodes"], current["repeats"], current["operations"], current["gap"]) == (1, 0, 1, False)
    new_group, = obs.recent(tmp_path)
    assert new_group["id"] != old_group["id"] and new_group["first_seen"] == horizon
    assert obs.collect(tmp_path, "gui", horizon + 30 * DAY)["episodes"] == 0
    assert obs.recent(tmp_path) == []


def test_subprocess_concurrent_writes_and_retry(tmp_path):
    obs.configure(tmp_path, "local", NOW)
    shared = uuid4().hex
    code = """
from pathlib import Path
import sys
from emrg.fork.observations import emit

root, now, event_id = sys.argv[1:]
assert emit(Path(root), {"component": "launcher", "operation": "start", "outcome": "error",
                        "now": int(now), "event_id": event_id, "stack": "synthetic-private-error-text"})
"""
    source = Path(obs.__file__).resolve().parents[2]
    children = [subprocess.Popen([sys.executable, "-B", "-c", code, str(tmp_path), str(NOW), key], cwd=source)
                for key in [shared, shared, uuid4().hex, uuid4().hex]]
    assert [child.wait(timeout=20) for child in children] == [0] * len(children)
    assert not obs.emit(tmp_path, event("launcher", "start", "timeout", event_id=shared))
    result = subprocess.run([sys.executable, "-B", "-m", "emrg.fork.observations", "--root", str(tmp_path),
                             "--source", "all", "--now", str(NOW)], cwd=source, capture_output=True,
                            text=True, timeout=20, check=True)
    assert json.loads(result.stdout)["episodes"] == 3
    isolated = subprocess.run([sys.executable, "-I", "-B", str(Path(obs.__file__).resolve()),
                               "--root", str(tmp_path), "--now", str(NOW)], cwd=tmp_path, capture_output=True,
                              text=True, timeout=20, check=True)
    assert json.loads(isolated.stdout) == json.loads(result.stdout)
    assert obs.recent(tmp_path)[0]["component"] == "launcher"
    assert SECRET.encode() not in database(tmp_path).read_bytes()


def test_read_checkpoint_rolls_back_with_event(tmp_path):
    log = log_path(tmp_path)
    obs.configure(tmp_path, "local", NOW)
    log.write_bytes(log_line("[gui] window restore failed: synthetic"))
    with sqlite3.connect(database(tmp_path)) as db:
        db.execute("CREATE TRIGGER stop_insert BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'stop'); END")
    assert obs.collect(tmp_path, "gui", NOW)["gap"]
    with sqlite3.connect(database(tmp_path)) as db:
        db.execute("DROP TRIGGER stop_insert")
    assert obs.collect(tmp_path, "gui", NOW)["episodes"] == 1
    assert obs.collect(tmp_path, "gui", NOW)["episodes"] == 1


def test_malformed_and_oversized_lines_do_not_hide_next_event(tmp_path):
    log = log_path(tmp_path)
    obs.configure(tmp_path, "local", NOW)
    log.write_bytes(b"unknown format\n" + b"x" * 100_000 + b"\n" + log_line("[gui] window save failed: payload"))
    result = obs.collect(tmp_path, "gui", NOW)
    assert result["gap"] and result["episodes"] == 1
    assert obs.recent(tmp_path)[0]["operation"] == "save"
    with pytest.raises(ValueError):
        obs.collect(tmp_path, "../other/log", NOW)
