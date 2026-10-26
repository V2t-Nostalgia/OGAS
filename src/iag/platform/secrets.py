"""OS-protected secrets kept outside the desktop's public configuration."""

from __future__ import annotations

import base64
import ctypes
import json
import os
from pathlib import Path


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, decrypt: bool) -> bytes:
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = _Blob()
    if decrypt:
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)
        )
    else:
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(source), "OGAS", None, None, None, 0, ctypes.byref(target)
        )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


class SecretStore:
    def __init__(self, path: Path):
        self.path = path
        self._values = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        )

    def set(self, key: str, value: str) -> None:
        if not value:
            self._values.pop(key, None)
        else:
            raw = value.encode()
            protected = _dpapi(raw, False) if os.name == "nt" else raw
            self._values[key] = {
                "protection": "dpapi" if os.name == "nt" else "file-permissions",
                "value": base64.b64encode(protected).decode(),
            }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._values), encoding="utf-8")
        if os.name != "nt":
            temporary.chmod(0o600)
        temporary.replace(self.path)

    def get(self, key: str) -> str | None:
        record = self._values.get(key)
        if not record:
            return None
        raw = base64.b64decode(record["value"])
        if record["protection"] == "dpapi":
            if os.name != "nt":
                raise RuntimeError("This credential is protected by Windows DPAPI.")
            raw = _dpapi(raw, True)
        return raw.decode()
