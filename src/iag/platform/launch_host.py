"""The only platform-specific part of game launch: process probes, known folders, loader exec.

Everything else in :mod:`iag.platform.launch` is host-independent and is tested
with a fake host.  Nothing here creates, suspends or attaches to a game process;
the loader subprocess is the only thing started.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Protocol


CREATE_BREAKAWAY_FROM_JOB = 0x01000000
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x0800
JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK = 0x1000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


class LaunchHost(Protocol):
    def processes(self) -> list[dict]: ...
    def default_user_dir(self) -> Path | None: ...
    def steam_root(self) -> Path | None: ...
    def run_loader(self, argv: list[str], *, timeout: float, breakaway: bool = True, claims_file: str | None = None) -> int: ...
    def job_limits(self) -> dict | None: ...
    def process_start_ticks(self, pid: int) -> str | None: ...


def _documents_dir() -> Path | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}; follows OneDrive redirection.
    folder = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
    pointer = ctypes.c_wchar_p()
    shell32 = ctypes.windll.shell32
    if shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(pointer)) != 0:
        return None
    try:
        return Path(pointer.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(pointer)


def pipe_busy(endpoint: str | None) -> bool:
    """The pipe exists, but every instance is serving another client."""
    if not endpoint or os.name != "nt":
        return False
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitNamedPipeW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32)
    return not kernel32.WaitNamedPipeW(endpoint, 1) and ctypes.get_last_error() == 121


def wait_for_pipe(endpoint: str | None, timeout: float = 5.0) -> bool:
    """Wait until a runtime pipe instance is listening (each client consumes one instance)."""
    if not endpoint or os.name != "nt":
        return bool(endpoint)
    import ctypes
    import time

    wait = ctypes.WinDLL("kernel32").WaitNamedPipeW
    wait.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32)
    deadline = time.monotonic() + timeout
    while True:
        if wait(endpoint, 200):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


class SystemLaunchHost:
    def processes(self) -> list[dict]:
        import psutil

        rows = []
        for process in psutil.process_iter(["pid", "name", "exe"]):
            info = process.info
            rows.append({"pid": info["pid"], "name": info.get("name") or "", "exe": info.get("exe")})
        return rows

    def default_user_dir(self) -> Path | None:
        if sys.platform == "win32":
            documents = _documents_dir()
            return documents / "Paradox Interactive" / "Stellaris" if documents else None
        return Path.home() / ".local" / "share" / "Paradox Interactive" / "Stellaris"

    def steam_root(self) -> Path | None:
        if sys.platform == "win32":
            import winreg

            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    value, _ = winreg.QueryValueEx(key, "SteamPath")
                return Path(value)
            except OSError:
                return None
        candidate = Path.home() / ".local" / "share" / "Steam"
        return candidate if candidate.is_dir() else None

    def job_limits(self) -> dict | None:
        """Limits of the job object this process runs in (``None`` outside a job / off Windows)."""
        if os.name != "nt":
            return None
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        in_job = wintypes.BOOL()
        if not kernel32.IsProcessInJob(kernel32.GetCurrentProcess(), None, ctypes.byref(in_job)) or not in_job.value:
            return None

        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("limit_flags", wintypes.DWORD),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t),
                        ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("p", ctypes.c_size_t * 4)]

        info = Extended()
        kernel32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                       ctypes.c_void_p)
        if not kernel32.QueryInformationJobObject(None, 9, ctypes.byref(info), ctypes.sizeof(info), None):
            return {"in_job": True, "queried": False, "error": ctypes.get_last_error()}
        flags = info.basic.limit_flags
        return {"in_job": True, "queried": True, "limit_flags": flags,
                "breakaway_ok": bool(flags & JOB_OBJECT_LIMIT_BREAKAWAY_OK),
                "silent_breakaway_ok": bool(flags & JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK),
                "kill_on_job_close": bool(flags & JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)}

    def run_loader(self, argv: list[str], *, timeout: float, breakaway: bool = True, claims_file: str | None = None) -> int:
        flags = 0
        if os.name == "nt":
            # The game must outlive OGAS. Electron (libuv) runs the backend in a kill-on-close
            # job object that allows breakaway; the loader leaves it, so the game is not in it.
            flags = int(subprocess.CREATE_NO_WINDOW) | (CREATE_BREAKAWAY_FROM_JOB if breakaway else 0)
        # The result file is the loader's output; its stdio must not be pipes the game could
        # inherit or block on.
        environment = os.environ.copy()
        environment.pop("OGAS_MANAGED_EMPIRE_CLAIMS_FILE", None)
        if claims_file:
            environment["OGAS_MANAGED_EMPIRE_CLAIMS_FILE"] = claims_file
        completed = subprocess.run(argv, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=timeout, check=False, creationflags=flags)
        return completed.returncode

    def process_start_ticks(self, pid: int) -> str | None:
        """FILETIME creation ticks of a live process (the loader's process_creation_time format)."""
        if os.name != "nt":
            return None
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != STILL_ACTIVE:
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return None
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel32.CloseHandle(handle)
