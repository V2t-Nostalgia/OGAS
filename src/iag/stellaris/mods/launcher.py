"""Read-only import source: the Paradox Launcher's ``launcher-v2.sqlite``.

The database is opened with SQLite's ``mode=ro&immutable=1`` URI, which takes no
locks and creates no journal, WAL or SHM files, so a running Launcher is not
affected.  Because an immutable reader cannot see a concurrent writer, the reader
refuses while a rollback journal or WAL exists and verifies the file is unchanged
across the read; the caller may retry later.  OGAS never writes the database or
its backups.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .catalog import local_mod_id, steam_mod_id

LAUNCHER_DB = "launcher-v2.sqlite"
_REQUIRED = {
    "playsets": {"id", "name", "isActive", "isRemoved"},
    "playsets_mods": {"playsetId", "modId", "enabled", "position"},
    "mods": {"id", "steamId", "gameRegistryId", "displayName", "name", "source", "status", "dirPath"},
}


class LauncherImportError(RuntimeError):
    """The Launcher database cannot be imported (reason in ``code``)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LauncherPlayset:
    launcher_playset_id: str
    name: str
    is_active: bool
    entries: tuple[dict, ...]
    disabled_dlc_count: int

    def summary(self) -> dict[str, Any]:
        return {
            "launcher_playset_id": self.launcher_playset_id,
            "name": self.name,
            "is_active": self.is_active,
            "mod_count": len(self.entries),
            "enabled_count": sum(1 for entry in self.entries if entry["enabled"]),
            "disabled_dlc_count": self.disabled_dlc_count,
        }


@dataclass(frozen=True)
class LauncherSnapshot:
    path: Path
    sha256: str
    playsets: tuple[LauncherPlayset, ...]


def _signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _busy(path: Path) -> str | None:
    for suffix in ("-journal", "-wal"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size > 0:
            return sidecar.name
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _entry(row: sqlite3.Row) -> dict:
    registry = row["gameRegistryId"]
    steam_id = row["steamId"] if row["source"] == "steam" and row["steamId"] else None
    if steam_id is not None and str(steam_id).isdecimal():
        mod_id = steam_mod_id(str(steam_id))
    elif isinstance(registry, str) and registry.strip():
        mod_id = local_mod_id(registry.replace("\\", "/"))
    else:
        mod_id = f"launcher:{row['modId']}"
    entry = {"mod_id": mod_id, "enabled": bool(row["enabled"]),
             "name": row["displayName"] or row["name"] or mod_id}
    if isinstance(registry, str) and registry.strip():
        entry["registry_path"] = registry.replace("\\", "/")
    if steam_id is not None:
        entry["steam_id"] = str(steam_id)
    return entry


def read_launcher_playsets(user_dir: Path) -> LauncherSnapshot:
    path = Path(user_dir) / LAUNCHER_DB
    if not path.is_file():
        raise LauncherImportError("launcher_database_missing", f"No Paradox Launcher database at {path}")
    sidecar = _busy(path)
    if sidecar is not None:
        raise LauncherImportError("launcher_database_busy",
                                  f"The Paradox Launcher is writing its database ({sidecar}); close it or retry.")
    try:
        before = _signature(path)
        digest = _sha256(path)
        uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        connection = sqlite3.connect(uri, uri=True, timeout=0)
    except PermissionError as error:
        raise LauncherImportError("launcher_database_busy", f"The Launcher database is locked: {error}") from error
    except (OSError, sqlite3.Error) as error:
        raise LauncherImportError("launcher_database_unreadable", f"Cannot open {path}: {error}") from error
    try:
        connection.row_factory = sqlite3.Row
        try:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise LauncherImportError("launcher_database_unreadable", "Launcher database failed quick_check.")
            for table, columns in _REQUIRED.items():
                present = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if not columns <= present:
                    raise LauncherImportError(
                        "launcher_schema_unsupported",
                        f"Launcher table {table} lacks {', '.join(sorted(columns - present))}.")
            has_dlcs = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='playsets_dlcs'").fetchone() is not None
            playset_rows = connection.execute(
                "SELECT id, name, isActive FROM playsets WHERE NOT isRemoved ORDER BY name COLLATE NOCASE, id").fetchall()
            playsets = []
            for playset in playset_rows:
                rows = connection.execute(
                    "SELECT pm.modId, pm.enabled, pm.position, m.steamId, m.gameRegistryId, m.displayName, "
                    "m.name, m.source FROM playsets_mods pm JOIN mods m ON m.id = pm.modId "
                    "WHERE pm.playsetId = ? ORDER BY pm.position IS NULL, pm.position, pm.rowid",
                    (playset["id"],)).fetchall()
                entries: list[dict] = []
                seen: set[str] = set()
                for row in rows:
                    entry = _entry(row)
                    if entry["mod_id"] not in seen:
                        seen.add(entry["mod_id"])
                        entries.append(entry)
                disabled = connection.execute(
                    "SELECT COUNT(*) FROM playsets_dlcs WHERE playsetId = ? AND NOT enabled",
                    (playset["id"],)).fetchone()[0] if has_dlcs else 0
                playsets.append(LauncherPlayset(str(playset["id"]), str(playset["name"]),
                                                bool(playset["isActive"]), tuple(entries), int(disabled)))
        except sqlite3.DatabaseError as error:
            code = "launcher_database_busy" if "locked" in str(error).lower() else "launcher_database_unreadable"
            raise LauncherImportError(code, f"Cannot read {path}: {error}") from error
    finally:
        connection.close()
    if _signature(path) != before or _busy(path) is not None:
        raise LauncherImportError("launcher_database_busy",
                                  "The Launcher database changed while it was read; retry when the Launcher is idle.")
    return LauncherSnapshot(path=path, sha256=digest, playsets=tuple(playsets))
