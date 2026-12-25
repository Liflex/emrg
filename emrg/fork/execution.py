"""Run a disposable copy. No fallback to a host shell."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from emrg.sandbox.contract import SandboxUnavailableError


def run_isolated(argv: list[str], workspace: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    if os.name != "nt" or not argv or not Path(argv[0]).is_absolute() or timeout <= 0:
        raise SandboxUnavailableError("fork", "Windows isolation and absolute executable required")
    if not workspace.is_dir() or workspace.is_symlink() or workspace == workspace.parent:
        raise SandboxUnavailableError("fork", "Invalid job directory")
    from emrg.sandbox.win32.appcontainer import execute

    def checked(folder, names):
        for name in names:
            info = (Path(folder) / name).lstat()
            if (name.lower() in {".git", ".emrg", ".env", ".superpowers"}
                    or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
                raise SandboxUnavailableError("fork", "Non-exportable job input")
        return []

    try:
        with tempfile.TemporaryDirectory(prefix="emrg-job-") as scratch:
            job = Path(scratch) / "job"
            shutil.copytree(workspace, job, ignore=checked)
            return execute(argv, job, timeout)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SandboxUnavailableError("fork", "Isolated worker unavailable") from exc
