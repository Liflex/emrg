import asyncio
from contextlib import asynccontextmanager, closing
import json
from types import SimpleNamespace

import httpx
import pytest

from emrg.fork import native, turn_checks
from emrg.fork.activity import Activity
from emrg.fork.profiles import Profiles
from emrg.fork.secrets import Vault
from emrg.fork.state import open_state
from emrg.fork.turn_receipts import TurnReceipts, receipt_scope
from emrg.server.daemon import EmrgServer
from emrg.session import Session
from tests.test_fork_native import desktop
from tests.test_fork_persona_context import event
from tests.test_fork_team_review import COMMAND, completed, connect, stand, submit


@asynccontextmanager
async def connection(server):
    ui, handler = await connect(server)
    try:
        yield ui
    finally:
        ui.incoming.put_nowait(None)
        await asyncio.wait_for(handler, 5)
        async with asyncio.timeout(5):
            server.sync_activity()
            while server.runtime.activity.live:
                await asyncio.sleep(.005)
                server.sync_activity()


@asynccontextmanager
async def reopen(desktop, monkeypatch):
    old = desktop.runtime
    with closing(open_state(old.root, "local")) as db:
        runtime = SimpleNamespace(**(vars(old) | dict(
            db=db, profiles=Profiles(db, Vault(old.root / "keys")), activity=Activity())))
        server = native.DesktopServer(runtime)
        monkeypatch.setattr(server, "_mail_identity", lambda: ("test", "test", ""))
        try:
            yield server
        finally:
            await server.llm.close()


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    async def reject(*_args, **_kwargs):
        pytest.fail("The turn integrity fixture cannot use real HTTP")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)


async def receipt(ui, rid, outcome):
    frame = await ui.wait_frame(done=True, request_id=rid)
    assert frame["request_outcome"] == outcome
    assert frame["content"] == "" and not frame.get("timestamp")
    return frame


def test_retry_after_reopen_keeps_tool_history_and_scope(desktop, monkeypatch, tmp_path):
    rounds, tools, auxiliary = [], [], []
    prompt = "SYNTHETIC_ORDINARY_REQUEST"
    answer = "SYNTHETIC_ORIGINAL_REPLY"
    original = native.ProjectTool.execute

    async def counted_tool(tool, args):
        tools.append(args["file_path"])
        return await original(tool, args)

    monkeypatch.setattr(native.ProjectTool, "execute", counted_tool)

    async def respond(request):
        body = json.loads(request.content)
        if not body.get("stream"):
            auxiliary.append("synthetic")
            return httpx.Response(200, json=dict(choices=[dict(message=dict(content="[]"))]))
        messages = body["messages"]
        rounds.append(messages)
        if len(rounds) % 2 == 0:
            assert any(row["role"] == "tool" for row in messages)
            return event(answer)
        return event(finish="tool_calls", calls=[{
            "index": 0, "id": "read-1", "type": "function",
            "function": {"name": "read", "arguments": json.dumps({"file_path": "fixture.txt"})},
        }])

    session, _ = stand(desktop, monkeypatch, respond)
    (session.cwd / "fixture.txt").write_text("SYNTHETIC_TOOL_DATA", encoding="utf-8")
    other_cwd = tmp_path / "other"
    other_cwd.mkdir()
    (other_cwd / "fixture.txt").write_text("OTHER_SYNTHETIC_TOOL_DATA", encoding="utf-8")
    other = desktop._get_or_create_session("other-chat", other_cwd)
    wrong = SimpleNamespace(session_id=session.session_id, cwd=other_cwd)

    async def exercise():
        async with connection(desktop) as ui:
            submit(ui, wrong, "same-id", prompt, tools=["read"])
            await ui.wait_frame(lambda f: "Рабочая папка" in f.get("error", ""))
            submit(ui, session, "same-id", prompt, tools=["read"])
            assert await completed(ui, session, "same-id") == answer
        before_history = session._history_path.read_bytes()
        before_recall = session._input_history_path().read_bytes()
        before_auxiliary = len(auxiliary)
        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, session, "same-id", COMMAND, tools=["read"])
            await receipt(ui, "same-id", "completed")
            assert all(answer not in json.dumps(frame) for frame in ui.frames)
            assert (len(rounds), len(tools)) == (2, 1)
            assert len(auxiliary) == before_auxiliary
            assert session._history_path.read_bytes() == before_history
            assert session._input_history_path().read_bytes() == before_recall
            submit(ui, session, "fresh-id", prompt, tools=["read"])
            assert await completed(ui, session, "fresh-id") == answer
            submit(ui, other, "same-id", prompt, tools=["read"])
            assert await completed(ui, other, "same-id") == answer
        assert (len(rounds), len(tools)) == (6, 3)
        session._history_path.write_text("", encoding="utf-8")
        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, session, "same-id", prompt, tools=["read"])
            await receipt(ui, "same-id", "completed")
        assert (len(rounds), len(tools)) == (6, 3)

    asyncio.run(exercise())


@pytest.mark.parametrize("stop", [False, True])
def test_concurrent_active_and_queued_retries(desktop, monkeypatch, stop):
    entered, release = asyncio.Event(), asyncio.Event()
    prompts = []

    async def respond(request):
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json=dict(choices=[dict(message=dict(content="[]"))]))
        messages = body["messages"]
        prompts.append(json.dumps(messages))
        if len(prompts) == 1:
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as first, connection(desktop) as peer:
            try:
                submit(first, session, "active", "SYNTH_FIRST", tools=[])
                await asyncio.wait_for(entered.wait(), 5)
                submit(first, session, "queued", "SYNTH_SECOND", tools=[])
                await first.wait_frame(lambda f: any(row["request_id"] == "queued"
                                                     for row in f.get("queue", [])), type="inbox")
                for rid in ("active", "queued", "queued"):
                    submit(peer, session, rid, "SYNTH_MISDIRECTED_RETRY", tools=[])
                    await peer.wait_frame(type="task_replay", request_id=rid, request_outcome="in_progress")
                if stop:
                    first.incoming.put_nowait(dict(type="cancel"))
                else:
                    release.set()
                terminal = [await peer.wait_frame(done=True) for _ in range(2)]
                assert {f["request_id"] for f in terminal} == {"active", "queued"}
                assert all(f["request_outcome"] == ("cancelled" if stop else "completed")
                           and f["content"] == "" for f in terminal)
                assert sum(f.get("done") is True for f in peer.frames) == 2
                assert not any(f.get("type") == "user_message" for f in peer.frames)
                assert len(prompts) == (1 if stop else 2)
                assert "SYNTH_FIRST" in prompts[0]
                if not stop:
                    assert "SYNTH_SECOND" in prompts[1]
                assert all("SYNTH_MISDIRECTED_RETRY" not in request for request in prompts)
            finally:
                release.set()

    asyncio.run(exercise())


def test_failed_legacy_and_lost_receipts_do_not_run_after_reopen(desktop, monkeypatch):
    calls = []

    async def respond(_):
        calls.append("provider")
        # An empty stop cannot count as a successful answer.
        return event()

    session, _ = stand(desktop, monkeypatch, respond)
    sid = session.session_id
    scope = receipt_scope(session.dir_path.resolve())

    async def exercise():
        async with connection(desktop) as ui:
            submit(ui, session, "failed", "SYNTH_FAIL", tools=[])
            failed = await ui.wait_frame(done=True, request_id="failed")
            assert not failed.get("timestamp")
            await ui.wait_frame(type="turn_end", session_id=sid)
        # Synthetic crash boundaries: admitted before inbox write, and admitted
        # with an inbox row left behind. The stale row must never wake on fresh work.
        assert desktop._turn_receipts.reserve(scope, "lost") is None
        assert desktop._turn_receipts.reserve(scope, "stale") is None
        address = desktop._inbox_row_addresses(session)
        desktop._inbox_offer(session, request_id="stale", prompt="SYNTH_STALE", wake=False,
                             sender=address["sender"], recipient=address["recipient"])
        session.append_message(dict(type="message", role="user", request_id="legacy",
                                    content="SYNTH_LEGACY"))
        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            for rid, outcome in (("failed", "failed"), ("lost", "interrupted"),
                                 ("stale", "interrupted"), ("legacy", "unknown")):
                submit(ui, session, rid, "SYNTH_RETRY", tools=[])
                await receipt(ui, rid, outcome)
            assert calls == ["provider"]
            submit(ui, session, "fresh", "SYNTH_FRESH", tools=[])
            await ui.wait_frame(done=True, request_id="fresh")
            await ui.wait_frame(type="turn_end", session_id=sid)
        assert calls == ["provider", "provider"]
        history = Session.load(sid, session.cwd).read_transcript()
        assert not any(row.get("request_id") in {"lost", "stale"} for row in history)

    asyncio.run(exercise())


def test_check_cancel_rejects_reintroduced_connection_fallback(monkeypatch):
    assert asyncio.run(turn_checks.check_cancel())
    original = EmrgServer._cancel_target

    def broken(explicit, current, events, tasks, event, task):
        sid, found_event, found_task = original(explicit, current, events, tasks, event, task)
        return sid, found_event or event, found_task or task

    monkeypatch.setattr(EmrgServer, "_cancel_target", staticmethod(broken))
    assert not asyncio.run(turn_checks.check_cancel())


def test_check_replay_rejects_reintroduced_duplicate_admission(monkeypatch):
    assert asyncio.run(turn_checks.check_replay())
    original = TurnReceipts.outcome

    def broken(self, scope, rid):
        outcome = original(self, scope, rid)
        return None if outcome == "completed" else outcome

    monkeypatch.setattr(TurnReceipts, "outcome", broken)
    assert not asyncio.run(turn_checks.check_replay())
