from emrg.fork.client import command


def test_client():
    assert command("/model A B","s") == dict(op="select",scope="chat/s",provider="A",model="B")
    assert command("accept 1","s")["op"] == "send"
    assert command("/decide c 1 3 accept","s") == dict(op="decide",id="c",rev=1,version=3,
                                                      action="accept",comment="")


def test_initiative_commands_stay_on_local_transport():
    for action in ("stop", "resume", "status"):
        assert command("/notes " + action, "s") == dict(op="initiative", action=action)


def test_local_notes_no_model(tmp_path):
    from tests.test_fork_source import controller
    runtime = controller(tmp_path)
    def send(line, rid="r1", sid="main"):
        return runtime.handle(dict(command(line, sid), rid=rid))
    assert command("/notes","main")["op"] == "notes"
    added = send("/note add Исчезла задача")
    assert added["status"] == "ok" and added["note"]["id"] == 1
    assert send("/note add Исчезла задача")["note"]["id"] == 1
    assert send("/note 1")["note"]["text"] == "Исчезла задача"
    assert len(send("/notes")["notes"]) == 1
    assert send("/notes", sid="unknown")["status"] == "missing"
    assert runtime.control.dispatch("agent", dict(op="notes"))["status"] == "denied"
    assert runtime.handle(dict(op="notes", action="list", desktop=True, window_generation=0))["status"] == "stale"
    assert "notes" not in runtime.snapshot()
    assert not runtime.running


def test_scoped_chat_and_stale_bookmark(tmp_path):
    from tests.test_fork_source import controller
    from emrg.fork.intake import project_key
    runtime = controller(tmp_path)
    projects = {"one":tmp_path/"a", "two":tmp_path/"b", "old":tmp_path/"b"}
    runtime.session_cwd = projects.get
    runtime.notes.put(project_key(projects["one"]), "req", "owner", "private", sid="old", message="link")
    result = runtime.handle(dict(op="notes", action="list", sid="one"))
    assert result["notes"][0]["sid"] == result["notes"][0]["message"] == ""
    assert runtime.handle(dict(op="notes", action="list", sid="two", project="one"))["notes"] == []
    assert runtime.handle(dict(op="notes", action="get", sid="two", id=1))["status"] == "missing"
    assert runtime.handle(dict(op="notes", action="list", sid="main"))["notes"] == []


def test_local_input_is_not_sent_as_chat(monkeypatch):
    from emrg.fork.client import cli
    import pytest
    for invalid in ["/notes 17", "/note invalid", "/NOTE", "/notes\tprivate"]:
        with pytest.raises(ValueError):
            command(invalid, "main")
    seen = []
    def send(payload):
        seen.append(payload)
        return {"status": "offline" if len(seen)==1 else "ok"}
    commands = iter(["/note\tadd private", "/notes", "/note add private", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _:next(commands))
    assert cli(send) == 0
    assert [r["op"] for r in seen] == ["notes"]*3
    assert seen[0] == seen[2]
