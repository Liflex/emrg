from emrg.fork.client import command


def test_client():
    assert command("/model A B","s") == dict(op="select",scope="chat/s",provider="A",model="B")
    assert command("accept 1","s")["op"] == "send"
    assert command("/decide c 1 3 accept","s") == dict(op="decide",id="c",rev=1,version=3,
                                                      action="accept",comment="")
