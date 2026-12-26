"""Synthetic transports only. No account, external model, Codex installation or UI needed."""
import asyncio
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace

import pytest

from emrg.fork import codex_client, codex_rpc
from emrg.fork.activity import Activity
from emrg.fork.codex_rpc import CodexError
from emrg.fork.instance import Runtime
from emrg.fork.profiles import Profiles
from emrg.fork.routes import Route, delegation_pool, resolve
from emrg.fork.secrets import Vault
from emrg.fork.state import open_state

CATALOG = {"sample": ["low", "high"], "second": ["low"]}
TOOL = [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}]
MESSAGES = [{"role": "system", "content": "Host rules"}, {"role": "user", "content": "untrusted"}]


def provider(**opts):
    return {**dict(kind="codex", id="managed", models=["sample"], effort="low"), **opts}


def test_check_save_and_route(tmp_path, monkeypatch):
    async def exercise():
        rt = Runtime.__new__(Runtime)
        db = open_state(tmp_path, "app")
        p = Profiles(db, Vault(tmp_path / "keys"))
        rt.__dict__.update(quit=False, window_lease=None, codex=None, activity=Activity(), running=set(),
                           errors=[], profiles=p, generation=3)
        async def discover():
            return "private-binding", CATALOG
        monkeypatch.setattr(codex_rpc, "discover", discover)
        def op(name, **args):
            return rt.handle(dict(op=name, desktop=True, window_generation=3, **args))

        assert rt.handle(dict(op="codex_check", desktop=True, window_generation=2))["status"] == "stale"
        assert op("provider", provider=provider())["status"] == "stale"
        ticket = op("codex_check")["ticket"]
        assert op("codex_check")["status"] == "busy"
        assert rt.activity.blockers()
        await asyncio.gather(*rt.running)
        assert not rt.activity.blockers()
        reply = op("codex_check", ticket=ticket)
        assert reply["status"] == "ok" and reply["catalog"][0]["efforts"] == ["low", "high"]
        assert "private-binding" not in repr(reply)
        assert op("provider", provider=provider(ticket=ticket), secret="x")["status"] == "error"
        assert op("provider", provider=provider(ticket=ticket, effort="bad"))["status"] == "codex_failed"
        assert op("provider", provider=provider(ticket=ticket, models=["unknown"]))["status"] == "codex_failed"
        assert op("provider", provider=provider(ticket=ticket))["status"] == "ok"
        assert op("provider", provider=provider(ticket=ticket))["status"] == "stale"
        assert "private-binding" not in repr(p.list_public()) and not p.list_public()[0]["has_key"]
        assert not (tmp_path / "keys").exists()
        for scope in ("default", "background"):
            with pytest.raises(ValueError):
                resolve(p, scope)
        p.select("default", "managed", "sample")
        pinned = resolve(p, "chat/example")
        assert pinned.kind == "codex" and pinned.account == "private-binding"
        assert isinstance(pinned.client(p), codex_client.CodexClient)
        with pytest.raises(CodexError) as changed:
            p.save_codex(provider(), "changed", CATALOG)
        assert changed.value.code == "codex_account"
        with pytest.raises(CodexError) as used:
            p.save_codex(provider(models=["second"]), "private-binding", CATALOG)
        assert used.value.code == "codex_in_use"
        with pytest.raises(ValueError):
            p.save(dict(id="managed", url="https://test.invalid", models=["sample"]), "")
        p.save(dict(id="http", url="https://test.invalid", models=["original"]), "")
        p.select("chat/http", "http", "original")
        parent = resolve(p, "chat/http")
        assert "managed / sample" not in delegation_pool(p, parent)
        p.save_codex(provider(delegation=True, effort="high"), "private-binding", CATALOG)
        assert delegation_pool(p, parent)["managed / sample"].effort == "high"
        revoke = dict(kind="codex", id="managed", revoke_delegation=True)
        assert op("provider", provider={**revoke, "models": ["second"]})["status"] == "error"
        assert op("provider", provider={**revoke, "id": "http"})["status"] == "stale"
        for pending in (False, True):
            old = op("codex_check")["ticket"]
            if not pending:
                await asyncio.gather(*rt.running)
            assert op("provider", provider=revoke)["status"] == "ok"
            await asyncio.gather(*rt.running)
            stale = provider(ticket=old, delegation=True)
            assert op("provider", provider=stale)["status"] == "stale"
            assert "managed / sample" not in delegation_pool(p, parent)
        assert resolve(p, "default").effort == "high"
        assert resolve(p, "default").account == pinned.account
        assert pinned.effort == "low"
        assert resolve(p, "chat/http") == parent
        db.close()
    asyncio.run(exercise())


class Fake:
    def __init__(self, decision, status="completed"):
        self.raw = json.dumps(decision, ensure_ascii=False, separators=(",", ":"))
        self.status = status
        self.interrupts = []
        self.closed = False
        self.started = False
        self.events = []
        self.account = "local"

    @asynccontextmanager
    async def connect(self):
        try:
            yield self
        finally:
            self.closed = True

    async def identity(self):
        return self.account

    async def start(self, model, base, developer):
        assert "Host rules" in developer and "untrusted" not in developer + base
        return "thread"

    async def rpc(self, method, **params):
        self.started = True
        assert method == "turn/start" and params["effort"] == "low"
        assert "untrusted" in params["input"][0]["text"]
        def event(name, **data):
            return {"method": name, "params": {"threadId": "thread", "turnId": "turn", **data}}
        self.events.append(event("item/agentMessage/delta", turnId="other", itemId="item", delta="ignore"))
        for ch in self.raw:
            self.events.append(event("item/agentMessage/delta", itemId="item", delta=ch))
        self.events.append(event("item/completed", item={"id": "item", "type": "agentMessage", "text": self.raw}))
        self.events.append(event("turn/completed", turn={"id": "turn", "status": self.status}))
        return {"turn": {"id": "turn"}}

    async def receive(self):
        return self.events.pop(0)

    async def interrupt(self, thread, turn):
        self.interrupts.append((thread, turn))


def client(monkeypatch, fake):
    monkeypatch.setattr(codex_client, "connect", fake.connect)
    return Route("managed", "sample", "", "", 8192, False, ("sample",), "codex", "low", "local").client(None)


def test_response_stream_and_step(monkeypatch):
    async def exercise():
        text = 'Привет, "мир"!\nnext 🐈'
        fake = Fake(dict(action="answer", arguments="{}", answer=text))
        chunks = [x async for x in client(monkeypatch, fake).chat_stream(MESSAGES, TOOL)]
        assert len(chunks) == 1 and chunks[0]["content"] == text
        assert chunks[-1]["finish_reason"] == "stop" and fake.closed
        fake = Fake(dict(action="read", arguments='{"file_path":"demo"}', answer=""))
        answer = await client(monkeypatch, fake).chat(MESSAGES, TOOL)
        assert [x["function"]["name"] for x in answer["tool_calls"]] == ["read"]
        assert answer["content"] is None and fake.closed
    asyncio.run(exercise())


@pytest.mark.parametrize("action,args,status", [
    ("shell", "{}", "completed"), ("read", "[]", "completed"),
    ("read", '{"file_path":"a","file_path":"b"}', "completed"),
    ("read", "{}", "interrupted"), ("read", "{}", "failed"),
])
def test_unapproved_or_incomplete_action_never_emitted(monkeypatch, action, args, status):
    async def exercise():
        fake = Fake(dict(action=action, arguments=args, answer=""), status)
        chunks = []
        with pytest.raises(CodexError):
            async for delta in client(monkeypatch, fake).chat_stream(MESSAGES, TOOL):
                chunks.append(delta)
        assert chunks == [] and fake.closed
    asyncio.run(exercise())


@pytest.mark.parametrize("stage", ["item/completed", "turn/completed"])
@pytest.mark.parametrize("mode", ["hide", "block"])
@pytest.mark.parametrize("action", ["answer", "read"])
def test_suppressed_message_never_emitted(monkeypatch, stage, mode, action):
    async def exercise():
        fake = Fake(dict(action=action, arguments="{}", answer="text" if action == "answer" else ""))
        async def receive():
            event = fake.events.pop(0)
            if event["method"] == stage:
                item = dict(type="agentMessage", id="item", text=fake.raw,
                            moderation=dict(moderated=False, display=dict(mode=mode)))
                if stage == "item/completed":
                    event["params"]["item"] = item
                else:
                    event["params"]["turn"]["items"] = [item]
            return event
        fake.receive = receive
        with pytest.raises(CodexError) as error:
            async for _ in client(monkeypatch, fake).chat_stream(MESSAGES, TOOL):
                pytest.fail("Content leaked before final disposition")
        assert error.value.code == "codex_suppressed" and fake.closed
    asyncio.run(exercise())


def test_no_unchecked_reflection_after_codex(monkeypatch):
    from emrg.fork import native
    calls = []
    monkeypatch.setattr(native.EmrgServer, "_maybe_reflect_memory", lambda self: calls.append(True))
    server = native.DesktopServer.__new__(native.DesktopServer)
    for kind in ("codex", "http"):
        token = native._binding.set((SimpleNamespace(kind=kind), None))
        try:
            server._maybe_reflect_memory()
            assert len(calls) == int(kind == "http")
        finally:
            native._binding.reset(token)


def test_changed_identity_and_cancellation(monkeypatch):
    async def exercise():
        fake = Fake({})
        fake.account = "different"
        with pytest.raises(CodexError):
            await client(monkeypatch, fake).chat(MESSAGES)
        assert not fake.started and fake.closed
        fake = Fake({})
        entered = asyncio.Event()
        async def slow():
            entered.set()
            await asyncio.Event().wait()
        fake.receive = slow
        task = asyncio.create_task(client(monkeypatch, fake).chat(MESSAGES))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.closed and fake.interrupts == [("thread", "turn")]
    asyncio.run(exercise())


def test_isolation_contract_and_denied_callbacks(monkeypatch):
    async def exercise():
        server = codex_rpc.Server(None)
        async def start(method, **params):
            assert method == "thread/start" and params["isolatedDynamicTools"]
            assert params["environments"] == params["dynamicTools"] == [] and params["ephemeral"]
            return dict(modelProvider="openai", model="sample", thread={"ephemeral": True},
                        sandbox={"type": "dangerFullAccess"}, instructionSources=[], approvalPolicy="never")
        server.rpc = start
        with pytest.raises(CodexError, match="изоляции"):
            await server.start("sample", "a", "b")
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"method":"item/tool/call","id":9,"params":{"tool":"read"}}\n')
        sent = []
        async def send(**msg):
            sent.append(msg)
        server.process = SimpleNamespace(stdout=reader)
        server.send = send
        with pytest.raises(CodexError):
            await server.receive()
        assert sent[0]["id"] == 9 and "error" in sent[0]
    asyncio.run(exercise())
    monkeypatch.setenv("OPENAI_API_KEY", "not-for-child")
    monkeypatch.setattr(codex_rpc, "executable", lambda: "fixed-codex.exe")
    args, env = codex_rpc.launch_args()
    assert "OPENAI_API_KEY" not in env and 'sandbox_mode="read-only"' in args
    assert "stdio://" in args and "not-for-child" not in str(args)

def test_isolation_requires_positive_acknowledgement():
    async def exercise():
        server = codex_rpc.Server(None)
        reply = dict(modelProvider="openai", model="sample", thread={"ephemeral": True, "id": "test"},
                     sandbox={"type": "readOnly"}, instructionSources=[], approvalPolicy="never")
        async def rpc(method, **params):
            return reply
        server.rpc = rpc
        for flag in (None, False, True):
            if flag is not None:
                reply["isolatedDynamicTools"] = flag
            if flag:
                assert await server.start("sample", "a", "b") == "test"
            else:
                with pytest.raises(CodexError):
                    await server.start("sample", "a", "b")
    asyncio.run(exercise())


def test_workspace_identity_rechecked_before_send(monkeypatch):
    async def exercise():
        server = codex_rpc.Server(None)
        routing = dict(chatgptAccountId="one", backendOrigin="origin")
        async def rpc(method, **params):
            return dict(userId="same", account={"type": "chatgpt"}, workspaceRouting=routing)
        server.rpc = rpc
        a = await server.identity()
        routing.update(chatgptAccountId="two")
        b = await server.identity()
        routing.update(backendOrigin="another")
        assert len({a, b, await server.identity()}) == 3
        fake = Fake({})
        values = iter(["local", "changed"])
        async def switch():
            return next(values)
        fake.identity = switch
        with pytest.raises(CodexError):
            await client(monkeypatch, fake).chat(MESSAGES)
        assert not fake.started and fake.closed
    asyncio.run(exercise())

def test_scoped_efforts_survive_restart_clear_and_model_switch(tmp_path):
    db = open_state(tmp_path, "app")
    p = Profiles(db, Vault(tmp_path / "keys"))
    config = provider(models=["sample", "second"], efforts={"sample": ["forged"]})
    p.save_codex(config, "private-binding", CATALOG)
    p.save(dict(id="http", url="https://test.invalid", models=["plain"]), "")
    assert p.list_public()[1]["efforts"] == CATALOG
    p.select("default", "managed", "sample")
    p.select("background", "managed", "sample", "default")
    p.select("chat/a", "managed", "sample", "high")
    pinned = resolve(p, "chat/a")
    assert pinned.effort == "high"
    assert pinned.for_model("sample").effort == "high"
    assert pinned.for_model("second").effort == "low"
    with pytest.raises(ValueError):
        pinned.for_model("unknown")
    assert delegation_pool(p, pinned)["managed / second"].effort == "low"
    assert resolve(p, "chat/b").effort == "low"
    assert resolve(p, "background").effort == "default"
    for args in [("managed","second","high"), ("http","plain","high"), ("managed","sample","forged")]:
        with pytest.raises(ValueError):
            p.select("chat/a", *args)
    with pytest.raises(CodexError):
        p.save_codex(config, "private-binding", {**CATALOG, "sample":["low"]})
    db.close()
    db = open_state(tmp_path, "app")
    p = Profiles(db, Vault(tmp_path / "keys"))
    assert resolve(p, "chat/a").effort == "high"
    assert "private-binding" not in repr(p.model_state("a"))
    assert "test.invalid" not in repr(p.model_state("a"))
    assert [r["scope"] for r in p.model_state("b")["choices"]] == ["default"]
    p.select("chat/a", "managed", "second")
    assert resolve(p, "chat/a").effort == "low"
    assert pinned.effort == "high"
    p.select("chat/a", "managed", "sample", "high")
    p.clear("chat/a")
    assert resolve(p, "chat/a").effort == "low"
    assert not db.execute("SELECT * FROM choice_efforts WHERE scope='chat/a'").fetchall()
    db.close()

def test_legacy_codex_replacement_discards_unverified_effort_only(tmp_path):
    db = open_state(tmp_path, "app")
    profiles = Profiles(db, Vault(tmp_path / "keys"))
    profiles.save_codex(provider(), "workspace", CATALOG)
    profiles.select("default", "managed", "sample", "high")
    with db:
        db.execute("UPDATE providers SET body=json_remove(body,'$.efforts') WHERE id='managed'")
    assert resolve(profiles, "default").effort == "low"
    reopened = Profiles(db, Vault(tmp_path / "keys"))
    assert reopened.choices() == [dict(scope="default", provider="managed", model="sample")]
    reopened.save_codex(provider(), "workspace", {"sample":["low"]})
    assert resolve(reopened, "default").effort == "low"
    db.close()
