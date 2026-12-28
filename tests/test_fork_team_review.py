import asyncio
from contextlib import asynccontextmanager
import json

import httpx
import pytest
from websockets.exceptions import ConnectionClosedOK

from emrg.config import LlmConfig
from emrg.fork import codex_client, native
from emrg.fork.routes import LocalClient, Route, resolve
from emrg.fork.team_review import ROUTE_CHANGED, ReviewDenied, ReviewerClient
from emrg.protocol import TaskRequest
from tests.test_fork_native import Sink, desktop
from tests.test_fork_persona_context import event


SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"
BRIEF = "В синтетическом примере ключ памяти общий для двух проектов. Какой риск?"
COMMAND = f"Запусти AI TEAM для {BRIEF}"


class Socket(Sink):
    """Run the actual native auth/task protocol in process, without a socket."""

    def __init__(self):
        super().__init__()
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()

    async def recv(self):
        message = await self.incoming.get()
        if message is None:
            raise ConnectionClosedOK(None, None)
        return json.dumps(message)

    async def send(self, raw):
        await super().send(raw)
        self.outgoing.put_nowait(self.frames[-1])

    async def close(self):
        pass

    async def wait_frame(self, matches=lambda _frame: True, **expected):
        async with asyncio.timeout(5):
            while True:
                frame = await self.outgoing.get()
                if matches(frame) and all(frame.get(key) == value for key, value in expected.items()):
                    return frame


def stand(desktop, monkeypatch, respond, *, astra_opt_in=True):
    profiles = desktop.runtime.profiles
    profiles.save(dict(id="local", url="https://local.invalid/v1", models=["lead", SOL]), "")
    astra = dict(id="other", url="https://other.invalid/v1", models=[ASTRA], delegation=astra_opt_in)
    profiles.save(astra, "")
    profiles.select("default", "local", "lead")
    profiles.select("background", "local", "lead")
    cwd = desktop.runtime.repo
    session = desktop._get_or_create_session("team-chat", cwd)
    session.set_sandbox("read-only")
    monkeypatch.setattr(desktop, "_mail_identity", lambda: ("test", "test", ""))

    def fake_client(route, _profiles):
        client = LocalClient(LlmConfig(base_url=route.url, model=route.model))
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        return client

    monkeypatch.setattr(Route, "client", fake_client)
    return session, astra


async def connect(desktop):
    ui = Socket()
    transport = asyncio.create_task(desktop._handle_client(ui))
    ui.incoming.put_nowait(dict(type="auth", token=desktop._auth_token))
    await ui.wait_frame(type="auth_ok")
    return ui, transport


def submit(ui, session, rid, prompt=COMMAND, **options):
    ui.incoming.put_nowait(dict(type="task", id=rid, session_id=session.session_id,
                                cwd=str(session.cwd), prompt=prompt, **options))


async def completed(ui, session, rid):
    done = await ui.wait_frame(done=True, request_id=rid)
    await ui.wait_frame(type="turn_end", session_id=session.session_id)
    assert not done.get("cancelled")
    return done["content"]


def test_native_team_uses_two_read_only_sessions_and_does_not_repeat(desktop, monkeypatch):
    requests = []
    both_arrived = asyncio.Event()

    async def respond(request):
        body = json.loads(request.content)
        requests.append((request.url.host, body))
        if len(requests) == 2:
            both_arrived.set()
        await asyncio.wait_for(both_arrived.wait(), 2)
        return event("Отдельное заключение " + body["model"])

    parent, _ = stand(desktop, monkeypatch, respond)
    parent.append_message(dict(type="message", role="user", content="SYNTHETIC_OLD_HISTORY"))
    (parent.cwd / "AGENTS.md").write_text("SYNTHETIC_REPO_CONTEXT", encoding="utf-8")

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            # The stored session tier wins over a stale client payload.
            submit(ui, parent, "team-one", sandbox="workspace-write")
            answer = await completed(ui, parent, "team-one")
            assert all(value in answer for value in (SOL, ASTRA, "внешнему Herdr"))
            assert all(f"Отдельное заключение {model}" in answer for model in (SOL, ASTRA))
            assert str(parent.cwd) not in answer and "sub-team-chat" not in answer
            submit(ui, parent, "team-one")
            ui.incoming.put_nowait(dict(type="ping"))
            await ui.wait_frame(lambda frame: "uptime_seconds" in frame)
            assert sum(f.get("done") is True and f.get("request_id") == "team-one" for f in ui.frames) == 1
        finally:
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())
    assert [(host, body["model"]) for host, body in sorted(requests)] == [
        ("local.invalid", SOL), ("other.invalid", ASTRA),
    ]
    for _, body in requests:
        assert body["stream"] is True and not body.get("tools")
        assert [msg["role"] for msg in body["messages"]] == ["system", "user"]
        assert body["messages"][1]["content"] == BRIEF
        assert "SYNTHETIC_" not in json.dumps(body)
    metadata = [json.loads(path.read_text(encoding="utf-8"))
                for path in desktop.runtime.root.rglob("meta.json")]
    children = [meta for meta in metadata if meta["session_id"].startswith(f"sub-{parent.session_id}-")]
    assert len({meta["session_id"] for meta in children}) == 2
    assert {meta["model"] for meta in children} == {SOL, ASTRA}
    assert all(meta["sandbox"] == "read-only" and meta["depth"] == 1 for meta in children)
    assert not desktop._subagent_busy[parent.session_id]


@pytest.mark.parametrize("prompt,options,tier,denial", [
    (COMMAND, {"sandbox": "read-only"}, "workspace-write", "«Только чтение»"),
    (COMMAND, {"tools": []}, "read-only", "подзадачи недоступны"),
    ("Задействуй AI TEAM для проверки F:/synthetic/file.txt", {}, "read-only", "без вложений"),
    ("AI TEAM задействуй для теста, token: synthetic", {}, "read-only", "без вложений"),
    ("Запусти AI TEAM для проверки через Herdr", {}, "read-only", "Запрошен внешний Herdr"),
])
def test_team_denies_unsafe_requests_before_provider(desktop, monkeypatch, prompt, options, tier, denial):
    parent, _ = stand(desktop, monkeypatch, lambda _: pytest.fail("No provider request allowed"))
    parent.set_sandbox(tier)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "denied", prompt, **options)
            assert denial in await completed(ui, parent, "denied")
        finally:
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())


@pytest.mark.parametrize("case", ["disabled", "revoked", "sandbox-change", "tool", "transient"])
def test_team_reports_each_route_and_never_substitutes_or_retries(desktop, monkeypatch, case):
    requests = []

    async def respond(request):
        body = json.loads(request.content)
        requests.append(body["model"])
        if body["model"] == ASTRA and case == "transient":
            return httpx.Response(503)
        if body["model"] == ASTRA and case == "tool":
            return event(finish="tool_calls", calls=[dict(
                index=0, id="unsafe", type="function",
                function=dict(name="subagent", arguments='{"prompt":"synthetic"}'),
            )])
        return event("Проверка синтетического задания выполнена.")

    parent, astra = stand(desktop, monkeypatch, respond, astra_opt_in=case != "disabled")
    if case in ("revoked", "sandbox-change"):
        original_stream = ReviewerClient.chat_stream

        async def revoke_before_send(client, *args, **kwargs):
            if client.config.model == ASTRA:
                if case == "revoked":
                    desktop.runtime.profiles.save(dict(astra, delegation=False), "")
                else:
                    parent.set_sandbox("workspace-write")
            async for delta in original_stream(client, *args, **kwargs):
                yield delta

        monkeypatch.setattr(ReviewerClient, "chat_stream", revoke_before_send)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "partial", f"AI TEAM задействуй для {BRIEF}")
            answer = await completed(ui, parent, "partial")
            assert "ASTRA" in answer and "SOL" in answer
            assert {
                "disabled": "маршрут не найден",
                "revoked": "разрешение на делегирование",
                "sandbox-change": "режим чата изменились",
                "tool": "запросила недоступный инструмент",
                "transient": "не вернул завершённый",
            }[case] in answer
        finally:
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())
    assert requests.count(SOL) <= 1
    assert requests.count(ASTRA) == int(case in ("tool", "transient"))
    assert "lead" not in requests
    if case not in ("revoked", "sandbox-change"):
        assert requests.count(SOL) == 1


def test_team_requires_a_separate_live_owner_turn(desktop, monkeypatch):
    calls = []
    lead_entered = asyncio.Event()
    let_lead_finish = asyncio.Event()

    async def respond(request):
        body = json.loads(request.content)
        if not body["stream"]:
            return httpx.Response(200, json={"choices": [{"message": {"content": "No updates"}}]})
        calls.append(body)
        if body["model"] == "lead" and not lead_entered.is_set():
            lead_entered.set()
            await let_lead_finish.wait()
        return event(f'{body["model"]} завершил синтетическую проверку.')

    parent, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "ordinary", "Объясни команду «Запусти AI TEAM для примера».")
            await asyncio.wait_for(lead_entered.wait(), 2)
            submit(ui, parent, "queued", f"Задействуй AI TEAM для {BRIEF}")
            await ui.wait_frame(lambda frame: bool(frame.get("queue")), type="inbox", session_id=parent.session_id)
            let_lead_finish.set()
            await completed(ui, parent, "ordinary")
            assert "SOL" in await completed(ui, parent, "queued")
            req = TaskRequest(id="scheduled", session_id=parent.session_id, cwd=str(parent.cwd),
                              sandbox="read-only", prompt=COMMAND, tools=[])
            await desktop._start_turn(parent, req, scheduled_route=resolve(desktop.runtime.profiles, "background"))
        finally:
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())
    assert [call["model"] for call in calls].count("lead") == 2
    assert sorted(call["model"] for call in calls if call["model"] != "lead") == sorted([SOL, ASTRA])
    assert "effective sandbox for this owner turn is read-only" in calls[0]["messages"][0]["content"]


def test_private_team_command_does_not_dispatch(desktop, monkeypatch, tmp_path):
    from tests import test_fork_persona_context as persona

    configure_profiles = persona.models

    def with_reviewers(profiles):
        configure_profiles(profiles)
        profiles.save(dict(id="alpha", url="https://alpha.invalid/v1", models=["same", SOL, ASTRA]), "")

    monkeypatch.setattr(persona, "models", with_reviewers)
    _, parent, ui, run = persona.stand(
        desktop, tmp_path, monkeypatch, lambda _: pytest.fail("No private provider dispatch"))
    parent.set_sandbox("read-only")
    asyncio.run(run(prompt=COMMAND))
    done = next(frame for frame in ui.frames if frame.get("done"))
    assert done["private_reply"] and "только из открытого обычного чата" in done["content"]


def test_cancelling_owner_turn_joins_both_reviewers(desktop, monkeypatch):
    active, interrupted = set(), set()
    both_arrived = asyncio.Event()

    async def respond(request):
        model = json.loads(request.content)["model"]
        active.add(model)
        if active == {SOL, ASTRA}:
            both_arrived.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            interrupted.add(model)
            raise

    parent, _ = stand(desktop, monkeypatch, respond)

    async def exercise():
        ui, transport = await connect(desktop)
        try:
            submit(ui, parent, "cancel-me")
            await asyncio.wait_for(both_arrived.wait(), 2)
            ui.incoming.put_nowait(dict(type="cancel", session_id=parent.session_id))
            frame = await ui.wait_frame(done=True, request_id="cancel-me")
            assert frame["cancelled"]
            await ui.wait_frame(type="turn_end", session_id=parent.session_id)
        finally:
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())
    assert interrupted == {SOL, ASTRA}
    assert not desktop._subagent_busy[parent.session_id]


@pytest.mark.parametrize("both_managed,drift", [
    (False, None), (True, None), (True, "send"), (True, "return"),
], ids=["mixed", "unchanged", "pool-drift-send", "pool-drift-return"])
def test_team_uses_the_managed_codex_binding_with_no_tools(desktop, monkeypatch, both_managed, drift):
    models, requests, closed = [], [], []
    both_arrived, release = asyncio.Event(), asyncio.Event()
    retrying = both_managed and drift is None
    pool_changed = False

    class SyntheticCodex:
        async def identity(self):
            return "synthetic-binding"

        async def start(self, model, base, developer):
            nonlocal pool_changed
            self.model = model
            models.append(model)
            assert "Ты независимый рецензент AI TEAM." in developer
            assert ("Проверь контракт" if model == SOL else "Независимо проверь изоляцию") in developer
            assert "SYNTHETIC_OLD_HISTORY" not in developer + base
            if model == SOL and drift == "send":
                pool_changed = True
            return "thread"

        async def rpc(self, method, **arguments):
            nonlocal pool_changed
            requests.append((self.model, arguments))
            assert method == "turn/start"
            assert arguments["outputSchema"]["properties"]["action"]["enum"] == ["answer"]
            if retrying:
                if len(requests) == 2:
                    both_arrived.set()
                await asyncio.wait_for(release.wait(), 4)
            if self.model == SOL and drift == "return":
                pool_changed = True
            answer = json.dumps(dict(action="answer", arguments="{}", answer=f"Проверено через {self.model}."))
            self.events = iter([
                dict(method="item/completed", params=dict(threadId="thread", turnId="turn",
                     item=dict(type="agentMessage", id="answer", text=answer))),
                dict(method="turn/completed", params=dict(threadId="thread", turnId="turn",
                     turn=dict(id="turn", status="completed"))),
            ])
            return {"turn": {"id": "turn"}}

        async def receive(self):
            return next(self.events)

    @asynccontextmanager
    async def connect_codex():
        codex = SyntheticCodex()
        try:
            yield codex
        finally:
            closed.append(codex.model)

    original_client = Route.client
    parent, other = stand(desktop, monkeypatch, lambda _: event("Проверено через синтетический HTTP."))
    http_client = Route.client
    monkeypatch.setattr(Route, "client", lambda route, profiles:
                        original_client(route, profiles) if route.kind == "codex" else http_client(route, profiles))
    monkeypatch.setattr(codex_client, "connect", connect_codex)
    profiles = desktop.runtime.profiles
    catalog = [SOL]
    if both_managed:
        profiles.save(dict(other, delegation=False), "")
        catalog += ["gpt-6.1-sol", "gpt-6-sol", ASTRA, "gpt-6.2-astra", "gpt-6-astra"]
    profiles.save_codex(dict(id="managed", models=catalog), "synthetic-binding",
                        {model: ["low"] for model in catalog})
    profiles.select("default", "managed", SOL)
    parent.append_message(dict(type="message", role="user", content="SYNTHETIC_OLD_HISTORY"))

    if drift:
        original_pool = native.delegation_pool
        scope = "chat/" + parent.session_id
        revision = profiles.route_revision(scope)
        provider = "p" * 49
        competitor = Route(provider, "review-sol", "https://synthetic.invalid/v1", "", 131072, False,
                           ("review-sol",))

        def reopen_pool(profiles, route):
            pool = original_pool(profiles, route)
            assert profiles.route_revision(scope) == revision
            if pool_changed:
                pool[f"{provider} / review-sol"] = competitor
            return pool

        monkeypatch.setattr(native, "delegation_pool", reopen_pool)

    if both_managed:
        native_dispatch = desktop._run_subagent_tool

        async def verify_native_role(**kwargs):
            if kwargs["team_role"] == "SOL":
                for wrong in ("managed / gpt-6.1-sol", f"managed / {ASTRA}"):
                    with pytest.raises(ReviewDenied, match="не соответствует выбранной роли"):
                        await native_dispatch(**dict(kwargs, model=wrong))
            return await native_dispatch(**kwargs)

        monkeypatch.setattr(desktop, "_run_subagent_tool", verify_native_role)

    async def exercise():
        ui, transport = await connect(desktop)
        retry_ui, retry_transport = None, None
        try:
            submit(ui, parent, "managed")
            if retrying:
                await asyncio.wait_for(both_arrived.wait(), 3)
                retry_ui, retry_transport = await connect(desktop)
                submit(retry_ui, parent, "managed")
                retry_ui.incoming.put_nowait(dict(type="ping"))
                await retry_ui.wait_frame(lambda frame: "uptime_seconds" in frame)
                release.set()
            output = await completed(ui, parent, "managed")
            sol_heading = f"**SOL · managed / {SOL}**"
            if drift:
                assert pool_changed
                assert f"{sol_heading} — {ROUTE_CHANGED}" in output
                assert f"Проверено через {SOL}." not in output
                assert provider not in output
            else:
                assert f"{sol_heading}\n\nПроверено через {SOL}." in output
            if both_managed:
                assert f"**ASTRA · managed / {ASTRA}**" in output and f"Проверено через {ASTRA}." in output
            else:
                assert "Проверено через синтетический HTTP." in output
            if retrying:
                retry_done = await retry_ui.wait_frame(done=True, request_id="managed")
                assert retry_done["content"] == output and retry_done["team_outcome"] == "complete"
            submit(ui, parent, "managed")
            ui.incoming.put_nowait(dict(type="ping"))
            await ui.wait_frame(lambda frame: "uptime_seconds" in frame)
            assert sum(f.get("done") is True and f.get("request_id") == "managed" for f in ui.frames) == 1
        finally:
            release.set()
            if retry_ui is not None:
                retry_ui.incoming.put_nowait(None)
                await retry_transport
            ui.incoming.put_nowait(None)
            await transport

    asyncio.run(exercise())
    expected = [SOL, ASTRA] if both_managed else [SOL]
    assert sorted(models) == sorted(closed) == sorted(expected)
    assert sorted(model for model, _ in requests) == ([ASTRA] if drift == "send" else sorted(expected))
    for _, request in requests:
        assert BRIEF in request["input"][0]["text"]
        assert "SYNTHETIC_OLD_HISTORY" not in request["input"][0]["text"]
