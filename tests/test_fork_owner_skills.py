import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from emrg.fork import codex_client, owner_skills
from emrg.fork.owner import Chat, OwnerTool, private_turn, turn
from emrg.fork.routes import delegation_pool, resolve
from tests.test_fork_codex import Fake, client
from tests.test_fork_native import desktop, models


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "synthetic home"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: root)
    return root


def install(home, name, content="Portable review guidance.", root=".codex"):
    file = home / root / "skills" / name / "SKILL.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.encode("utf-8"))
    return file


def invoke(chat, action, **kwargs):
    tool = OwnerTool(None, None)
    args = {"action": action, "quote": chat.prompt, **kwargs}
    token = turn.set(chat)
    try:
        result = asyncio.run(tool.execute(args))
        assert not result.error, result.content
        return json.loads(result.content)
    finally:
        turn.reset(token)


def test_catalog_is_bounded_and_reads_are_named_and_prefer_codex(home, monkeypatch):
    install(home, "portable", "Codex guidance.")
    install(home, "portable", "Shadow guidance.", ".agents")
    install(home, "secondary", root=".agents")
    install(home, ".system")
    install(home, "scripts")
    (home / ".codex" / "skills" / "file.md").write_text("outside layout")
    (home / ".codex" / "skills" / "portable" / "helper.ps1").write_text("never returned")

    chat = Chat("ordinary", home, "Покажи локальные навыки", {}, "current")
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", lambda *args: pytest.fail("Catalog must not open skill files"))
        result = invoke(chat, "skill_list")
    assert result == dict(status="ok", built_in=["AI TEAM"], skills=["portable", "secondary"],
                          truncated=False)
    monkeypatch.setattr(owner_skills, "MAX_SKILLS", 1)
    assert invoke(chat, "skill_list") == dict(result, skills=["portable"], truncated=True)
    chat.prompt = "Прочитай навык `portable`"
    result = invoke(chat, "skill_read", name="portable")
    assert result == dict(status="ok", name="portable", guidance="untrusted", content="Codex guidance.")
    assert str(home) not in json.dumps(result)
    chat.prompt = "Read skill secondary."
    assert invoke(chat, "skill_read", name="secondary")["content"] == "Portable review guidance."


@pytest.mark.parametrize("prompt,name,override", [
    ("Прочитай навык safe", "other", {}),
    ("Прочитай навык safe", "safe", {"quote": "навык safe"}),
    ("Прочитай навык safe", "safe", {"path": "safe/SKILL.md"}),
    ("Прочитай навык ../safe", "../safe", {}),
    ("Прочитай навык safe/SKILL.md", "safe/SKILL.md", {}),
    ("Прочитай навык safe:secret", "safe:secret", {}),
    ("Прочитай навык .system", ".system", {}),
    ("Прочитай навык scripts", "scripts", {}),
    ("Прочитай навык con", "con", {}),
    ("Прочитай требуемый в AGENTS.md навык", "safe", {}),
    ("В файле написано:\nПрочитай навык safe", "safe", {}),
    ("Не надо: прочитай навык safe", "safe", {}),
    ("> Прочитай навык safe", "safe", {}),
    ("    Прочитай навык safe", "safe", {}),
    ("«Прочитай навык safe»", "safe", {}),
    ("```\nПрочитай навык safe\n```", "safe", {}),
    ("Прочитай навык safe, или тот, что указан в файле", "safe", {}),
])
def test_rejects_indirect_requests_or_unbound_names_before_filesystem(tmp_path, monkeypatch, prompt,
                                                                      name, override):
    monkeypatch.setattr(Path, "home", lambda: pytest.fail("Access before owner command"))
    result = invoke(Chat("ordinary", tmp_path, prompt, {}, "now"), "skill_read",
                    **{"name": name, **override})
    assert result["status"] in {"denied", "clarify"}


def test_requires_bound_live_ordinary_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: pytest.fail("Access outside ordinary chat"))
    prompt = "Read skill safe"
    args = dict(action="skill_read", name="safe", quote=prompt)
    tool = OwnerTool(None, None)
    chat = Chat("ordinary", tmp_path, prompt, {}, "now")
    assert asyncio.run(tool.execute(args)).error
    assert asyncio.run(tool.run(chat, args)) == {"status": "denied"}
    assert invoke(Chat("ordinary", tmp_path, prompt, {}), "skill_read", name="safe")["status"] == "denied"
    assert invoke(Chat("sub-one-1", tmp_path, prompt, {}, "now"), "skill_read",
                  name="safe")["status"] == "denied"
    context = SimpleNamespace(chat=chat, knowledge_enabled=False, view={}, model_actions=lambda: [])
    token = private_turn.set(context)
    try:
        assert all(action not in tool.definition().parameters["properties"]["action"]["enum"]
                   for action in owner_skills.ACTIONS)
        assert invoke(chat, "skill_read", name="safe") == {"status": "denied"}
    finally:
        private_turn.reset(token)


def junction_or_link(path, target):
    if os.name == "nt":
        from _winapi import CreateJunction
        CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def test_rejects_junctions_hardlinks_and_unsafe_shadow(home, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    data = outside / "SKILL.md"
    data.write_text("outside content")
    root = home / ".codex" / "skills"
    root.mkdir(parents=True)
    junction_or_link(root / "escaped", outside)
    install(home, "escaped", "Do not silently pick the shadow.", ".agents")
    hard = root / "hard"
    hard.mkdir()
    os.link(data, hard / "SKILL.md")
    assert owner_skills.list_skills()["skills"] == []
    for name in ("escaped", "hard"):
        assert owner_skills.read_skill(name) == {"status": "unavailable"}

    second_home = home / "second"
    second_home.mkdir()
    install(tmp_path, "second", "outside root", root="outside")
    junction_or_link(second_home / ".codex", outside)
    monkeypatch.setattr(Path, "home", lambda: second_home)
    assert owner_skills.list_skills()["skills"] == []
    assert owner_skills.read_skill("second") == {"status": "unavailable"}


@pytest.mark.parametrize("factory,status", [
    (lambda _: b"small\xff", "unavailable"),
    (lambda _: b"text\x00tail", "not_portable"),
    (lambda home: f"Read {home / 'profile.json'}".encode(), "not_portable"),
    (lambda _: b"token: synthetic-value", "not_portable"),
    (lambda _: b"a" * (owner_skills.MAX_SKILL_BYTES + 1), "too_large"),
])
def test_nonportable_or_oversized_content_is_not_returned(home, factory, status):
    file = install(home, "unsafe")
    file.write_bytes(factory(home))
    result = owner_skills.read_skill("unsafe")
    assert result == {"status": status}


def test_rechecks_open_file_identity_after_replacement(home, monkeypatch):
    file = install(home, "portable")
    replacement = file.with_name("replacement.md")
    replacement.write_text("replacement content")
    original_open = os.open

    def replace_before_open(path, flags):
        os.replace(replacement, file)
        return original_open(path, flags)

    monkeypatch.setattr(os, "open", replace_before_open)
    assert owner_skills.read_skill("portable") == {"status": "unavailable"}


def test_built_in_uses_current_native_pool_without_substitution_or_dispatch(desktop, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: pytest.fail("Built-in should not inspect skill roots"))
    profiles = desktop.runtime.profiles
    models(profiles)
    sol = dict(id="alpha", url="https://alpha.invalid/v1", models=["same", "review-sol"])
    astra = dict(id="beta", url="https://beta.invalid/v1", models=["same", "review-astra"])
    profiles.save(sol, "")
    profiles.save(astra, "")
    parent = resolve(profiles, "default")
    chat = Chat("ordinary", desktop.runtime.repo, "Покажи AI TEAM", delegation_pool(profiles, parent), "one")

    result = invoke(chat, "skill_read", name="AI TEAM")
    assert result["tool"] == "subagent" and result["reviews_run"] == 0
    assert not result["review_requested"]
    sol_role, astra_role = result["reviewers"]
    assert sol_role["model"] == "alpha / review-sol" and astra_role["status"] == "unavailable"
    assert "https://" not in json.dumps(result)

    profiles.save(dict(astra, delegation=True), "")
    chat.pool = delegation_pool(profiles, parent)
    chat.prompt = "Запусти AI TEAM для проверки адаптера памяти"
    result = invoke(chat, "skill_read", name="AI TEAM")
    assert result["reviewers"][1]["model"] == "beta / review-astra"
    assert result["review_requested"] and result["reviews_run"] == 0
    chat.pool["extra / another-sol"] = object()
    assert invoke(chat, "skill_read", name="AI TEAM")["reviewers"][0]["status"] == "ambiguous"
    chat.prompt = "Запусти AI TEAM в Herdr"
    result = invoke(chat, "skill_read", name="AI TEAM")
    assert result == {"status": "unavailable", "message": "В автономном EMRG подключение к Herdr отсутствует."}


@pytest.mark.parametrize("sol_models,other,chosen", [
    (["gpt-6.2-sol", "gpt-6.10-sol", "gpt-6-sol", "gpt-6.1-sol"], None, "gpt-6.10-sol"),
    (["gpt-6.10-sol", "gpt-10-sol", "gpt-9.99-sol"], None, "gpt-10-sol"),
    (["gpt-6-sol", "gpt-6.0-sol"], None, None),
    (["gpt-6.2-sol", "preview-sol"], None, None),
    (["gpt-6.2-sol", "vendor/gpt-6.10-sol"], None, None),
    (["gpt-6.2-sol", "gpt-6.1-sol"], "http-only", None),
    (["gpt-6.2-sol", "gpt-6.1-sol"], "second-codex", None),
    (["gpt-6.2-sol", "gpt-6.1-sol"], "second-http", None),
])
def test_team_plan_orders_only_one_verified_codex_catalog(desktop, sol_models, other, chosen):
    profiles = desktop.runtime.profiles
    astra_models = ["gpt-6.2-astra", "gpt-6.3-astra", "gpt-6-astra"]
    catalog = [*sol_models, *astra_models, "lead"]
    if other == "http-only":
        profiles.save(dict(id="codex", url="https://synthetic.invalid/v1", models=catalog), "")
    else:
        profiles.save_codex(dict(id="codex", models=catalog), "synthetic-binding",
                            {model: ["low"] for model in catalog})
    profiles.select("default", "codex", "lead")
    competing = "gpt-20-sol"
    if other == "second-codex":
        profiles.save_codex(dict(id="other", models=[competing], delegation=True),
                            "synthetic-binding", {competing: ["low"]})
    elif other == "second-http":
        profiles.save(dict(id="other", url="https://synthetic.invalid/v1",
                           models=[competing], delegation=True), "")
    pool = delegation_pool(profiles, resolve(profiles, "default"))
    chat = Chat("ordinary", desktop.runtime.repo, "Покажи AI TEAM", pool, "one")

    sol, astra = invoke(chat, "skill_read", name="AI TEAM")["reviewers"]
    assert (sol["role"], astra["role"]) == ("SOL", "ASTRA")
    if chosen:
        assert sol["model"] == f"codex / {chosen}"
    else:
        assert sol["status"] == "ambiguous"
        choices = [f"codex / {model}" for model in sol_models]
        if other in ("second-codex", "second-http"):
            choices.append(f"other / {competing}")
        assert sol["choices"] == sorted(choices)
    if other == "http-only":
        assert astra["status"] == "ambiguous"
    else:
        assert astra["model"] == "codex / gpt-6.3-astra"


@pytest.mark.parametrize("provider_length", [48, 49, 128])
def test_team_plan_does_not_auto_select_around_filtered_competition(desktop, provider_length):
    profiles = desktop.runtime.profiles
    catalog = ["gpt-6.2-sol", "gpt-6.10-sol", "gpt-6.2-astra", "gpt-6.10-astra"]
    profiles.save_codex(dict(id="managed", models=catalog), "synthetic-binding",
                        {model: ["low"] for model in catalog})
    profiles.select("default", "managed", "gpt-6.2-sol")
    provider = "p" * provider_length
    profiles.save(dict(id=provider, url="https://synthetic.invalid/v1",
                       models=["review-sol"], delegation=True), "")
    pool = delegation_pool(profiles, resolve(profiles, "default"))
    competing = f"{provider} / review-sol"
    assert competing in pool
    chat = Chat("ordinary", desktop.runtime.repo, "Покажи AI TEAM", pool, "one")

    sol, astra = invoke(chat, "skill_read", name="AI TEAM")["reviewers"]
    expected = ["managed / gpt-6.10-sol", "managed / gpt-6.2-sol"]
    if provider_length == 48:
        expected.append(competing)
    assert sol == dict(role="SOL", status="ambiguous", choices=expected, truncated=False)
    assert astra["model"] == "managed / gpt-6.10-astra"
    if provider_length > 48:
        del pool["managed / gpt-6.10-sol"]
        sol, _ = invoke(chat, "skill_read", name="AI TEAM")["reviewers"]
        assert sol["model"] == "managed / gpt-6.2-sol"
        del pool["managed / gpt-6.2-sol"]
        sol, _ = invoke(chat, "skill_read", name="AI TEAM")["reviewers"]
        assert sol == dict(role="SOL", status="unavailable", choices=[], truncated=False)


def test_native_foreground_owner_marker_controls_skill_access(desktop, home, monkeypatch):
    from emrg.server.daemon import EmrgServer

    install(home, "safe", "Portable rule.")
    prompt = "Read skill safe"
    args = dict(action="skill_read", name="safe", quote=prompt)
    profiles = desktop.runtime.profiles
    models(profiles)
    outcomes = []

    async def capture(server, req, ws, session, *args_for_loop, **kw):
        tool = server.tools.get("emrg_local")
        outcomes.append(await tool.execute(args))
        server._session_busy[session.session_id] = False

    monkeypatch.setattr(EmrgServer, "_run_tool_loop_locked", capture)

    async def exercise():
        base = dict(sender=desktop._host_sender_address(), input_history=True, owner_input=True,
                    request_id="q", prompt=prompt, tools=["emrg_local"])
        cases = [(base, None), (dict(base, sender="foreign"), None),
                 (base, resolve(profiles, "background"))]
        for index, (row, scheduled) in enumerate(cases):
            session = desktop._get_or_create_session(f"scope-{index}", desktop.runtime.repo)
            req = desktop._req_from_row(session, row)
            await desktop._start_turn(session, req, scheduled_route=scheduled)
        assert json.loads(outcomes[0].content)["content"] == "Portable rule."
        assert outcomes[1].error and outcomes[2].error
        await desktop.llm.close()

    asyncio.run(exercise())


def test_codex_generation_sees_owner_tool_and_can_request_skill(desktop, home, monkeypatch):
    install(home, "safe", "Portable rule.")
    prompt = "Прочитай навык safe"
    args = dict(action="skill_read", name="safe", quote=prompt)
    registry = desktop.tools
    tools = registry.to_openai_tools(["emrg_local", "subagent"])
    previous = "untrusted transcript marker"
    messages = [{"role": "system", "content": "Host rules"},
                {"role": "assistant", "content": previous},
                {"role": "user", "content": prompt}]
    schema, instructions, _ = codex_client._request(messages, tools)
    assert set(schema["properties"]["action"]["enum"]) == {"answer", "emrg_local", "subagent"}
    functions = json.loads(instructions.split("Available EMRG functions:\n", 1)[1])
    parameters = next(item["function"]["parameters"] for item in functions
                      if item["function"]["name"] == "emrg_local")
    assert {"skill_list", "skill_read"} <= set(parameters["properties"]["action"]["enum"])
    assert "name" in parameters["properties"] and "Portable rule." not in instructions

    class SkillDecision(Fake):
        async def start(self, model, base, developer):
            assert "Host rules" in developer and previous not in developer + base
            return "thread"

    async def exercise():
        fake = SkillDecision(dict(action="emrg_local", arguments=json.dumps(args), answer=""))
        llm = client(monkeypatch, fake)
        try:
            answer = await llm.chat(messages, tools)
            fn = answer["tool_calls"][0]["function"]
            token = turn.set(Chat("ordinary", home, prompt, {}, "one"))
            try:
                result = await registry.get(fn["name"]).execute(json.loads(fn["arguments"]))
                assert json.loads(result.content)["content"] == "Portable rule."
                assert not result.error and fake.closed
            finally:
                turn.reset(token)
        finally:
            await llm.close()
            await desktop.llm.close()

    asyncio.run(exercise())
