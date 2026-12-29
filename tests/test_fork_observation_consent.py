"""Exercise observation consent through the ordinary chat paths with synthetic data."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from emrg.config import LlmConfig
from emrg.fork import initiative_runtime, observations
from emrg.fork.instance import Runtime
from emrg.fork.native import DesktopServer
from emrg.fork.routes import LocalClient, Route
from emrg.tools.read_tool import ReadTool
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
