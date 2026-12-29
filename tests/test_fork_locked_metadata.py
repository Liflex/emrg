import asyncio
from contextlib import AsyncExitStack
import sys

import pytest

from emrg import sessions_index
from emrg.fork.turn_receipts import receipt_scope
from emrg.session import Session
from tests.test_fork_inbox_contract import deny_windows_replace, ping, watch
from tests.test_fork_native import desktop
from tests.test_fork_persona_context import event
from tests.test_fork_team_review import completed, stand, submit
from tests.test_fork_turn_integrity import connection, forbid_network, reopen


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")
@pytest.mark.parametrize("restarted", [False, True], ids=["running", "reopened"])
@pytest.mark.parametrize("action, share", [
    ("task", 0), ("set_sandbox", 0), ("set_sandbox", 1),
], ids=["task-read", "mode-read", "mode-save"])
def test_locked_metadata_refuses_only_the_request_and_allows_retry(
    desktop, monkeypatch, tmp_path, action, share, restarted,
):
    assert desktop.runtime.root.resolve().is_relative_to(tmp_path.resolve())
    index = sessions_index.sessions_index_path()
    assert index.resolve().is_relative_to(tmp_path.parent.resolve())
    calls = []

    async def respond(request):
        calls.append(request)
        return event("Synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)
    assert session.dir_path.resolve().is_relative_to(tmp_path.resolve())
    scope = receipt_scope(session.dir_path.resolve())
    request_id = "locked-metadata"

    def files():
        paths = [path for path in session.dir_path.rglob("*") if path.is_file()]
        if index.is_file():
            paths.append(index)
        return {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}

    def send(ui):
        if action == "task":
            submit(ui, session, request_id, "Synthetic request", sandbox="workspace-write")
        else:
            ui.incoming.put_nowait(dict(type=action, session_id=session.session_id,
                                       cwd=str(session.cwd), mode="workspace-write"))

    async def run():
        async with AsyncExitStack() as stack:
            stack.push_async_callback(desktop.llm.close)
            server = desktop
            if restarted:
                server = await stack.enter_async_context(reopen(desktop, monkeypatch))
            observations = []
            monkeypatch.setattr(server, "_storage_observation_epoch", lambda: 1)
            monkeypatch.setattr(server, "_observe_storage_error", lambda *args: observations.append(args))
            async with connection(server) as peer, connection(server) as ui:
                await watch(peer, session)
                await watch(ui, session)
                ui.frames.clear()
                peer.frames.clear()
                previous = files()
                with deny_windows_replace(session._meta_path, share=share):
                    send(ui)
                    await ping(ui)
                    expected = "task_rejected" if action == "task" else "sandbox_set"
                    assert [frame.get("type") for frame in ui.frames] == [expected, "pong"]
                    refusal = ui.frames[0]
                    assert refusal["session_id"] == session.session_id
                    assert refusal["error"] and "mode" not in refusal
                    if action == "task":
                        assert refusal["request_id"] == request_id
                        assert refusal["done"] and refusal["request_outcome"] == "admission_failed"
                    assert not peer.frames and not calls and not observations
                assert files() == previous
                assert server._turn_receipts.outcome(scope, request_id) is None
                assert Session.load(session.session_id, session.cwd).sandbox == "read-only"

                send(ui)
                if action == "task":
                    assert await completed(ui, session, request_id) == "Synthetic answer"
                    assert len(calls) == 1
                else:
                    for client in (ui, peer):
                        frame = await client.wait_frame(type="sandbox_set", mode="workspace-write")
                        assert frame["session_id"] == session.session_id and "error" not in frame
                    assert Session.load(session.session_id, session.cwd).sandbox == "workspace-write"
                    assert not calls
                await ping(ui)

    asyncio.run(run())
