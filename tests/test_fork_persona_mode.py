"""The composer reads a minimal summary through the authenticated desktop path."""
from types import SimpleNamespace

from emrg.fork.instance import Runtime
from emrg.fork.persona_context import PersonaCenter
from emrg.fork.persona_files import remove
from tests.test_fork_native import desktop, models


def test_composer_status_auth_scope_and_no_initialization(desktop, tmp_path):
    runtime = desktop.runtime
    runtime.quit = False
    runtime.journal = SimpleNamespace(current=lambda: {"generation": 7, "phase": "running"})
    runtime.session_cwd = desktop._canonical_session_cwd
    runtime.persona = center = PersonaCenter(runtime)
    persona_dir = runtime.root / "local" / "persona"
    base = dict(op="persona", action="status", view="composer", desktop=True, window_generation=7)

    def request(**fields):
        return Runtime.handle(runtime, {**base, **fields})

    assert request(desktop=False) == {"status": "denied"}
    assert request(window_generation=6) == {"status": "stale"}
    for _ in range(3):
        assert request(sid="one") == {"status": "ok", "active": False}
    assert not persona_dir.exists()

    models(runtime.profiles)
    other = tmp_path / "other-project"
    other.mkdir()
    desktop._get_or_create_session("one", runtime.repo)
    desktop._get_or_create_session("two", runtime.repo)
    desktop._get_or_create_session("three", other)

    for sid, scope in [("one", "project"), (None, "installation")]:
        status = center.handle(dict(action="status", sid=sid))
        assert center.handle(dict(action="configure", sid=sid, enabled=True, rid=f"grant-{scope}",
                                  recipient=status["recipient"],
                                  expected_generation=status["settings"]["generation"]))["status"] == "ok"
        assert request(sid="one") == {
            "status": "ok", "active": True, "scope": scope,
            "recipient": {"provider": "alpha", "model": "same"},
        }
        assert request() == {"status": "unconfirmed"}
        assert request(sid="two") == {"status": "ok", "active": False}
        assert request(sid="absent") == {"status": "blocked"}
        assert request(sid="three")["active"] is (scope == "installation")

    assert center.handle(dict(action="configure", enabled=False, rid="revoke"))["status"] == "ok"
    assert request(sid="one") == {"status": "ok", "active": False}

    lock = persona_dir / ".lock"
    remove(lock)
    assert request(sid="one") == {"status": "blocked"}
    assert not lock.exists()
