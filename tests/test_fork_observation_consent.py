"""Exercise observation consent through the ordinary chat paths with synthetic data."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import sqlite3
import threading
from types import SimpleNamespace

import httpx
import pytest

from emrg import sessions_index
from emrg.config import LlmConfig
from emrg.fork import initiative_runtime, observations
from emrg.fork.instance import Runtime
from emrg.fork.native import DesktopServer
from emrg.fork.routes import LocalClient, Route
from emrg.server import inbox
from emrg.session import ClearHistoryError, Session, _daily_archive_io_path
from emrg.tools.read_tool import ReadTool
from tests.test_fork_inbox_contract import deny_windows_replace, ping, watch
from tests.test_fork_initiative_runtime import configure
from tests.test_fork_persona_context import event
from tests.test_fork_team_review import connect, submit


_NOW = 1_800_000_000
_PROMPT = "synthetic-observation-prompt"
_PROVIDER_ERROR = "synthetic-provider-error"
_READ_CONTENT = "synthetic-file-content"
_READ_PATH = "synthetic-file.txt"
_CHAT = "synthetic-observation-chat"


@pytest.fixture
def stand(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    (root / "install.json").write_text(json.dumps({
        "format": 1, "repo": str(project), "initial": "a" * 40, "source": False,
    }), encoding="utf-8")
    monkeypatch.setenv("EMRG_FORK_HOME", str(root / "local"))
    monkeypatch.setattr(initiative_runtime, "clock", lambda: _NOW)
    monkeypatch.setattr(observations, "time", SimpleNamespace(time=lambda: _NOW))
    monkeypatch.setattr(DesktopServer, "_mail_identity", lambda _: ("synthetic", "desktop", ""))

    async def reject_network(*_args, **_kwargs):
        pytest.fail("Expected a synthetic transport")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_network)

    @asynccontextmanager
    async def open_controller(respond):
        def fake_client(route, _profiles):
            assert route.url == "https://synthetic.invalid/v1"
            client = LocalClient(LlmConfig(base_url=route.url, model=route.model))
            client._client = httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False)
            return client

        monkeypatch.setattr(Route, "client", fake_client)
        assert root.resolve().is_relative_to(tmp_path.resolve())
        assert sessions_index.sessions_index_path().resolve().is_relative_to(tmp_path.resolve())
        runtime = Runtime(root, 1)
        runtime.profiles.save(dict(id="synthetic", url="https://synthetic.invalid/v1", models=["model"]), "")
        runtime.profiles.select("default", "synthetic", "model")
        desktop = DesktopServer(runtime)
        runtime.session_cwd = desktop._canonical_session_cwd
        try:
            yield desktop
        finally:
            await runtime.initiative_runtime.close()
            await desktop.llm.close()
            runtime.db.close()

    return open_controller, SimpleNamespace(session_id=_CHAT, cwd=project)


@asynccontextmanager
async def connected(desktop):
    ui, task = await connect(desktop)
    try:
        yield ui
    finally:
        ui.incoming.put_nowait(None)
        await asyncio.wait_for(task, 5)


def set_mode(runtime, mode):
    assert configure(runtime, mode=mode)["status"] == "ok"


def episode_counts(runtime):
    rows = observations.recent(runtime.root)
    return {(r["component"], r["operation"], r["outcome"]): r["episodes"] for r in rows}


def assert_no_raw_contents(runtime):
    for path in (runtime.root / "local").glob("observations.sqlite3*"):
        data = path.read_bytes()
        for marker in (_PROMPT, _PROVIDER_ERROR, _READ_PATH, _READ_CONTENT, _CHAT, "synthetic.invalid"):
            assert marker.encode() not in data


def unauthorized():
    return httpx.Response(401, json={"error": {"message": _PROVIDER_ERROR}})


@pytest.mark.parametrize("mode", ["local", "off"])
def test_clear_read_denied(stand, mode):
    open_controller, chat = stand
    clear = dict(type="clear_session", session_id=chat.session_id, cwd=str(chat.cwd))
    expected_counts = {("storage", "history_clear", "error"): 1} if mode == "local" else {}

    async def reject_dispatch(_request):
        pytest.fail("Clearing must not call a provider")

    async def exercise():
        async with (
            open_controller(reject_dispatch) as desktop,
            connected(desktop) as requester,
            connected(desktop) as subscriber,
        ):
            set_mode(desktop.runtime, mode)
            session = desktop._get_or_create_session(chat.session_id, chat.cwd)
            session.append_message(dict(type="message", role="user", content=_PROMPT))
            await watch(requester, session)
            await watch(subscriber, session)
            subscriber.frames.clear()
            queue = inbox.inbox_path(session.dir_path)
            assert inbox.append_row(queue, dict(request_id="waiting", prompt=_PROMPT))
            archive = _daily_archive_io_path(session._daily_history_path())
            paths = (session._meta_path, session._history_path, archive, queue)
            before = {path: path.read_bytes() for path in paths}

            with deny_windows_replace(session._meta_path, share=0):
                with pytest.raises(PermissionError):
                    session._meta_path.read_bytes()
                requester.incoming.put_nowait(clear)
                assert await requester.wait_frame(type="clear_result") == {
                    "type": "clear_result", "session_id": chat.session_id, "ok": False,
                    "error": "Could not finish clearing the session. Reopen the session and try again.",
                }
                await ping(requester)
            assert subscriber.frames == []
            assert set(desktop._session_subscribers[chat.session_id]) == {requester, subscriber}
            assert {path: path.read_bytes() for path in paths} == before
            await asyncio.gather(*getattr(desktop, "_storage_observations", ()))
            assert episode_counts(desktop.runtime) == expected_counts
            assert_no_raw_contents(desktop.runtime)

            requester.incoming.put_nowait(clear)
            assert (await requester.wait_frame(type="clear_result"))["ok"] is True
            assert (await subscriber.wait_frame(type="inbox"))["dropped"] == 1
            assert not queue.exists()

        async with open_controller(reject_dispatch) as reopened:
            session = reopened._get_or_create_session(chat.session_id, chat.cwd)
            assert [row["content"] for row in session.read_transcript()] == ["[Session cleared]"]
            assert episode_counts(reopened.runtime) == expected_counts

    asyncio.run(exercise())


@pytest.mark.parametrize("mode", ["local", "off", "auto"])
def test_storage_failures_reach_only_local_observation_counts(stand, monkeypatch, mode):
    open_controller, chat = stand
    category_errors = ("history_view", "history_clear", "recall_save", "recall_list", "inbox_write")
    provider_calls = []
    events = []

    def failed(*_args, **_kwargs):
        raise OSError("synthetic-exception", str(chat.cwd))

    async def respond(request):
        provider_calls.append(request.url.host)
        return event("synthetic-answer")

    async def exercise():
        async with open_controller(respond) as desktop, connected(desktop) as ui:
            runtime = desktop.runtime
            if mode == "auto":
                runtime.profiles.select("background", "synthetic", "model")
                initiative = runtime.initiative_runtime
                assert initiative.handle(dict(action="configure", mode="auto",
                                              directions=["defect", "improvement", "capability"],
                                              routes=["synthetic / model"],
                                              route_snapshot=initiative.status()["route_snapshot"]))["status"] == "ok"
            elif mode == "local":
                set_mode(runtime, mode)
            desktop._get_or_create_session(chat.session_id, chat.cwd)
            original_observe = runtime.observe

            def observe(*args, **kwargs):
                events.append((args, kwargs))
                return original_observe(*args, **kwargs)

            monkeypatch.setattr(runtime, "observe", observe)

            async def command(kind, result):
                ui.incoming.put_nowait(dict(type=kind, session_id=chat.session_id, cwd=str(chat.cwd)))
                return await ui.wait_frame(type=result)

            with monkeypatch.context() as patch:
                patch.setattr(Session, "read_transcript", failed)
                assert (await command("list_history", "history_list"))["error"]
            with monkeypatch.context() as patch:
                def refuse_clear(_session):
                    raise ClearHistoryError("Synthetic clear refusal")

                patch.setattr(Session, "clear", refuse_clear)
                assert (await command("clear_session", "clear_result"))["ok"] is False
            with monkeypatch.context() as patch:
                patch.setattr(Session, "append_input_history", failed)
                patch.setattr(Session, "read_input_history", failed)
                submit(ui, chat, "synthetic-saved", _PROMPT, tools=[])
                assert (await ui.wait_frame(done=True, request_id="synthetic-saved"))["content"] == "synthetic-answer"
                await ui.wait_frame(type="turn_end", session_id=_CHAT)
                assert (await command("list_input_history", "input_history"))["error"]
            with monkeypatch.context() as patch:
                patch.setattr(inbox, "append_row", failed)
                submit(ui, chat, "synthetic-refused", _PROMPT, tools=[])
                refused = await ui.wait_frame(type="task_rejected", request_id="synthetic-refused")
                assert refused["done"] and refused["request_outcome"] == "interrupted"
            submit(ui, chat, "synthetic-refused", _PROMPT, tools=[])
            assert (await ui.wait_frame(type="task_rejected", request_id="synthetic-refused"))["done"]
            assert "entries" in await command("list_input_history", "input_history")
            await asyncio.gather(*getattr(desktop, "_storage_observations", ()))

            if mode == "auto":
                async def communicate():
                    return b'{"mode":"auto","pending":false}', b""

                async def collector(*_args, **_kwargs):
                    return SimpleNamespace(communicate=communicate, returncode=0)

                async def skip_self_checks():
                    pass

                with monkeypatch.context() as patch:
                    patch.setattr(asyncio, "create_subprocess_exec", collector)
                    patch.setattr(initiative, "_collect_self_checks", skip_self_checks)
                    await initiative._collect()

            status = runtime.initiative_runtime.status()
            expected = {} if mode == "off" else {("storage", op, "error"): 1 for op in category_errors}
            actual = {(row["component"], row["operation"], row["outcome"]): row["episodes"]
                      for row in status["observations"]}
            assert actual == expected
            assert not any(status["jobs"].values()) and status["calls"] == 0
            assert len(events) == len(expected)
            for args, kwargs in events:
                assert args in expected and kwargs == {"epoch": runtime.initiative_runtime.observation_epoch}
            assert_no_raw_contents(runtime)
            for path in (runtime.root / "local").glob("observations.sqlite3*"):
                assert b"synthetic-refused" not in path.read_bytes()
                assert b"synthetic-exception" not in path.read_bytes()
                assert str(chat.cwd).encode() not in path.read_bytes()
        async with open_controller(respond) as reopened:
            assert episode_counts(reopened.runtime) == expected

    asyncio.run(exercise())
    assert provider_calls == ["synthetic.invalid"]


@pytest.mark.parametrize("outcome", ["recorded", "revoked", "unavailable"])
def test_refused_waiting_task_does_not_wait_for_observation(stand, monkeypatch, outcome):
    open_controller, chat = stand

    async def exercise():
        loop = asyncio.get_running_loop()
        loop_thread = threading.get_ident()
        entered, release = asyncio.Event(), threading.Event()
        active, finish = asyncio.Event(), asyncio.Event()
        database = observations._database
        writes = []

        @contextmanager
        def delayed_database(root, mode="rw", **options):
            if mode == "rw" and threading.get_ident() != loop_thread:
                writes.append(mode)
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
                if outcome == "unavailable":
                    raise sqlite3.OperationalError("Synthetic observation write failure")
            with database(root, mode, **options) as db:
                yield db

        async def respond(_request):
            active.set()
            await finish.wait()
            return event("synthetic-answer")

        def refuse(*_args, **_kwargs):
            raise OSError("Synthetic inbox write failure")

        monkeypatch.setattr(observations, "_database", delayed_database)
        async with open_controller(respond) as desktop, connected(desktop) as ui:
            runtime = desktop.runtime
            set_mode(runtime, "local")
            submit(ui, chat, "synthetic-active", _PROMPT, tools=[])
            try:
                await asyncio.wait_for(active.wait(), 3)
                with monkeypatch.context() as patch:
                    patch.setattr(inbox, "append_row", refuse)
                    submit(ui, chat, "synthetic-refused", _PROMPT, tools=[])
                    await asyncio.wait_for(entered.wait(), 3)
                    terminal = await ui.wait_frame(type="task_rejected", request_id="synthetic-refused")
                    assert terminal["done"] and terminal["request_outcome"] == "interrupted"
                assert desktop._session_busy.get(_CHAT)
                if outcome == "revoked":
                    set_mode(runtime, "off")
                    set_mode(runtime, "local")
            finally:
                release.set()
                finish.set()
            assert (await ui.wait_frame(done=True, request_id="synthetic-active"))["content"] == "synthetic-answer"
            await ui.wait_frame(type="turn_end", session_id=_CHAT)
            await asyncio.gather(*desktop._storage_observations)
            assert writes == ["rw"]
            expected = {("storage", "inbox_write", "error"): 1} if outcome == "recorded" else {}
            assert episode_counts(runtime) == expected

    asyncio.run(exercise())


@pytest.mark.parametrize("transition", ["local", "off", "off-local", "local-off-local"])
@pytest.mark.parametrize("path", ["desktop-provider", "read-success", "read-error", "runtime-provider"])
def test_delayed_observation_respects_admitted_consent(stand, monkeypatch, transition, path):
    open_controller, session = stand
    read = path.startswith("read-")
    read_error = path == "read-error"
    if read and not read_error:
        (session.cwd / _READ_PATH).write_text(_READ_CONTENT, encoding="utf-8")
    category = ("app", "read", "error" if read_error else "success") if read else ("provider", "request", "error")

    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()
        read_results = []
        read_rounds = iter(("call", "answer", "call", "answer"))

        async def respond(_request):
            if not read:
                entered.set()
                await release.wait()
                return unauthorized()
            if next(read_rounds) == "answer":
                return event("synthetic-answer")
            return event(finish="tool_calls", calls=[{
                "index": 0, "id": "synthetic-read", "type": "function",
                "function": {"name": "read", "arguments": json.dumps({
                    "file_path": _READ_PATH, "intent": "Inspect a synthetic fixture",
                })},
            }])

        original_read = ReadTool.execute

        async def delayed_read(*args, **kwargs):
            entered.set()
            await release.wait()
            reply = await original_read(*args, **kwargs)
            read_results.append(bool(reply.error))
            return reply

        monkeypatch.setattr(ReadTool, "execute", delayed_read)
        async with open_controller(respond) as desktop, connected(desktop) as ui:
            runtime = desktop.runtime

            async def submit_turn(rid):
                if path == "runtime-provider":
                    runtime.journal.enqueue(rid, _CHAT, _PROMPT)
                    assert runtime.journal.receive(rid, runtime.generation)
                    await runtime.turn(rid, _CHAT, _PROMPT)
                    assert runtime.db.execute("SELECT state FROM jobs WHERE rid=?", (rid,)).fetchone()[0] == "failed"
                else:
                    submit(ui, session, rid, _PROMPT, sandbox="read-only", tools=["read"] if read else [])
                    terminal = await ui.wait_frame(done=True, request_id=rid)
                    await ui.wait_frame(type="turn_end", session_id=_CHAT)
                    if read:
                        assert terminal["content"] == "synthetic-answer"

            set_mode(runtime, "off" if transition == "off-local" else "local")
            first = asyncio.create_task(submit_turn("synthetic-first"))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if transition in ("off", "local-off-local"):
                    set_mode(runtime, "off")
                if transition in ("off-local", "local-off-local"):
                    set_mode(runtime, "local")
            finally:
                release.set()
                await first
            if transition == "off":
                set_mode(runtime, "local")
            expected_count = int(transition == "local")
            assert episode_counts(runtime) == ({category: 1} if expected_count else {})
            await submit_turn("synthetic-fresh")
            assert episode_counts(runtime) == {category: expected_count + 1}
            if read:
                assert read_results == [read_error, read_error]
            assert_no_raw_contents(runtime)

    asyncio.run(exercise())


@pytest.mark.parametrize("revoke", [False, True])
def test_observation_worker_rechecks_after_wait_for_database(stand, monkeypatch, revoke):
    open_controller, session = stand

    async def exercise():
        loop = asyncio.get_running_loop()
        loop_thread = threading.get_ident()
        entered, release = asyncio.Event(), threading.Event()
        database = observations._database

        @contextmanager
        def delayed_database(root, mode="rw", **options):
            # Pause the worker entering the serialized write while the controller
            # can still commit both consent changes on the real SQLite database.
            if mode == "rw" and threading.get_ident() != loop_thread:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
            with database(root, mode, **options) as db:
                yield db

        async def respond(_request):
            return unauthorized()

        monkeypatch.setattr(observations, "_database", delayed_database)
        async with open_controller(respond) as desktop, connected(desktop) as ui:
            runtime = desktop.runtime
            set_mode(runtime, "local")
            submit(ui, session, "synthetic-writer", _PROMPT, sandbox="read-only", tools=[])
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if revoke:
                    set_mode(runtime, "off")
                    set_mode(runtime, "local")
            finally:
                release.set()
                await ui.wait_frame(type="turn_end", session_id=_CHAT)
            category = ("provider", "request", "error")
            expected = {} if revoke else {category: 1}
            assert episode_counts(runtime) == expected
        async with open_controller(respond) as desktop, connected(desktop) as ui:
            runtime = desktop.runtime
            assert episode_counts(runtime) == expected
            submit(ui, session, "synthetic-fresh", _PROMPT, sandbox="read-only", tools=[])
            await ui.wait_frame(type="turn_end", session_id=_CHAT)
            assert episode_counts(runtime) == {category: 1 if revoke else 2}
            assert_no_raw_contents(runtime)

    asyncio.run(exercise())
