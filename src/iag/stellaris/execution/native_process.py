"""Exact Linux session identity and read-only process observations."""
from __future__ import annotations
import hashlib
import json
import os
import struct
import weakref
from pathlib import Path
from dataclasses import dataclass

def write_new(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=True, separators=(",", ":")))
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


class SessionChanged(RuntimeError):
    """Native research must not follow a new process, runtime or world."""


class ReadOnlyProcessMemory:
    """One lazy read-only descriptor for an explicitly bounded process session.

    Retaining the descriptor does not cache bytes or authorize a new identity.
    Callers still check their process/world before and after each observation.
    """

    def __init__(self, process: Path) -> None:
        self.process = process
        self._fd = None
        self._finalizer = None
        self._closed = False
        self.open_count = 0

    def read(self, address: int, size: int) -> bytes:
        if self._closed:
            raise SessionChanged("Process-memory session is closed")
        if self._fd is None:
            self._fd = os.open(self.process / "mem", os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
            self._finalizer = weakref.finalize(self, os.close, self._fd)
            self.open_count += 1
        value = os.pread(self._fd, size, address)
        if len(value) != size:
            raise OSError("Short process-memory read")
        return value

    def release(self) -> None:
        """Release after a failed observation; reopening still needs caller checks."""
        if self._finalizer is not None:
            self._finalizer()
            self._finalizer = None
        self._fd = None

    def close(self) -> None:
        self._closed = True
        self.release()


@dataclass(frozen=True)
class Settings:
    pid: int
    process_start_ticks: str
    world_identity: int
    binary_sha256: str
    world_global_rva: int
    date_offset: int
    layout_source: str
    baseline: str
    sdk: str
    save_root: str
    started_ns: int
    endpoint: str = "/tmp/iag-stellaris-native.sock"
    poll_seconds: float = 30.0
    max_hours: float = 12.0
    commands_per_round: int = 3
    candidates_per_command: int = 4
    cooldown_seconds: float = 600.0
    fallback_seconds: float = 1800.0
    max_backoff_seconds: float = 7200.0
    archive_limit_bytes: int = 2 * 1024**3
    disk_reserve_bytes: int = 2 * 1024**3

    def __post_init__(self) -> None:
        if (
            self.pid <= 0
            or self.world_identity <= 0
            or not 0 < self.world_global_rva < 0x10000000
            or not 0 < self.date_offset < 0x10000
            or not 10 <= self.poll_seconds <= 3600
            or not 0 < self.max_hours <= 24
            or not 1 <= self.commands_per_round <= 4
            or not 1 <= self.candidates_per_command <= 4
            or not 120 <= self.cooldown_seconds <= self.max_backoff_seconds
            or self.fallback_seconds < self.cooldown_seconds
        ):
            raise ValueError("Unsafe incremental research bounds")


class ProcessObservation:
    """Exact-build observations; never calls native functions or writes memory."""

    def __init__(self, settings: Settings, sdk: dict) -> None:
        self.s = settings
        self.process = Path("/proc") / str(settings.pid)
        executable = (self.process / "exe").resolve(strict=True)
        with executable.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != settings.binary_sha256:
            raise SessionChanged("Executable fingerprint changed")
        self.executable = str(executable)
        self.databases = sdk.get("object_databases", [])
        self.memory = ReadOnlyProcessMemory(self.process)

    def close(self) -> None:
        self.memory.close()

    def _check_identity(self) -> None:
        check_process({"pid": self.s.pid, "start_ticks": self.s.process_start_ticks,
                       "executable": self.executable})

    def snapshot(self, relevant_types: set[str]) -> dict:
        try:
            return self._snapshot(relevant_types)
        except SessionChanged:
            self.close()
            raise
        except OSError:
            self.memory.release()
            raise

    def _snapshot(self, relevant_types: set[str]) -> dict:
        self._check_identity()
        mappings = (self.process / "maps").read_text().splitlines()
        bases = {
            int(line.split()[0].split("-")[0], 16)
            for line in mappings
            if line.split()[-1] == self.executable and int(line.split()[2], 16) == 0
        }
        if len(bases) != 1:
            raise SessionChanged("ELF image mapping changed")
        base = bases.pop()
        read = self.memory.read

        def u64(address: int) -> int:
            return struct.unpack("<Q", read(address, 8))[0]

        def u32(address: int) -> int:
            return struct.unpack("<I", read(address, 4))[0]

        try:
            world = u64(base + self.s.world_global_rva)
            if world != self.s.world_identity:
                raise SessionChanged("Loaded world changed")
            date = u32(world + self.s.date_offset)
            objects = {}
            for db in self.databases:
                cls = db["class"]
                if cls not in relevant_types:
                    continue
                try:
                    database = u64(base + db["database_rva"])
                    if database == 0:
                        objects[cls] = {"available": False}
                        continue
                    count = u32(database + 0x20)
                    entries = u64(database + 0x18)
                    if count > 1000000 or count and entries == 0:
                        raise OSError("Invalid database bounds")
                    slots = read(entries, min(count, 16384) * 16) if count else b""
                    null_object = u64(base + db["null_rva"])
                    occupied = sum(
                        struct.unpack_from("<Q", slots, i + 8)[0]
                        not in (0, null_object)
                        and struct.unpack_from("<I", slots, i)[0] != 0xFFFFFFFF
                        for i in range(0, len(slots), 16)
                    )
                    objects[cls] = {
                        "available": True,
                        "slots": count,
                        "nonnull_slots_in_scan": occupied,
                        "scan_truncated": count > 16384,
                        "slot_fingerprint": hashlib.sha256(slots).hexdigest(),
                    }
                except (OSError, OverflowError, struct.error) as error:
                    objects[cls] = {"available": False, "error": type(error).__name__}
            if u64(base + self.s.world_global_rva) != world:
                raise SessionChanged("World changed during observation")
            if u32(world + self.s.date_offset) != date:
                raise OSError("GameDate advanced during observation; defer this sample")
            return {"world_identity": world, "raw_game_date": date, "objects": objects}
        finally:
            self._check_identity()


def check_process(context: dict) -> None:
    process = Path("/proc") / str(context["pid"])
    # The parenthesized comm can contain spaces; start ticks is field 22.
    try:
        fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
        executable = (process / "exe").resolve(strict=True)
    except FileNotFoundError as error:
        raise SessionChanged("Bound game process exited") from error
    if fields[19] != str(context["start_ticks"]):
        raise SessionChanged("PID start identity changed; native operations stopped")
    if str(executable) != context["executable"]:
        raise SessionChanged("Mapped executable changed")
