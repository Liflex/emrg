import asyncio
import json
import pytest
from emrg.fork.evolution import cycle, render_task
from emrg.fork.cards import Cards
from emrg.fork.state import open_state
from tests.test_fork_trees import repository


def test_two_cycles_without_github(tmp_path):
    repo,base = repository(tmp_path)
    db = open_state(tmp_path,"one")
    cards = Cards(db)
    prompts = []
    async def propose(prompt):
        prompts.append(prompt)
        return json.dumps(dict(summary="fix",files={"owned.py":"value = 1"}))
    task = dict(kind="feedback", repo=repo,root=tmp_path/"trees",base=base,
                context=dict(feedback="do it",comment="note",tool_result="ok"),
                paths=["owned.py"], propose=propose,modules={})
    cid = asyncio.run(cycle(db,task))
    c = cards.get(cid)
    assert c["checks"]["ok"] and "value = 1" in c["diff"]
    assert cards.decide(cid,1,c["version"],"reject","reject") == "rejected"
    assert asyncio.run(cycle(db,task)) is None
    assert "rejected" in prompts[1] and "do it" in prompts[0] and "tool_result" in prompts[0]
    assert (repo/"owned.py").read_text() == "original"
    with pytest.raises(ValueError):
        render_task("unknown",{})
