"""Independent local owner client for a stable Liflex installation."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__:
    from .authority import Authority
else:
    # -I removes the script directory. Use only this installed script's sibling.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from authority import Authority


def _native_confirm(proposal):
    if os.name != "nt":
        return False
    body = json.dumps(proposal, sort_keys=True, indent=2, ensure_ascii=True)
    message = "Подтвердить точную редакцию для защищённого применения?\n\n" + body
    dialog = ctypes.WinDLL("user32", use_last_error=True).MessageBoxW
    dialog.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
    dialog.restype = ctypes.c_int
    return dialog(None, message, "EMRG Liflex — решение владельца", 0x10134) == 6


def confirm(authority, rid):
    proposals = authority.pending(rid)
    if len(proposals) != 1 or not _native_confirm(proposals[0]):
        return False
    return authority._confirm(proposals[0])


def main(argv=None, *, root=None):
    parser = argparse.ArgumentParser(description="Независимые решения владельца EMRG Liflex")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("pending", help="Показать редакции, ожидающие подтверждения")
    commands.add_parser("stop", help="Остановить инициативы и отозвать ожидающие решения")
    commands.add_parser("resume", help="Снять независимую остановку инициатив")
    decision = commands.add_parser("confirm", help="Подтвердить точную редакцию в системном окне")
    decision.add_argument("rid")
    args = parser.parse_args(argv)
    auth = Authority(Path(__file__).resolve().parent if root is None else root)
    try:
        if args.action == "pending":
            print(json.dumps(auth.pending()))
        elif args.action == "stop":
            auth.stop()
            print("Инициативы остановлены.")
        elif args.action == "resume":
            auth.resume()
            print("Независимая остановка снята.")
        elif confirm(auth, args.rid):
            print("Подтверждение записано. Оно вступит в силу после проверки защищённого запуска.")
        else:
            print("Подтверждение отсутствует или устарело.", file=sys.stderr)
            return 1
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"Действие заблокировано ({type(exc).__name__}).", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
