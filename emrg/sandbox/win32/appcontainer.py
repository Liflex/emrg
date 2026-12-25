"""Start a zero-capability AppContainer in a disposable directory on Windows.

Use a unique SID per invocation. Never change ACLs on the supplied project.
"""
from contextlib import ExitStack
import ctypes as c
import msvcrt
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

from .ffi import JobExtendedLimitInformation, ProcessInformation, StartupInfoW

P = c.c_void_p
D = c.c_uint32
N = c.c_size_t
W = c.c_wchar_p
ref = c.byref


class Startup(c.Structure):
    _fields_ = [("base", StartupInfoW), ("attributes", P)]


class Capabilities(c.Structure):
    _fields_ = [("sid", P), ("caps", P), ("count", D), ("reserved", D)]


def _call(dll, name, result, *types):
    fn = getattr(dll, name)
    fn.argtypes = types
    fn.restype = result
    return fn


def check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())
    return ok


def execute(argv: list[str], job_dir: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    kernel = c.WinDLL("kernel32", use_last_error=True)
    adv = c.WinDLL("advapi32", use_last_error=True)
    env = c.WinDLL("userenv", use_last_error=True)
    close = _call(kernel, "CloseHandle", D, P)
    with ExitStack() as stack:
        sid = P()
        name = "Liflex.EMRG." + uuid4().hex
        create_profile = _call(env, "CreateAppContainerProfile", D, W, W, W, P, D, P)
        hr = create_profile(name, name, name, None, 0, ref(sid))
        if hr:
            raise OSError(hr, "AppContainer SID")
        stack.callback(_call(env, "DeleteAppContainerProfile", D, W), name)
        stack.callback(_call(adv, "FreeSid", P, P), sid)
        text = W()
        check(_call(adv, "ConvertSidToStringSidW", D, P, P)(sid, ref(text)))
        stack.callback(_call(kernel, "LocalFree", P, P), text)
        root = os.environ["SystemRoot"]
        system = Path(root) / "System32"
        subprocess.run([str(system / "icacls.exe"), str(job_dir), "/grant",
                        f"*{text.value}:(OI)(CI)M"], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        handles = []
        streams = []
        for i in range(3):
            stream = stack.enter_context(tempfile.TemporaryFile())
            streams.append(stream)
            h = msvcrt.get_osfhandle(stream.fileno())
            handles.append(h)
        init = _call(kernel, "InitializeProcThreadAttributeList", D, P, D, D, P)
        size = N()
        init(None, 2, 0, ref(size))
        attrs = c.create_string_buffer(size.value)
        check(init(attrs, 2, 0, ref(size)))
        stack.callback(_call(kernel, "DeleteProcThreadAttributeList", None, P), attrs)
        update = _call(kernel, "UpdateProcThreadAttribute", D, P, D, N, P, N, P, P)
        caps = Capabilities(sid, None, 0, 0)
        allowed = (P * 3)(*handles)
        for attribute, data in [(0x20009, caps), (0x20002, allowed)]:
            check(update(attrs, 0, attribute, ref(data), c.sizeof(data), None, None))
        info = Startup()
        info.base.cb = c.sizeof(info)
        info.base.dwFlags = 0x101
        info.base.hStdInput, info.base.hStdOutput, info.base.hStdError = handles
        info.attributes = c.cast(attrs, P)
        job = check(_call(kernel, "CreateJobObjectW", P, P, W)(None, None))
        stack.callback(close, job)
        limits = JobExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = 0x2000
        check(_call(kernel, "SetInformationJobObject", D, P, D, P, D)(
            job, 9, ref(limits), c.sizeof(limits)))
        proc = ProcessInformation()
        create = _call(kernel, "CreateProcessW", D, W, W, P, P, D, D, P, W, P, P)
        variables = {"SystemRoot": root, "PATH": str(system), "TEMP": str(job_dir),
                     "TMP": str(job_dir), "ComSpec": str(system / "cmd.exe"),
                     "LOCALAPPDATA": os.environ["LOCALAPPDATA"], "APPDATA": os.environ["APPDATA"],
                     "USERPROFILE": os.environ["USERPROFILE"], "windir": root}
        block = c.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(variables.items())) + "\0")
        cmd = c.create_unicode_buffer(subprocess.list2cmdline(argv))
        try:
            for h in handles:
                os.set_handle_inheritable(h, True)
            check(create(argv[0], cmd, None, None, True, 0x08080404, block, str(job_dir),
                         ref(info), ref(proc)))
        finally:
            for h in handles:
                os.set_handle_inheritable(h, False)
        stack.callback(close, proc.hProcess)
        stack.callback(close, proc.hThread)
        if not _call(kernel, "AssignProcessToJobObject", D, P, P)(job, proc.hProcess):
            _call(kernel, "TerminateProcess", D, P, D)(proc.hProcess, 1)
            check(False)
        check(_call(kernel, "ResumeThread", D, P)(proc.hThread) != 0xffffffff)
        waited = _call(kernel, "WaitForSingleObject", D, P, D)(proc.hProcess, int(timeout * 1000))
        if waited == 258:
            raise subprocess.TimeoutExpired(argv, timeout)
        check(waited == 0)
        code = D()
        check(_call(kernel, "GetExitCodeProcess", D, P, P)(proc.hProcess, ref(code)))
        _call(kernel, "TerminateJobObject", D, P, D)(job, 1)
        for stream in streams[1:]:
            stream.seek(0)
        return subprocess.CompletedProcess(argv, code.value, *(s.read(1024 * 1024) for s in streams[1:]))
