"""Local command client. Ordinary chat never grants permission."""
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4


def command(line,sid):
    tokens = line.strip().split(maxsplit=1)
    if tokens and tokens[0].casefold() == "/notes":
        if len(tokens) == 1:
            return dict(op="notes", action="list", sid=sid)
        action = tokens[1].casefold()
        if action in ("stop", "resume", "status"):
            return dict(op="initiative", action=action)
        raise ValueError("Invalid notes command")
    if tokens and tokens[0].casefold() == "/note":
        args = tokens[1] if len(tokens) == 2 else ""
        add = args.split(maxsplit=1)
        if len(add) == 2 and add[0] == "add":
            return dict(op="notes", action="add", text=add[1], sid=sid)
        if args.isdecimal():
            return dict(op="notes", action="get", id=int(args), sid=sid)
        parts = args.split(maxsplit=3)
        if len(parts) < 3 or parts[0] not in {"append","now","defer","forbid","cancel","delete"}:
            raise ValueError("Invalid note command")
        action, number, version, *text = parts
        return dict(op="notes", action=action, id=int(number), version=int(version),
                    sid=sid, text=" ".join(text))
    if line.startswith("/model "):
        _,provider,model = line.split(maxsplit=2)
        return dict(op="select",scope="chat/"+sid,provider=provider,model=model)
    if line.startswith("/decide "):
        _,cid,rev,version,action,*comment = line.split(maxsplit=5)
        return dict(op="decide",id=cid,rev=int(rev),version=int(version),
                    action=action,comment=" ".join(comment))
    if line == "/changes":
        return dict(op="list")
    if line == "/status":
        return dict(op="snapshot")
    return dict(op="send",sid=sid,body=line)


def request(op,payload,rid):
    from bootstrap.launch import request as send
    return send(default_root(),dict(payload,op=op,rid=rid))


def default_root():
    return Path(os.environ["LOCALAPPDATA"])/"EMRG Liflex"


def main():
    import argparse
    from emrg.__main__ import _harden_redirected_output
    _harden_redirected_output()
    parser = argparse.ArgumentParser(prog="emrg", description="EMRG — Liflex local chat")
    parser.add_argument("--gui",action="store_true",help="open the prepared local window")
    args = parser.parse_args()
    root = default_root()
    if not (root/"install.json").is_file():
        raise SystemExit("Prepare the fork with scripts/Prepare-Fork.ps1 first.")
    config = json.loads((root/"install.json").read_text(encoding="utf8"))
    python = config["python"]
    raise SystemExit(subprocess.call([python,"-I","-B",config.get("launcher",str(root/"launch.py")),"gui" if args.gui else "cli",str(root)]))


def cli(send):
    sid = "main"
    print("/chat <сеанс>   /model <провайдер> <модель>   /changes   /decide <номер> <редакция> <версия> <действие>   /status   /quit")
    print("/notes   /note <номер>   /note add <текст>   /note append|now|defer|forbid|cancel|delete <номер> <версия> [текст]")
    print("/notes status   /notes stop   /notes resume")
    uncertain = {}
    while True:
        try:
            line = input(sid+"> ").strip()
            if line == "/quit":
                return 0
            if line.startswith("/chat "):
                sid = line.split()[1]
                continue
            if not line:
                continue
            payload = command(line, sid)
            writing = payload["op"] == "notes" and payload["action"] not in ("list", "get")
            key = json.dumps(payload, sort_keys=True)
            rid = uncertain.setdefault(key, uuid4().hex) if writing else uuid4().hex
            data = dict(payload, rid=rid)
            reply = send(data)
            if writing and reply.get("status") in ("ok", "stale", "invalid", "conflict", "missing"):
                uncertain.pop(key, None)
            if data["op"] == "send" and reply["status"] == "ok":
                import time
                while True:
                    time.sleep(.35)
                    rows = send({"op":"snapshot"}).get("messages",[])
                    msg = next((r for r in rows if r["rid"] == data["rid"]),None)
                    if msg and msg["state"] in ("done","failed","inspect"):
                        print(msg["result"] or msg["state"])
                        break
            else:
                print(json.dumps(reply,ensure_ascii=False,indent=2))
        except (ValueError,OSError,EOFError,KeyboardInterrupt) as exc:
            print(type(exc).__name__)
            if isinstance(exc,(EOFError,KeyboardInterrupt)):
                return 0
