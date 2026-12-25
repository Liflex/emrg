import json
import httpx
import pytest
from emrg.fork.state import open_state
from emrg.fork.profiles import Profiles
from emrg.fork.secrets import Vault
from emrg.fork.routes import resolve


def test_interleaved_routes(tmp_path):
    import asyncio
    asyncio.run(interleaved(tmp_path))


async def interleaved(tmp_path):
    p = Profiles(open_state(tmp_path, "one"), Vault(tmp_path / "keys"))
    for name, scope in zip("abc", ["default", "chat/b", "background"]):
        p.save(dict(id=name, url=f"https://{name}.invalid/v1", models=["test"]), name)
        p.select(scope, name, "test")
    seen = []
    def handler(req):
        name = req.url.host[0]
        assert req.headers["authorization"] == "Bearer " + name
        seen.append((name, json.loads(req.content)["messages"][0]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    a = resolve(p, "chat/a")
    b = resolve(p, "chat/b")
    c = resolve(p, "background")
    for route, label in [(a,"turn"),(b,"second"),(c,"cycle"),(a,"title"),(a,"compact"),
                         (resolve(p,"child",a),"child"),(c,"assessment"),(None,"next")]:
        client = (route or resolve(p,"chat/a")).client(p)
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        await client.chat([{"role":"user","content":label}])
        await client.close()
        p.select("chat/a","b","test")
    assert [n for n,_ in seen] == list("abcaaacb")
    p.save(dict(id="b",url="https://b.invalid",models=["other"]), "")
    with pytest.raises(ValueError,match="needs_model"):
        resolve(p,"chat/b")
