"""A private Codex app-server process for one EMRG model call. No terminal automation."""
import asyncio
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

# isolatedDynamicTools is experimental. Do not silently downgrade after a CLI update.
TESTED = {"0.180.0"}
ERRORS = {
    "codex_missing": "Не найден Codex CLI. Установите его для Windows.",
    "codex_login": "Войдите в ChatGPT командой codex login и повторите проверку.",
    "codex_account": "Аккаунт изменился. Подключите его как нового провайдера.",
    "codex_unsupported": "Версия или настройки Codex не поддерживают проверенный режим изоляции.",
    "codex_failed": "Проверьте доступ к выбранной модели, соединение и лимиты Codex.",
    "codex_in_use": "Сначала измените назначение используемой модели.",
    "codex_suppressed": "Codex ограничил показ ответа. Действие не выполнено.",
    "codex_format": "Не удалось проверить ответ Codex. Действие не выполнено.",
    "codex_vision": "Это подключение принимает только текст. Выберите модель с поддержкой изображений.",
}


class CodexError(RuntimeError):
    def __init__(self, code="codex_failed"):
        self.code = code
        super().__init__("Codex · " + ERRORS[code])


def executable():
    # A project, PATH entry or provider setting must never supply a command.
    arch = "arm64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64" else "x64"
    target = "aarch64" if arch == "arm64" else "x86_64"
    candidates = [
        ("APPDATA", "npm/node_modules/@openai/codex/node_modules/@openai/"
         f"codex-win32-{arch}/vendor/{target}-pc-windows-msvc/bin/codex.exe"),
        ("LOCALAPPDATA", "Programs/OpenAI/Codex/bin/codex.exe"),
    ]
    for key, rel in candidates:
        root = Path(os.environ.get(key, ""))
        path = root / rel
        if root.is_absolute() and path.is_file():
            return path
    raise CodexError("codex_missing")


def launch_args():
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT", "COMSPEC",
               "SYSTEMDRIVE", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
               "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    args = [str(executable()), "app-server", "--listen", "stdio://"]
    for setting in ('model_provider="openai"', 'sandbox_mode="read-only"', 'approval_policy="never"',
                    'analytics.enabled=false', 'feedback.enabled=false', 'check_for_update_on_startup=false',
                    'web_search="disabled"'):
        args.extend(["-c", setting])
    return args, env


class Server:
    def __init__(self, process):
        self.process = process
        self.sequence = 0
        self.bound = False

    async def send(self, **msg):
        self.process.stdin.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
        await self.process.stdin.drain()

    async def receive(self):
        raw = await self.process.stdout.readline()
        if not raw:
            raise CodexError()
        msg = json.loads(raw)
        if "method" in msg and "id" in msg:
            # Even a legitimate approval prompt is unexpected. Never dispatch a tool here.
            await self.send(id=msg["id"], error={"code": -32601, "message": "Unavailable"})
            raise CodexError("codex_unsupported")
        if msg.get("method") == "model/rerouted":
            raise CodexError()
        if self.bound and msg.get("method") == "account/updated":
            if msg.get("params", {}).get("reason") != "workspaceRoutingReady":
                raise CodexError("codex_account")
        return msg

    async def rpc(self, method, **params):
        self.sequence += 1
        await self.send(id=self.sequence, method=method, params=params)
        while True:
            msg = await self.receive()
            if "method" in msg:
                continue
            if msg.get("id") != self.sequence or "result" not in msg:
                raise CodexError("codex_unsupported" if method == "thread/start" else "codex_failed")
            return msg["result"]

    async def initialize(self):
        info = await self.rpc("initialize", clientInfo={"name": "emrg_liflex", "version": "1.0.0"},
                              capabilities={"experimentalApi": True})
        await self.send(method="initialized", params={})
        if info["userAgent"].split()[0] not in {"emrg_liflex/" + v for v in TESTED}:
            raise CodexError("codex_unsupported")

    async def identity(self):
        # A display name is not an account identifier. Wait for the CLI's actual workspace.
        for _ in range(20):
            reply = await self.rpc("account/read", refreshToken=False)
            account = reply.get("account") or {}
            if account.get("type") != "chatgpt" or not reply.get("userId"):
                raise CodexError("codex_login")
            routing = reply.get("workspaceRouting") or {}
            if routing.get("chatgptAccountId") and routing.get("backendOrigin"):
                binding = json.dumps([reply["userId"], routing["chatgptAccountId"], routing["backendOrigin"]])
                self.bound = True
                return sha256(binding.encode()).hexdigest()
            await asyncio.sleep(.2)
        raise CodexError("codex_account")

    async def start(self, model, base, developer):
        reply = await self.rpc("thread/start", modelProvider="openai", model=model,
                               ephemeral=True, environments=[], isolatedDynamicTools=True,
                               dynamicTools=[], baseInstructions=base, developerInstructions=developer)
        if not (reply.get("isolatedDynamicTools") is True
                and reply.get("modelProvider") == "openai" and reply.get("model") == model
                and reply.get("instructionSources") == [] and reply["thread"].get("ephemeral") is True
                and reply["sandbox"]["type"] == "readOnly" and reply["approvalPolicy"] == "never"):
            raise CodexError("codex_unsupported")
        return reply["thread"]["id"]

    async def interrupt(self, thread, turn):
        with suppress(Exception):
            async with asyncio.timeout(2):
                await self.send(id=self.sequence + 1, method="turn/interrupt",
                                params={"threadId": thread, "turnId": turn})
                while True:
                    event = await self.receive()
                    params = event.get("params", {})
                    if (event.get("method") == "turn/completed" and params.get("threadId") == thread
                            and params["turn"]["id"] == turn):
                        return


async def stop(process):
    with suppress(Exception):
        process.stdin.close()
    try:
        await asyncio.wait_for(process.wait(), 2)
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


@asynccontextmanager
async def connect():
    try:
        args, env = launch_args()
        with tempfile.TemporaryDirectory(prefix="emrg-codex-") as cwd:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=8 * 1024 * 1024,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                server = Server(proc)
                async with asyncio.timeout(20):
                    await server.initialize()
                yield server
            finally:
                cleanup = asyncio.create_task(stop(proc))
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
    except (OSError, ValueError, TimeoutError, TypeError, KeyError, IndexError, AttributeError):
        # Never pass through JSON-RPC payloads, account fields or child diagnostics.
        raise CodexError() from None


async def discover():
    async with connect() as server, asyncio.timeout(25):
        identity = await server.identity()
        models = {}
        cursor = None
        for _ in range(10):
            page = await server.rpc("model/list", modelProvider="openai", includeHidden=False, cursor=cursor)
            for m in page["data"]:
                name = m["model"]
                if not m.get("hidden") and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", name):
                    models[name] = [e["reasoningEffort"] for e in m["supportedReasoningEfforts"]
                                    if e["reasoningEffort"] in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if not models:
            raise CodexError()
        await server.start(next(iter(models)), "EMRG", "Connection check only.")
        if await server.identity() != identity:
            raise CodexError("codex_account")
        return identity, models
