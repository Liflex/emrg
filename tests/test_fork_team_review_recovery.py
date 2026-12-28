import asyncio
from contextlib import closing
import json
from types import SimpleNamespace

import pytest

from emrg.fork.native import DesktopServer
from emrg.fork.profiles import Profiles
from emrg.fork.secrets import Vault
from emrg.fork.state import open_state
from tests.test_fork_team_review import ASTRA, SOL, completed, connect, desktop, event, stand, submit


async def close(ui, transport):
    ui.incoming.put_nowait(None)
    await asyncio.wait_for(transport, 5)


async def reopen(ui, parent):
    ui.incoming.put_nowait(dict(type="resume_session", session_id=parent.session_id, cwd=str(parent.cwd)))
    frame = await ui.wait_frame(type="resume_result")
    assert "error" not in frame
    ui.incoming.put_nowait(dict(type="list_history", session_id=parent.session_id,
                                cwd=str(parent.cwd), include_records=True))
    return (await ui.wait_frame(type="history_list"))["messages"]


@pytest.mark.parametrize("scenario,outcome", [
    ("disconnect", "interrupted"), ("replay", "interrupted"), ("private", "interrupted"),
    ("cancel", "cancelled"), ("finished", "complete"), ("after_history_write", "complete"),
])
def test_team_reopen_keeps_one_truthful_result(desktop, monkeypatch, scenario, outcome):
    calls = []
    waiting, sol_completed = asyncio.Event(), asyncio.Event()

    async def respond(request):
        model = json.loads(request.content)["model"]
        calls.append(model)
        if model == ASTRA and outcome != "complete" and calls.count(ASTRA) == 1:
            waiting.set()
            await asyncio.Future()
        return event("SYNTHETIC_REVIEW_" + model)

    parent, _ = stand(desktop, monkeypatch, respond)
    if scenario == "after_history_write":
        broadcast = desktop._broadcast

        async def disconnect_before_done(sid, frame):
            if frame.get("request_id") == "first" and frame.get("done") and frame.get("timestamp"):
                raise asyncio.CancelledError
            return await broadcast(sid, frame)

        monkeypatch.setattr(desktop, "_broadcast", disconnect_before_done)
    dispatch = desktop._run_subagent_tool

    async def observe_dispatch(**kwargs):
        try:
            return await dispatch(**kwargs)
        finally:
            if kwargs.get("team_role") == "SOL":
                sol_completed.set()

    monkeypatch.setattr(desktop, "_run_subagent_tool", observe_dispatch)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "first")
            if scenario == "after_history_write":
                await ui.wait_frame(type="turn_end", session_id=parent.session_id)
                original = parent.read_transcript()[-1]["content"]
            elif outcome == "complete":
                original = await completed(ui, parent, "first")
            else:
                await asyncio.wait_for(asyncio.gather(waiting.wait(), sol_completed.wait()), 5)
                if outcome == "cancelled":
                    ui.incoming.put_nowait(dict(type="cancel", session_id=parent.session_id))
                    assert (await ui.wait_frame(done=True, request_id="first"))["cancelled"]
                    await ui.wait_frame(type="turn_end", session_id=parent.session_id)
        finally:
            await close(ui, transport)

        rt = desktop.runtime
        with closing(open_state(rt.root, "local")) as db:
            restarted = DesktopServer(SimpleNamespace(**(vars(rt) | dict(
                db=db, profiles=Profiles(db, Vault(rt.root / "keys"))))))
            monkeypatch.setattr(restarted, "_mail_identity", lambda: ("test", "test", ""))
            ui, transport = await connect(restarted)
            try:
                if scenario == "private":
                    restarted.runtime.persona = SimpleNamespace(is_enabled=lambda: True, forget_connection=lambda _: None)
                    assert not [r for r in await reopen(ui, parent) if r.get("role") == "assistant"]
                    submit(ui, parent, "first")
                    private_status = await ui.wait_frame(done=True, request_id="first")
                    assert private_status["team_outcome"] == "interrupted"
                    assert "SYNTHETIC_REVIEW_" not in private_status["content"]
                    del restarted.runtime.persona
                if scenario == "replay":
                    submit(ui, parent, "first")
                    direct = await ui.wait_frame(done=True, request_id="first")
                    assert direct["cancelled"] and direct["team_outcome"] == "interrupted"
                    assert "SYNTHETIC_REVIEW_" + SOL in direct["content"]
                    assert any(f.get("delta") and f.get("content") == direct["content"] for f in ui.frames)
                rows = await reopen(ui, parent)
                answers = [r["content"] for r in rows if r.get("role") == "assistant"]
                assert len(answers) == 1
                if outcome == "interrupted":
                    assert "прерван" in answers[0] and "непол" in answers[0]
                    assert "SYNTHETIC_REVIEW_" + SOL in answers[0]
                    assert "SYNTHETIC_REVIEW_" + ASTRA not in answers[0]
                elif outcome == "cancelled":
                    assert "отменён" in answers[0] and "SYNTHETIC_REVIEW_" not in answers[0]
                else:
                    assert answers == [original]
                submit(ui, parent, "first")
                submit(ui, parent, "first")
                if scenario not in ("private", "replay"):
                    result = await ui.wait_frame(done=True, request_id="first")
                    assert result["team_outcome"] == outcome
                    assert bool(result.get("cancelled")) == (outcome != "complete")
                    assert "уже был доставлен" not in result["content"]
                assert [r["content"] for r in await reopen(ui, parent) if r.get("role") == "assistant"] == answers
                assert sum(f.get("done") is True and f.get("request_id") == "first" for f in ui.frames) == 1
                assert sorted(calls) == sorted([SOL, ASTRA])
                submit(ui, parent, "new")
                assert "SYNTHETIC_REVIEW_" + ASTRA in await completed(ui, parent, "new")
            finally:
                await close(ui, transport)
        assert sorted(calls) == sorted([SOL, ASTRA] * 2)

    asyncio.run(exercise())


def test_team_concurrent_resend_does_not_queue_another_turn(desktop, monkeypatch):
    waiting, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        model = json.loads(request.content)["model"]
        calls.append(model)
        if model == ASTRA:
            waiting.set()
            await release.wait()
        return event("SYNTHETIC_REVIEW_" + model)

    parent, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "active")
            await asyncio.wait_for(waiting.wait(), 5)
            submit(ui, parent, "active")
            submit(ui, parent, "new")
            queue = await ui.wait_frame(lambda f: any(row["request_id"] == "new" for row in f.get("queue", [])),
                                        type="inbox")
            assert [r["request_id"] for r in queue["queue"]] == ["new"]
            release.set()
            await completed(ui, parent, "active")
            await completed(ui, parent, "new")
            assert sum(f.get("done") is True and f.get("request_id") == "active" for f in ui.frames) == 1
        finally:
            release.set()
            await close(ui, transport)

    asyncio.run(exercise())
    assert sorted(calls) == sorted([SOL, ASTRA] * 2)


@pytest.mark.parametrize("outcome", ["complete", "cancelled", "interrupted"])
def test_active_team_retry_delivers_only_its_result_to_new_connection(desktop, monkeypatch, tmp_path, outcome):
    waiting, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        model = json.loads(request.content)["model"]
        calls.append(model)
        if model == ASTRA:
            waiting.set()
            await release.wait()
        return event("SYNTHETIC_REVIEW_" + model)

    parent, _ = stand(desktop, monkeypatch, respond)
    wrong_cwd = tmp_path / "other-project"
    wrong_cwd.mkdir()
    sid = parent.session_id

    async def ping(ui):
        ui.incoming.put_nowait(dict(type="ping"))
        await ui.wait_frame(lambda frame: "uptime_seconds" in frame)

    async def exercise():
        owner, owner_task = await connect(desktop)
        retry, retry_task = await connect(desktop)
        wrong, wrong_task = await connect(desktop)
        try:
            submit(owner, parent, "active")
            await asyncio.wait_for(waiting.wait(), 5)
            submit(retry, parent, "active")
            submit(retry, parent, "active")
            wrong.incoming.put_nowait(dict(type="task", id="active", session_id=sid,
                                          cwd=str(wrong_cwd), prompt="SYNTHETIC_OTHER"))
            await ping(retry)
            await ping(wrong)
            await desktop._broadcast(sid, dict(type="synthetic_unrelated", session_id=sid))
            if outcome == "cancelled":
                owner.incoming.put_nowait(dict(type="cancel", session_id=sid))
            elif outcome == "interrupted":
                await close(owner, owner_task)
            else:
                release.set()
            terminal = await retry.wait_frame(done=True, request_id="active")
            assert terminal["team_outcome"] == outcome
            assert bool(terminal.get("cancelled")) == (outcome != "complete")
            if outcome == "complete":
                assert terminal["content"] == await completed(owner, parent, "active")
                assert "SYNTHETIC_REVIEW_" + ASTRA in terminal["content"]
            else:
                assert "SYNTHETIC_REVIEW_" not in terminal["content"]
            submit(retry, parent, "active")
            await ping(retry)
            assert [frame for frame in retry.frames if frame.get("session_id")] == [terminal]
            assert not [frame for frame in wrong.frames if frame.get("session_id")]
            assert desktop._inbox_queue(parent) == []
        finally:
            release.set()
            for ui, task in [(owner, owner_task), (retry, retry_task), (wrong, wrong_task)]:
                if not task.done():
                    await close(ui, task)

    asyncio.run(exercise())
    assert sorted(calls) == sorted([SOL, ASTRA])
