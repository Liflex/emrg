"""Private inbox ordering through synthetic native connections and provider transport."""
import asyncio
import json

import pytest

from emrg.fork.persona_context import PRIVATE_REPLY
from tests.test_fork_native import desktop
from tests.test_fork_persona_context import SOUL, event, stand
from tests.test_fork_team_review import connect, submit


@pytest.mark.parametrize("change", ["connected", "disconnect", "opt_out", "route_change"])
def test_queued_private_requests_keep_separate_turns(desktop, tmp_path, monkeypatch, change):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        body = json.loads(request.content)
        wire = json.dumps(body)
        prompts = [i for i in range(1, 5) if f"FIFO_QUESTION_{i}" in wire]
        calls.append((request.url.host, SOUL in wire, prompts))
        if len(calls) == 1:
            entered.set()
            await release.wait()
        return event(f"FIFO_ANSWER_{prompts[-1]}")

    monkeypatch.setattr(desktop, "_mail_identity", lambda: ("synthetic", "test", ""))
    runtime, session, observer, _ = stand(desktop, tmp_path, monkeypatch, respond)
    sid = session.session_id

    async def exercise():
        a, a_task = await connect(desktop)
        b, b_task = await connect(desktop)
        connections = [(a, a_task), (b, b_task)]
        try:
            submit(a, session, "r1", "FIFO_QUESTION_1")
            await asyncio.wait_for(entered.wait(), 5)
            for index, sender in [(2, b), (3, a), (4, a)]:
                rid = f"r{index}"
                submit(sender, session, rid, f"FIFO_QUESTION_{index}")
                await sender.wait_frame(
                    lambda frame: any(row["request_id"] == rid for row in frame.get("queue", [])),
                    type="inbox",
                )
            if change == "disconnect":
                b.incoming.put_nowait(None)
                await asyncio.wait_for(b_task, 5)
                # Another authenticated connection cannot claim the pending row by replaying its ID.
                new_b, new_b_task = await connect(desktop)
                connections.append((new_b, new_b_task))
                submit(new_b, session, "r2", "FIFO_QUESTION_2")
                await new_b.wait_frame(type="inbox")
            if change == "opt_out":
                center = runtime.persona
                status = center.handle(dict(action="status", sid=sid))
                result = center.handle(dict(action="configure", sid=sid, enabled=False, rid="fifo-disable",
                                            expected_generation=status["settings"]["generation"]))
                assert result["status"] == "ok"
            if change == "route_change":
                a.incoming.put_nowait(dict(type="set_model", model="beta / same", session_id=sid,
                                           cwd=str(session.cwd)))
                await a.wait_frame(type="session_model_set")
            release.set()
            async with asyncio.timeout(5):
                while desktop._session_busy.get(sid):
                    await asyncio.sleep(.01)
            frames = a.frames[:], b.frames[:], observer.frames[:]
            if change == "disconnect":
                submit(new_b, session, "r2", "FIFO_QUESTION_2")
                repeated = await new_b.wait_frame(done=True, request_id="r2")
                assert repeated["cancelled"] is True
                await new_b.wait_frame(type="turn_end")
            return frames
        finally:
            release.set()
            for socket, task in connections:
                if not task.done():
                    socket.incoming.put_nowait(None)
                    await task

    a_frames, b_frames, observer_frames = asyncio.run(exercise())
    dropped = change == "disconnect"
    private = change in ("connected", "disconnect")
    handled = [1, 3, 4] if dropped else [1, 2, 3, 4]
    assert calls == [
        ("beta.invalid" if change == "route_change" and index > 1 else "alpha.invalid",
         index == 1 or private, handled[:position + 1])
        for position, index in enumerate(handled)
    ]
    assert [frame["request_id"] for frame in observer_frames if frame.get("done")] == ["r1", "r2", "r3", "r4"]
    history = repr(session._read_history())
    if private:
        assert [(frame["request_id"], frame["content"]) for frame in a_frames if frame.get("private_reply")] == [
            (f"r{i}", f"FIFO_ANSWER_{i}") for i in (1, 3, 4)
        ]
        assert [frame["content"] for frame in b_frames if frame.get("private_reply")] == (
            [] if dropped else ["FIFO_ANSWER_2"]
        )
        assert "FIFO_ANSWER_" not in repr(observer_frames) + history
        assert PRIVATE_REPLY in history
    else:
        assert not any(frame.get("private_reply") for frame in a_frames + b_frames + observer_frames)
        assert all(f"FIFO_ANSWER_{i}" in history for i in (2, 3, 4))
    if dropped:
        cancellation = next(frame for frame in observer_frames if frame.get("done") and frame["request_id"] == "r2")
        assert cancellation["cancelled"] is True
        assert any(frame.get("request_id") == "r2" and frame.get("error") for frame in observer_frames)
        assert sum(row.get("type") == "private_queue_cancelled" for row in session._read_history()) == 1
        assert "FIFO_QUESTION_2" not in history
        assert "FIFO_QUESTION_2" in [row["text"] for row in session.read_input_history()]
    assert desktop._inbox_queue(session) == []


def test_ordinary_queue_batches_only_before_the_next_private_request(desktop, tmp_path, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        body = json.loads(request.content)
        wire = json.dumps(body)
        if SOUL not in wire:
            assert "MIXED_ANSWER_1" not in wire
        calls.append((SOUL in wire, [i for i in range(1, 5) if f"MIXED_QUESTION_{i}" in wire]))
        if len(calls) == 1:
            entered.set()
            await release.wait()
        return event(f"MIXED_ANSWER_{len(calls)}")

    monkeypatch.setattr(desktop, "_mail_identity", lambda: ("synthetic", "test", ""))
    _, session, observer, _ = stand(desktop, tmp_path, monkeypatch, respond)

    async def exercise():
        owner, owner_task = await connect(desktop)
        try:
            submit(owner, session, "r1", "MIXED_QUESTION_1")
            await asyncio.wait_for(entered.wait(), 5)
            for index in (2, 3, 4):
                rid = f"r{index}"
                submit(owner, session, rid, f"MIXED_QUESTION_{index}", input_history=index == 4)
                await owner.wait_frame(
                    lambda frame: any(row["request_id"] == rid for row in frame.get("queue", [])),
                    type="inbox",
                )
            release.set()
            await owner.wait_frame(done=True, request_id="r4", private_reply=True)
            async with asyncio.timeout(5):
                while desktop._session_busy.get(session.session_id):
                    await asyncio.sleep(.01)
        finally:
            release.set()
            owner.incoming.put_nowait(None)
            await owner_task

    asyncio.run(exercise())
    assert calls == [(True, [1]), (False, [1, 2, 3]), (True, [1, 2, 3, 4])]
    assert [(frame["request_id"], frame["content"]) for frame in observer.frames if frame.get("done")] == [
        ("r1", PRIVATE_REPLY), ("r2", "MIXED_ANSWER_2"), ("r4", PRIVATE_REPLY)
    ]
