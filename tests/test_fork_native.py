import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from emrg.fork.activity import Activity
from emrg.fork.native import DesktopServer
from emrg.fork.profiles import Profiles
from emrg.fork.secrets import Vault
from emrg.fork.state import open_state
from emrg.session import session_dir


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    root, repo = tmp_path / "profile", tmp_path / "source"
    repo.mkdir()
    root.mkdir()
    monkeypatch.setenv("EMRG_FORK_HOME", str(root / "local"))
    # conftest redirects only the daemon's registry. Use that same temporary
    # registry for the real scheduler's independent lookup.
    from emrg.server import daemon, scheduler
    monkeypatch.setattr(scheduler, "register_for_reading", daemon.register_for_reading)
    db = open_state(root, "local")
    profiles = Profiles(db, Vault(root / "keys"))
    runtime = SimpleNamespace(root=root, repo=repo, db=db, profiles=profiles,
                              activity=Activity(), errors=[], generation=7)
    try:
        yield DesktopServer(runtime)
    finally:
        db.close()


class Sink:
    def __init__(self):
        self.frames = []

    async def send(self, raw):
        self.frames.append(json.loads(raw))


def models(profiles):
    for name, scope in [("alpha", "default"), ("beta", "chat/two"), ("gamma", "background")]:
        profiles.save(dict(id=name, url=f"https://{name}.invalid/v1", models=["same"]), "")
        profiles.select(scope, name, "same")


def test_native_isolated_project_tools_and_session_restore(desktop):
    async def exercise():
        project = desktop.runtime.repo
        source = project / "example.txt"
        source.write_text("test text")
        (project / ".env").write_text("private marker")
        models(desktop.runtime.profiles)
        session = desktop._get_or_create_session("one", project)
        assert Path(desktop._canonical_session_cwd("one")) == project
        assert session_dir(project, "one").is_relative_to(desktop.runtime.root)
        async with desktop._bind(session):
            read = desktop.tools.get("read")
            assert "test text" in (await read.execute(dict(file_path=str(source)))).content
            for forbidden in (project / ".env", project.parent / "other", desktop.runtime.root):
                assert (await read.execute(dict(file_path=str(forbidden)))).error
            assert (await desktop.tools.get("write").execute(dict(file_path=str(source), content="changed"))).error
            assert source.read_text() == "test text"
            assert "example.txt" in (await desktop.tools.get("glob").execute(dict(pattern="*.txt"))).content
            assert "test text" in (await desktop.tools.get("grep").execute(dict(pattern="test"))).content
            assert (await desktop.tools.get("glob").execute(dict(pattern="../*"))).error
        await desktop.llm.close()
    asyncio.run(exercise())


def test_native_missing_profile_concurrency_and_handoff(desktop, monkeypatch):
    from emrg.server.daemon import EmrgServer
    from emrg.protocol import TaskRequest

    async def exercise():
        runtime = desktop.runtime
        sink = Sink()
        task = dict(type="task", session_id="one")
        assert not await desktop._desktop_admit(task, sink)
        assert "Провайдеры" in sink.frames[-1]["error"]
        models(runtime.profiles)
        entered, finish = asyncio.Event(), asyncio.Event()
        seen = {}

        async def hold(server, req, ws, session, *args, **kwargs):
            seen[session.session_id] = server.llm.config.base_url
            if len(seen) == 2:
                entered.set()
            await finish.wait()
            assert server.llm.config.base_url == seen[session.session_id]
            server._session_busy[session.session_id] = False

        monkeypatch.setattr(EmrgServer, "_run_tool_loop_locked", hold)
        tasks = [desktop._start_turn(desktop._get_or_create_session(s, runtime.repo),
                                     TaskRequest(session_id=s)) for s in ("one", "two")]
        await asyncio.wait_for(entered.wait(), 3)
        assert seen == {"one": "https://alpha.invalid/v1", "two": "https://beta.invalid/v1"}
        runtime.profiles.select("default", "gamma", "same")
        assert runtime.activity.drain()
        assert not await desktop._desktop_admit(task, sink)
        assert await desktop._desktop_admit(dict(type="approval_response"), sink)
        finish.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(.02)
        desktop.sync_activity()
        assert not runtime.activity.blockers()
        runtime.activity.resume()
        shell = SimpleNamespace(alive=True)
        desktop._terminals._terms["one"] = {"term": shell}
        desktop.sync_activity()
        assert runtime.activity.drain()
        shell.alive = False
        desktop.sync_activity()
        assert not runtime.activity.blockers()
        await desktop.llm.close()
    asyncio.run(exercise())


def test_local_scheduler_and_private_endpoint(desktop, monkeypatch):
    async def exercise():
        runtime = desktop.runtime
        models(runtime.profiles)
        await desktop.start()
        try:
            ep = json.loads((runtime.root / "local" / "desktop.json").read_text())
            assert ep["generation"] == 7 and ep["port"] > 0
            scheduler = desktop._scheduler
            assert scheduler.list_templates() == []
            assert not scheduler.task_create(name="run", task_type="evolution", agent="source")[0]
            assert scheduler.template_create("check", "Review my project")[0]
            ok, reason = scheduler.task_create(name="daily", task_type="check", agent="source", interval=86400)
            assert ok, (reason, desktop._agents.entries())
            scheduler.reconcile()
            handler = scheduler._live["daily"]
            await handler._refresh_record()
            called = []

            async def capture(session, req, route):
                called.append((route.provider, req.sandbox, req.prompt))

            monkeypatch.setattr(desktop, "_start_turn", capture)
            assert await handler._run_evolution_cycle() == "done"
            assert called == [("gamma", "read-only", "Review my project")]
            runtime.activity.drain()
            assert await handler._run_evolution_cycle() == "draining"
            sink = Sink()
            for kind in ("login_start", "get_config", "switch_profile", "github_connect", "shutdown"):
                await desktop._process_message(dict(type=kind), sink)
                assert "error" in sink.frames[-1]
        finally:
            await desktop.stop()
    asyncio.run(exercise())
