import asyncio
from types import SimpleNamespace
from emrg.fork.instance import Runtime
from emrg.fork.journal import Journal
from emrg.fork.state import open_state


def test_stream_keeps_every_chunk(tmp_path,monkeypatch):
    journal=Journal(open_state(tmp_path,"one"))
    journal.enqueue("one","main","request")
    journal.receive("one",1)
    class Client:
        async def chat_stream(self,messages):
            for value in ("hello ",None,"world"):
                yield {"content":value}
        async def close(self):
            pass
    route=SimpleNamespace(client=lambda _:Client())
    monkeypatch.setattr("emrg.fork.instance.resolve",lambda *_:route)
    runtime = SimpleNamespace(
        journal=journal,
        generation=1,
        partial={},
        profiles=None,
        history=lambda: [],
        initiative_runtime=SimpleNamespace(observing=False),
    )
    asyncio.run(Runtime.turn(runtime,"one","main","request"))
    assert journal.db.execute("SELECT result FROM jobs").fetchone()[0]=="hello world"
