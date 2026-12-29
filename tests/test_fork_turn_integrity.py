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
from emrg.server import inbox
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


@pytest.mark.parametrize("resume_idle", [False, True], ids=["named-idle", "view-idle"])
def test_cancel_of_idle_chat_keeps_running_chat(desktop, monkeypatch, resume_idle):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        assert json.loads(request.content)["stream"]
        calls.append("ordinary")
        entered.set()
        await release.wait()
        return event("synthetic answer")

    active, _ = stand(desktop, monkeypatch, respond)
    idle = desktop._get_or_create_session("idle-chat", active.cwd)
    idle.append_message(dict(role="user", content="synthetic idle history"))
    cwd = str(active.cwd)

    async def exercise():
        async with connection(desktop) as owner, connection(desktop) as watcher:
            try:
                submit(owner, active, "running", "synthetic active turn", tools=[])
                await asyncio.wait_for(entered.wait(), 5)
                watcher.incoming.put_nowait(dict(type="resume_session", session_id=active.session_id, cwd=cwd))
                assert "error" not in await watcher.wait_frame(type="resume_result")
                cancel = dict(type="cancel")
                if resume_idle:
                    owner.incoming.put_nowait(dict(type="resume_session", session_id=idle.session_id, cwd=cwd))
                    assert "error" not in await owner.wait_frame(type="resume_result")
                else:
                    cancel.update(session_id=idle.session_id, cwd=cwd)
                owner.incoming.put_nowait(cancel)
                owner.incoming.put_nowait(dict(type="ping"))
                await owner.wait_frame(type="pong")
                terminal_or_receipt = [
                    (f["session_id"], f.get("type"), f.get("cancelled"))
                    for f in owner.frames + watcher.frames
                    if f.get("type") == "cancelled" or f.get("done")
                ]
                assert terminal_or_receipt == []
                release.set()
                recipient = watcher if resume_idle else owner
                assert await completed(recipient, active, "running") == "synthetic answer"
                assert calls == ["ordinary"]
            finally:
                release.set()

    asyncio.run(exercise())


def test_named_active_cancel_from_peer_settles_ordinary_receipt(desktop, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        assert json.loads(request.content)["stream"]
        calls.append("ordinary")
        entered.set()
        await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)
    sid, cwd = session.session_id, str(session.cwd)

    async def exercise():
        async with connection(desktop) as owner, connection(desktop) as peer:
            try:
                submit(owner, session, "running", "synthetic active turn", tools=[])
                await asyncio.wait_for(entered.wait(), 5)
                peer.incoming.put_nowait(dict(type="cancel", session_id=sid, cwd=cwd))
                terminal = await owner.wait_frame(done=True, request_id="running")
                assert terminal.get("cancelled") and terminal["session_id"] == sid
                await owner.wait_frame(type="turn_end", session_id=sid)
                await peer.wait_frame(type="cancelled", session_id=sid)
                assert sum(f.get("type") == "cancelled" and f.get("session_id") == sid
                           for f in owner.frames) == 1
            finally:
                release.set()
        async with reopen(desktop, monkeypatch) as server, connection(server) as owner:
            submit(owner, session, "running", "synthetic retry", tools=[])
            await receipt(owner, "running", "cancelled")
            assert calls == ["ordinary"]

    asyncio.run(exercise())


def test_cancel_signals_the_child_without_interrupting_its_parent(desktop, monkeypatch):
    parent_entered, child_entered = asyncio.Event(), asyncio.Event()
    release_parent, release_child = asyncio.Event(), asyncio.Event()

    async def respond(request):
        body = json.loads(request.content)
        assert body["stream"]
        if "synthetic child turn" in body["messages"][-1]["content"]:
            child_entered.set()
            await release_child.wait()
            return event("synthetic child answer")
        parent_entered.set()
        await release_parent.wait()
        return event("synthetic parent answer")

    parent, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as owner, connection(desktop) as watcher:
            state = {}
            child = None
            try:
                submit(owner, parent, "parent", "synthetic parent turn", tools=[])
                await asyncio.wait_for(parent_entered.wait(), 5)
                child = asyncio.create_task(desktop._run_subagent_child(
                    parent_session_id=parent.session_id, parent_cwd=str(parent.cwd),
                    prompt="synthetic child turn", intent="", state=state, parent_tools=[],
                ))
                await asyncio.wait_for(child_entered.wait(), 5)
                sid = state["child"]
                signal = desktop._session_cancel[sid]
                assert sid not in desktop._session_turn_task
                child_cwd = desktop._session_task_cwds[sid]
                watcher.incoming.put_nowait(dict(type="resume_session", session_id=sid, cwd=child_cwd))
                assert "error" not in await watcher.wait_frame(type="resume_result")
                owner.incoming.put_nowait(dict(type="cancel", session_id=sid))
                owner.incoming.put_nowait(dict(type="ping"))
                await owner.wait_frame(type="pong")
                assert signal.is_set() and not child.done()
                assert not desktop._session_cancel[parent.session_id].is_set()
                assert not any(f.get("type") == "cancelled" for f in owner.frames + watcher.frames)
                release_child.set()
                terminal = await watcher.wait_frame(done=True, session_id=sid)
                assert terminal.get("cancelled") and terminal["content"] == ""
                assert "synthetic child answer" not in (await asyncio.wait_for(child, 5))["text"]
                release_parent.set()
                assert await completed(owner, parent, "parent") == "synthetic parent answer"
            finally:
                release_child.set()
                release_parent.set()
                if child is not None:
                    await asyncio.wait_for(child, 5)

    asyncio.run(exercise())


def test_check_cancel_rejects_reintroduced_connection_fallback(monkeypatch):
    assert asyncio.run(turn_checks.check_cancel())
    original = EmrgServer._cancel_target

    def broken(explicit, current, events, tasks, event, task):
        sid, found_event, found_task = original(explicit, current, events, tasks, event, task)
        return sid, found_event or event, found_task or task

    monkeypatch.setattr(EmrgServer, "_cancel_target", staticmethod(broken))
    assert not asyncio.run(turn_checks.check_cancel())


def test_check_cancel_detects_a_second_interrupt(monkeypatch):
    assert asyncio.run(turn_checks.check_cancel())
    original = EmrgServer._request_turn_cancel

    def interrupt_again(self, task, event):
        if task is None:
            return original(self, task, event)
        event.set()
        task.cancel()

    monkeypatch.setattr(EmrgServer, "_request_turn_cancel", interrupt_again)
    assert not asyncio.run(turn_checks.check_cancel())


def test_check_replay_rejects_reintroduced_duplicate_admission(monkeypatch):
    assert asyncio.run(turn_checks.check_replay())
    original = TurnReceipts.outcome

    def broken(self, scope, rid):
        outcome = original(self, scope, rid)
        return None if outcome == "completed" else outcome

    monkeypatch.setattr(TurnReceipts, "outcome", broken)
    assert not asyncio.run(turn_checks.check_replay())


def test_healthy_queue_check_does_not_log_synthetic_lock(caplog):
    assert asyncio.run(turn_checks.check_replay())
    assert "Could not remove discarded inbox rows" not in caplog.text


@pytest.mark.parametrize("defect", [
    "redelivery", "mixed_sandbox", "ignored_downgrade", "lost_drop", "count_hidden_row",
])
def test_check_replay_detects_broken_queue_guard(monkeypatch, defect):
    assert asyncio.run(turn_checks.check_replay())
    if defect == "redelivery":
        def allow_started(self, scope, rid):
            return self.outcome(scope, rid) in {None, "in_progress"}

        monkeypatch.setattr(TurnReceipts, "can_deliver", allow_started)
    elif defect == "mixed_sandbox":
        separate = native.DesktopServer._separate_turn

        def ignore_sandbox(self, row, *, session=None):
            return separate(self, row)

        monkeypatch.setattr(native.DesktopServer, "_separate_turn", ignore_sandbox)
    elif defect == "ignored_downgrade":
        monkeypatch.setattr(native.DesktopServer, "_restrict_ordinary_turns", lambda *args: None)
    elif defect == "count_hidden_row":
        partition = inbox._partition_touched
        monkeypatch.setattr(inbox, "_partition_touched", lambda pairs, _: partition(pairs, None))
    else:
        monkeypatch.setattr(native.DesktopServer, "_drop_touched", EmrgServer._drop_touched)
    assert not asyncio.run(turn_checks.check_replay())


@pytest.mark.parametrize("failures", [0, 1, 2])
@pytest.mark.parametrize("queued", [False, True])
def test_inbox_remove_failure_never_redelivers(desktop, monkeypatch, failures, queued):
    entered, release = asyncio.Event(), asyncio.Event()
    rounds, tools = [], []
    marker = "SYNTH_DELIVER_ONCE"
    original_tool = native.ProjectTool.execute
    original_remove = inbox.remove_row
    failed = []

    def remove(path, rid, **kwargs):
        if rid == "once" and len(failed) < failures:
            failed.append(rid)
            raise PermissionError("synthetic inbox lock")
        return original_remove(path, rid, **kwargs)

    async def execute(tool, args):
        tools.append(args["file_path"])
        return await original_tool(tool, args)

    async def respond(request):
        body = json.loads(request.content)
        messages = body["messages"]
        occurrences = sum(m["role"] == "user" and marker in str(m["content"]) for m in messages)
        rounds.append(occurrences)
        if queued and len(rounds) == 1:
            entered.set()
            await release.wait()
        if occurrences and not any(m["role"] == "tool" for m in messages):
            return event(finish="tool_calls", calls=[dict(
                index=0, id="read-once", type="function",
                function=dict(name="read", arguments=json.dumps(dict(file_path="fixture.txt"))),
            )])
        return event("synthetic answer")

    monkeypatch.setattr(inbox, "remove_row", remove)
    monkeypatch.setattr(native.ProjectTool, "execute", execute)
    session, _ = stand(desktop, monkeypatch, respond)
    (session.cwd / "fixture.txt").write_text("SYNTHETIC", encoding="utf-8")

    async def exercise():
        async with connection(desktop) as ui:
            try:
                root = "leading" if queued else "once"
                if queued:
                    submit(ui, session, root, "SYNTH_LEADING", tools=["read"])
                    await asyncio.wait_for(entered.wait(), 2)
                submit(ui, session, "once", marker, tools=["read"])
                if queued:
                    await ui.wait_frame(lambda f: any(row["request_id"] == "once"
                                                         for row in f.get("queue", [])), type="inbox")
                release.set()
                await completed(ui, session, root)
                submit(ui, session, "once", marker, tools=["read"])
                await receipt(ui, "once", "completed")
                assert sum(f.get("type") == "user_message" and f.get("request_id") == "once"
                           for f in ui.frames) == 1
                assert rounds == ([0, 1, 1] if queued else [1, 1])
                assert tools == ["fixture.txt"]
                assert len(failed) == failures
            finally:
                release.set()

    asyncio.run(exercise())


@pytest.mark.parametrize("widen_while_waiting, legacy", [(False, False), (True, False), (True, True)])
def test_read_only_request_runs_in_separate_read_only_turn(
        desktop, monkeypatch, widen_while_waiting, legacy):
    entered, release = asyncio.Event(), asyncio.Event()
    saw_second, tool_tiers = [], []
    original_tool = native.ProjectTool.execute

    async def execute(tool, args):
        tool_tiers.append(args.get("sandbox"))
        return await original_tool(tool, args)

    async def respond(request):
        messages = json.loads(request.content)["messages"]
        saw_second.append("SYNTH_READ_ONLY" in str(messages))
        if len(saw_second) == 1:
            entered.set()
            await release.wait()
        if saw_second[-1] and not any(m["role"] == "tool" for m in messages):
            return event(finish="tool_calls", calls=[dict(
                index=0, id="write-check", type="function",
                function=dict(name="write", arguments=json.dumps(dict(
                    file_path="CHECK.txt", content="synthetic",
                ))),
            )])
        return event("synthetic answer")

    monkeypatch.setattr(native.ProjectTool, "execute", execute)
    session, _ = stand(desktop, monkeypatch, respond)
    session.set_sandbox("workspace-write")

    async def exercise():
        async with connection(desktop) as ui:
            async def set_tier(mode):
                ui.incoming.put_nowait(dict(type="set_sandbox", mode=mode,
                                            session_id=session.session_id, cwd=str(session.cwd)))
                await ui.wait_frame(type="sandbox_set", mode=mode)

            try:
                submit(ui, session, "writer", "SYNTH_WRITER", tools=["write"], sandbox="workspace-write")
                await asyncio.wait_for(entered.wait(), 2)
                await ui.wait_frame(type="turn_start", sandbox="workspace-write")
                await set_tier("read-only")
                if legacy:
                    assert inbox.append_row(inbox.inbox_path(session.dir_path), dict(
                        request_id="reader", prompt="SYNTH_READ_ONLY", sandbox="read-only",
                        tools=["write"], input_history=True, owner_input=True, touched=True,
                        **desktop._inbox_row_addresses(session),
                    ))
                    await desktop._broadcast_inbox(session)
                else:
                    submit(ui, session, "reader", "SYNTH_READ_ONLY", tools=["write"], sandbox="read-only")
                await ui.wait_frame(lambda f: any(row["request_id"] == "reader"
                                                     for row in f.get("queue", [])), type="inbox")
                if widen_while_waiting:
                    await set_tier("workspace-write")
                release.set()
                await completed(ui, session, "writer")
                assert not (session.cwd / "CHECK.txt").exists()
                await ui.wait_frame(type="turn_start", sandbox="read-only")
                await completed(ui, session, "reader")
                assert saw_second == [False, True, True]
                assert tool_tiers == ["read-only"]
                assert not (session.cwd / "CHECK.txt").exists()
            finally:
                release.set()

    asyncio.run(exercise())


def test_queued_request_gets_its_own_tool_list(desktop, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    rounds = []

    async def respond(request):
        body = json.loads(request.content)
        rounds.append(("SYNTH_NO_TOOLS" in str(body["messages"]),
                       [tool["function"]["name"] for tool in body.get("tools") or []]))
        if len(rounds) == 1:
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as ui:
            try:
                submit(ui, session, "first", "SYNTH_FIRST", tools=["read"])
                await asyncio.wait_for(entered.wait(), 2)
                submit(ui, session, "second", "SYNTH_NO_TOOLS", tools=[])
                await ui.wait_frame(lambda f: any(row["request_id"] == "second"
                                                     for row in f.get("queue", [])), type="inbox")
                release.set()
                await completed(ui, session, "first")
                await completed(ui, session, "second")
                assert rounds == [(False, ["read"]), (True, [])]
            finally:
                release.set()

    asyncio.run(exercise())


def test_clean_end_preserves_ordinary_message_waiting_for_wake(desktop, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    rounds = []

    async def respond(request):
        rounds.append(str(json.loads(request.content)["messages"]))
        if len(rounds) == 1:
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as ui:
            try:
                submit(ui, session, "first", "SYNTH_FIRST", tools=["read"])
                await asyncio.wait_for(entered.wait(), 2)
                queued = desktop._inbox_offer(
                    session, request_id="sleeping", prompt="SYNTH_SLEEPING", host_input=True,
                    sender=desktop._host_sender_address(), recipient="synthetic", tools=[],
                )
                assert queued["queued"]
                release.set()
                await completed(ui, session, "first")
                scope = receipt_scope(session.dir_path.resolve())
                assert desktop._turn_receipts.outcome(scope, "sleeping") == "in_progress"
                assert [row["request_id"] for row in desktop._inbox_queue(session)] == ["sleeping"]
                submit(ui, session, "wake", "SYNTH_WAKE", tools=["read"])
                await completed(ui, session, "sleeping")
                await completed(ui, session, "wake")
                assert ["SYNTH_SLEEPING" in body for body in rounds] == [False, True, True]
            finally:
                release.set()

    asyncio.run(exercise())


@pytest.mark.parametrize("action", ["clear_session", "withdraw_message"])
def test_discarded_waiting_request_is_cancelled(desktop, monkeypatch, action):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        calls.append(json.loads(request.content)["messages"])
        entered.set()
        await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as peer:
            try:
                submit(ui, session, "first", "SYNTH_FIRST", tools=[])
                await asyncio.wait_for(entered.wait(), 2)
                submit(ui, session, "waiting", "SYNTH_WAITING", tools=[])
                await ui.wait_frame(lambda f: any(row["request_id"] == "waiting"
                                                     for row in f.get("queue", [])), type="inbox")
                submit(peer, session, "waiting", "SYNTH_RETRY", tools=[])
                await peer.wait_frame(type="task_replay", request_id="waiting")
                ui.incoming.put_nowait(dict(type=action, request_id="waiting",
                                            session_id=session.session_id, cwd=str(session.cwd)))
                await ui.wait_frame(type="clear_result" if action == "clear_session" else "inbox_withdrawn")
                release.set()
                await completed(ui, session, "first")
                submit(ui, session, "waiting", "SYNTH_RETRY", tools=[])
                await receipt(ui, "waiting", "cancelled")
                await receipt(peer, "waiting", "cancelled")
                assert not desktop._turn_receipts.live
                assert len(calls) == 1
            finally:
                release.set()

        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, session, "waiting", "SYNTH_RETRY", tools=[])
            await receipt(ui, "waiting", "cancelled")
        assert len(calls) == 1

    asyncio.run(exercise())


def test_stale_session_save_preserves_owner_sandbox(desktop, monkeypatch):
    session, _ = stand(desktop, monkeypatch, lambda _: event("synthetic answer"))
    session.set_sandbox("workspace-write")
    stale = Session.load(session.session_id, session.cwd)
    session.set_sandbox("read-only")
    stale.append_message({"role": "user", "content": "synthetic"})
    stale.rename("synthetic title")
    assert Session.load(session.session_id, session.cwd).sandbox == "read-only"


@pytest.mark.parametrize("separate,upgrade", [(False, False), (True, False), (True, True)])
def test_downgrade_restricts_active_and_waiting_writes(desktop, monkeypatch, separate, upgrade):
    entered, release = asyncio.Event(), asyncio.Event()
    tool_tiers = []
    original = native.ProjectTool.execute

    async def execute(tool, args):
        tool_tiers.append(args["sandbox"])
        return await original(tool, args)

    async def respond(request):
        messages = json.loads(request.content)["messages"]
        if not entered.is_set():
            entered.set()
            await release.wait()
            target = "active"
        elif "SYNTH_WAITING" in str(messages) and not any(
                row["role"] == "tool" and row.get("tool_call_id") == "waiting" for row in messages):
            target = "waiting"
        else:
            return event("synthetic answer")
        return event(finish="tool_calls", calls=[dict(
            index=0, id=target, type="function", function=dict(
                name="write", arguments=json.dumps(dict(
                    file_path=target + ".txt", content="synthetic",
                )),
            ),
        )])

    monkeypatch.setattr(native.ProjectTool, "execute", execute)
    stand(desktop, monkeypatch, respond)
    project = desktop.runtime.repo.parent / "project"
    project.mkdir()
    session = desktop._get_or_create_session("owner-test", project)
    session.set_sandbox("workspace-write")

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as peer:
            async def set_tier(mode):
                ui.incoming.put_nowait(dict(type="set_sandbox", mode=mode,
                                            session_id=session.session_id, cwd=str(project)))
                await ui.wait_frame(type="sandbox_set", mode=mode)

            try:
                submit(ui, session, "active", "SYNTH_ACTIVE", tools=["write"])
                await asyncio.wait_for(entered.wait(), 2)
                submit(ui, session, "waiting", "SYNTH_WAITING",
                       tools=["read", "write"] if separate else ["write"])
                await ui.wait_frame(lambda f: any(row["request_id"] == "waiting"
                                                     for row in f.get("queue", [])), type="inbox")
                submit(peer, session, "waiting", "SYNTH_RETRY", tools=[])
                await peer.wait_frame(type="task_replay", request_id="waiting")
                await set_tier("read-only")
                if upgrade:
                    await set_tier("workspace-write")
                release.set()
                await completed(ui, session, "active")
                await receipt(peer, "waiting", "completed")
            finally:
                release.set()

        assert tool_tiers == ["read-only", "read-only"]
        assert not list(project.glob("*.txt"))
        expected = "workspace-write" if upgrade else "read-only"
        async with reopen(desktop, monkeypatch) as server:
            assert server._get_or_create_session(session.session_id, project).sandbox == expected

    asyncio.run(exercise())


@pytest.mark.parametrize("repeated", [False, True])
def test_cancelled_waiting_request_cannot_replay_after_drop_failure(desktop, monkeypatch, caplog, repeated):
    entered, release = asyncio.Event(), asyncio.Event()
    sending, terminal_release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        calls.append(str(json.loads(request.content)["messages"]))
        entered.set()
        await release.wait()
        return event("synthetic answer")

    def locked(*args, **kwargs):
        raise PermissionError("synthetic inbox lock")

    session, _ = stand(desktop, monkeypatch, respond)
    other = desktop._get_or_create_session("unrelated", session.cwd)
    other_scope = receipt_scope(other.dir_path.resolve())
    original_send = desktop._send

    async def hold_terminal(ws, frame):
        if repeated and frame.get("done") and frame.get("request_id") == "active":
            sending.set()
            await terminal_release.wait()
        await original_send(ws, frame)

    monkeypatch.setattr(desktop, "_send", hold_terminal)
    desktop._inbox_offer(
        other, request_id="waiting", prompt="SYNTH_OTHER", host_input=True,
        sender=desktop._host_sender_address(), recipient="synthetic", tools=[],
    )

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as peer:
            try:
                submit(ui, session, "active", "SYNTH_ACTIVE", tools=[])
                await asyncio.wait_for(entered.wait(), 2)
                submit(ui, session, "waiting", "SYNTH_WAITING", tools=["read"])
                await ui.wait_frame(lambda f: any(row["request_id"] == "waiting"
                                                     for row in f.get("queue", [])), type="inbox")
                submit(peer, session, "waiting", "SYNTH_RETRY", tools=[])
                await peer.wait_frame(type="task_replay", request_id="waiting")
                with monkeypatch.context() as patch:
                    patch.setattr(inbox, "drop_touched", locked)
                    ui.incoming.put_nowait(dict(type="cancel", session_id=session.session_id))
                    if repeated:
                        await asyncio.wait_for(sending.wait(), 2)
                        scope = receipt_scope(session.dir_path.resolve())
                        assert desktop._turn_receipts.outcome(scope, "waiting") == "cancelled"
                        peer.incoming.put_nowait(dict(type="cancel", session_id=session.session_id))
                        await ui.wait_frame(type="cancelled")
                        terminal_release.set()
                        terminal = await ui.wait_frame(done=True, request_id="active")
                        assert terminal["cancelled"]
                        await ui.wait_frame(type="turn_end")
                    await ui.wait_frame(type="cancelled")
                    assert desktop._turn_receipts.outcome(other_scope, "waiting") == "in_progress"
                    release.set()
                    submit(ui, session, "next", "SYNTH_NEXT", tools=[])
                    await completed(ui, session, "next")
                    assert not any("SYNTH_WAITING" in call for call in calls)
                    await receipt(peer, "waiting", "cancelled")
                    assert sum(frame.get("done") is True and frame.get("request_id") == "waiting"
                               for frame in peer.frames) == 1
                    assert not any(row["request_id"] == "waiting"
                                   for row in desktop._inbox_queue(session))
                    assert any(row["request_id"] == "waiting"
                               for row in inbox.read_rows(inbox.inbox_path(session.dir_path)))
            finally:
                release.set()
                terminal_release.set()

        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, session, "waiting", "SYNTH_RETRY", tools=[])
            await receipt(ui, "waiting", "cancelled")
            submit(ui, session, "after-reopen", "SYNTH_REOPEN", tools=[])
            await completed(ui, session, "after-reopen")
        assert len(calls) == 3 and not any("SYNTH_WAITING" in call for call in calls)
        assert "Could not remove discarded inbox rows" in caplog.text

    asyncio.run(exercise())


@pytest.mark.parametrize("busy", [False, True])
def test_sqlite_admission_failure_reports_retryable_rejection(desktop, monkeypatch, busy):
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def respond(_):
        calls.append("provider")
        if busy and len(calls) == 1:
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        db = desktop.runtime.db
        async with connection(desktop) as ui, connection(desktop) as observer:
            try:
                if busy:
                    submit(ui, session, "active", "SYNTH_ACTIVE", tools=[])
                    await asyncio.wait_for(entered.wait(), 2)
                observer.incoming.put_nowait(dict(type="resume_session", session_id=session.session_id,
                                                  cwd=str(session.cwd)))
                await observer.wait_frame(type="resume_result")
                db.execute("""CREATE TRIGGER reject_test BEFORE INSERT ON ordinary_turn_receipts
                               BEGIN SELECT RAISE(ABORT, 'synthetic'); END""")
                submit(ui, session, "first", "SYNTH_FIRST", tools=[])
                frame = await receipt(ui, "first", "admission_failed")
                assert frame["type"] == "task_rejected" and frame["error"]
                assert frame["session_id"] == session.session_id
                assert len(calls) == int(busy)
                assert desktop._inbox_queue(session) == []
                assert desktop._turn_receipts.outcome(
                    receipt_scope(session.dir_path.resolve()), "first") is None
                assert not any(f.get("request_id") == "first" for f in observer.frames)
                assert bool(desktop._session_busy.get(session.session_id)) == busy
                db.execute("DROP TRIGGER reject_test")
                db.commit()
                if busy:
                    release.set()
                    assert await completed(ui, session, "active") == "synthetic answer"
            finally:
                release.set()
        async with reopen(desktop, monkeypatch) as server, connection(server) as ui:
            submit(ui, session, "first", "SYNTH_FIRST", tools=[])
            await completed(ui, session, "first")
            assert calls == ["provider"] * (1 + busy)

    asyncio.run(exercise())


def test_combined_request_receives_own_terminal_without_retry(desktop, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def respond(request):
        calls.append(json.loads(request.content)["messages"])
        if len(calls) == 1:
            entered.set()
            await release.wait()
        return event("synthetic answer")

    session, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        async with connection(desktop) as ui, connection(desktop) as observer:
            try:
                submit(ui, session, "root", "SYNTH_LEADING", tools=[])
                await asyncio.wait_for(entered.wait(), 2)
                observer.incoming.put_nowait(dict(type="resume_session", session_id=session.session_id,
                                                  cwd=str(session.cwd)))
                await observer.wait_frame(type="resume_result")
                submit(ui, session, "absorbed", "SYNTH_ABSORBED", tools=[])
                await ui.wait_frame(lambda f: any(row["request_id"] == "absorbed"
                                                  for row in f.get("queue", [])), type="inbox")
                release.set()
                assert await completed(ui, session, "root") == "synthetic answer"
                assert len(calls) == 2 and "SYNTH_ABSORBED" in json.dumps(calls[-1])
                done, = [frame for frame in ui.frames
                         if frame.get("done") and frame.get("request_id") == "absorbed"]
                assert done["request_outcome"] == "completed" and done["content"] == ""
                assert not any(f.get("done") and f.get("request_id") == "absorbed"
                               for f in observer.frames)
            finally:
                release.set()

    asyncio.run(exercise())
    assert len(calls) == 2 and "SYNTH_ABSORBED" in json.dumps(calls[-1])
