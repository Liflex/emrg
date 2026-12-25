"""References are random and immutable so in-flight routes keep their key."""
import ctypes as c
from pathlib import Path
import uuid


class _Blob(c.Structure):
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


def _dpapi(data: bytes, decrypt: bool) -> bytes:
    crypt = c.WinDLL("crypt32", use_last_error=True)
    buf = c.create_string_buffer(data)
    source = _Blob(len(data), c.cast(buf, c.c_void_p))
    dest = _Blob()
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(c.byref(source), None, None, None, None, 1, c.byref(dest)):
        raise OSError("Windows user vault unavailable")
    try:
        return c.string_at(dest.data, dest.size)
    finally:
        c.memset(dest.data, 0, dest.size)
        c.windll.kernel32.LocalFree(c.c_void_p(dest.data))


class Vault:
    def __init__(self, path: Path):
        self.path = path

    def _file(self, ref: str) -> Path:
        return self.path / uuid.UUID(ref).hex

    def put(self, ref: str, value: str) -> None:
        encrypted = _dpapi(value.encode(), False)
        self.path.mkdir(exist_ok=True, parents=True)
        with self._file(ref).open("xb") as file:
            file.write(encrypted)

    def get(self, ref: str) -> str:
        return _dpapi(self._file(ref).read_bytes(), True).decode() if ref else ""
