"""Serialized, link-checked file operations for the local persona journal."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import time


class UnsafeFile(OSError):
    pass


_UNCHECKED = object()
_GIT_SCOPE = ContextVar("private_storage_git_scope", default=None)
_IGNORE = b"*\n"


def _info(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise UnsafeFile("Links are not allowed in persona storage")
    return info


def _windows_name(name):
    return (not any(char in name for char in ':*?"<>|')
            and name == name.rstrip(" .")
            and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]",
                                 name.split(".")[0], re.I))


def location(root, installation):
    path = Path(root)
    if (not path.is_absolute() or ".." in path.parts
            or os.name == "nt" and (
                not re.fullmatch(r"[a-zA-Z]:", path.drive)
                or not all(_windows_name(name) for name in (*path.parts[1:], installation)))):
        raise ValueError("Persona storage requires a local absolute directory")
    return path / installation / "persona"


def _sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _directory(path, *, create=False, inherited_git=None):
    scope = _GIT_SCOPE.get()
    if scope is not None and path.is_relative_to(scope[0]):
        inherited_git = scope[1]
    for parent in (*reversed(path.parents), path):
        info = _info(parent)
        if info is None and create:
            # Only an ordinary directory created here or by a competing open is valid.
            parent.mkdir(mode=0o700, exist_ok=True)
            info = _info(parent)
            _sync_directory(parent.parent)
        if info is None:
            return False
        if not stat.S_ISDIR(info.st_mode):
            raise UnsafeFile("Expected persona directory")
        marker = _info(parent / ".git")
        if marker is not None and (parent != inherited_git or not stat.S_ISDIR(marker.st_mode)):
            raise UnsafeFile("Persona storage must be outside Git")
    return True


def _inherited_home(folder):
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute() or ".." in local.parts or not folder.is_relative_to(local):
        return None
    home = Path.home()
    if local != home and local.is_relative_to(home) and _info(home / ".git") is not None:
        return home
    return None


def _check_untracked(home, folder):
    scope = folder.relative_to(home).as_posix()
    search = os.pathsep.join(part for part in os.get_exec_path() if Path(part).is_absolute())
    git = shutil.which("git.exe" if os.name == "nt" else "git", path=search)
    if git is None or not Path(git).is_absolute():
        raise UnsafeFile("Could not find Git for the private storage index check")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            [git, "--no-optional-locks", "-c", "core.fsmonitor=false",
             f"--git-dir={home / '.git'}", f"--work-tree={home}",
             "ls-files", "--cached", "-z", "--", f":(top,icase,literal){scope}"],
            cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=3, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.SubprocessError as exc:
        raise UnsafeFile("Could not check the private storage Git index") from exc
    if result.stdout:
        raise UnsafeFile("Private storage contains Git-indexed paths")


def _create_ignored_store(folder):
    # Publish a directory already containing its guard, even when two processes open it.
    with TemporaryDirectory(prefix=".emrg-private-", dir=folder.parent) as temp:
        stage = Path(temp) / "store"
        stage.mkdir(mode=0o700)
        with (stage / ".gitignore").open("xb") as stream:
            stream.write(_IGNORE)
            stream.flush()
            os.fsync(stream.fileno())
        _sync_directory(stage)
        try:
            stage.rename(folder)
        except OSError:
            if not folder.is_dir():
                raise
        _sync_directory(folder.parent)


def _regular(path):
    if not _directory(path.parent):
        return None
    info = _info(path)
    if info is not None and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise UnsafeFile("Expected an unlinked persona file")
    return info


def _verify_fd(path, fd):
    info = _regular(path)
    opened = os.fstat(fd)
    if (info is None or opened.st_nlink != 1
            or (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino)):
        raise UnsafeFile("Persona file changed while opening")


def read(path):
    if _regular(path) is None:
        return None
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        _verify_fd(path, fd)
        data = stream.read()
        _verify_fd(path, fd)
        return data


def _replace(source, target):
    if os.name == "nt":
        import ctypes

        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
        move.restype = ctypes.c_int
        # MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH
        if not move(str(source), str(target), 0x9):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(source, target)
        _sync_directory(target.parent)
        if target.parent != source.parent:
            _sync_directory(source.parent)


def remove(path, *, expected=_UNCHECKED):
    if _regular(path) is not None and (expected is _UNCHECKED or read(path) == expected):
        path.unlink()
        _sync_directory(path.parent)


def write(scratch, target, data, *, expected=_UNCHECKED):
    _directory(target.parent, create=True)
    _regular(target)
    with scratch.open("xb") as stream:
        _verify_fd(scratch, stream.fileno())
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    _regular(scratch)
    _regular(target)
    if expected is not _UNCHECKED and read(target) != expected:
        remove(scratch)
        return False
    _replace(scratch, target)
    return True


@contextmanager
def locked(folder, *, create=True):
    home = _inherited_home(folder)
    if home is None:
        if not _directory(folder, create=create):
            raise UnsafeFile("Persona storage is missing")
        with _lock_file(folder, create=create):
            yield
        return

    exists = _directory(folder, inherited_git=home)
    if not exists:
        if not create:
            raise UnsafeFile("Persona storage is missing")
        _check_untracked(home, folder)
        _directory(folder.parent, create=True, inherited_git=home)
        _create_ignored_store(folder)
    token = _GIT_SCOPE.set((folder, home))
    try:
        guard = folder / ".gitignore"
        if read(guard) != _IGNORE:
            raise UnsafeFile("Private storage Git ignore is missing or changed")
        with _lock_file(folder, create=create):
            _check_untracked(home, folder)
            if read(guard) != _IGNORE:
                raise UnsafeFile("Private storage Git ignore is missing or changed")
            yield
    finally:
        _GIT_SCOPE.reset(token)


@contextmanager
def _lock_file(folder, *, create=True):
    path = folder / ".lock"
    _regular(path)
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | (os.O_CREAT if create else 0), 0o600)
    try:
        _verify_fd(path, fd)
        deadline = time.monotonic() + 5
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not create or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
        _verify_fd(path, fd)
        yield
    finally:
        os.close(fd)
