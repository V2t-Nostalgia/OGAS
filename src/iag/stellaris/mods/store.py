"""OGAS-owned playset storage, independent from the Paradox Launcher database."""

from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = "ogas.playsets.v1"
MAX_NAME = 100
MAX_ENTRIES = 2000


class PlaysetError(ValueError):
    """Invalid playset request."""


class PlaysetNotFound(PlaysetError):
    pass


class PlaysetConflict(PlaysetError):
    """``expected_revision`` no longer matches the stored playset."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write via a sibling temporary file, flush to disk, then rename over ``path``."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.ogas-tmp-{uuid.uuid4().hex[:12]}")
    try:
        with open(temporary, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _name(value: Any) -> str:
    if not isinstance(value, str):
        raise PlaysetError("Playset name must be a string.")
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME or any(ord(ch) < 32 for ch in name):
        raise PlaysetError(f"Playset name must be 1-{MAX_NAME} printable characters.")
    return name


def _mod_id(value: Any) -> str:
    if not isinstance(value, str) or ":" not in value or not value.split(":", 1)[1] or len(value) > 300:
        raise PlaysetError(f"Invalid mod_id: {value!r}")
    return value


def _entry(value: Any) -> dict:
    if not isinstance(value, dict):
        raise PlaysetError("Playset entries must be objects.")
    unknown = set(value) - {"mod_id", "enabled", "name", "registry_path", "steam_id"}
    if unknown:
        raise PlaysetError("Unknown playset entry field: " + ", ".join(sorted(unknown)))
    enabled = value.get("enabled", True)
    if not isinstance(enabled, bool):
        raise PlaysetError("enabled must be a boolean.")
    entry = {"mod_id": _mod_id(value.get("mod_id")), "enabled": enabled}
    for key in ("name", "registry_path", "steam_id"):
        if value.get(key) is not None:
            if not isinstance(value[key], str):
                raise PlaysetError(f"{key} must be a string.")
            entry[key] = value[key]
    return entry


def _entries(values: Any) -> list[dict]:
    if not isinstance(values, list) or len(values) > MAX_ENTRIES:
        raise PlaysetError(f"entries must be a list of at most {MAX_ENTRIES} mods.")
    entries = [_entry(value) for value in values]
    seen: set[str] = set()
    for entry in entries:
        if entry["mod_id"] in seen:
            raise PlaysetError(f"Mod appears more than once in a playset: {entry['mod_id']}")
        seen.add(entry["mod_id"])
    return entries


class PlaysetStore:
    """JSON document in the OGAS data directory; every mutation is an atomic replace."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        if self.path.is_file():
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if document.get("schema") != SCHEMA or not isinstance(document.get("playsets"), dict):
                raise PlaysetError(f"Unsupported playset store: {self.path}")
        else:
            document = {"schema": SCHEMA, "current_playset_id": None, "playsets": {}}
        self._document = document

    def _save(self) -> None:
        atomic_write_bytes(self.path, json.dumps(self._document, ensure_ascii=False, indent=2).encode("utf-8"))

    def _get(self, playset_id: str) -> dict:
        playset = self._document["playsets"].get(playset_id) if isinstance(playset_id, str) else None
        if playset is None:
            raise PlaysetNotFound(f"Unknown playset: {playset_id}")
        return playset

    @property
    def current_playset_id(self) -> str | None:
        with self._lock:
            return self._document["current_playset_id"]

    def list(self) -> list[dict]:
        with self._lock:
            # Creation order: the JSON document preserves insertion order.
            return [copy.deepcopy(p) for p in self._document["playsets"].values()]

    def get(self, playset_id: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._get(playset_id))

    def create(self, name: Any, entries: Any = (), *, origin: dict | None = None) -> dict:
        with self._lock:
            now = _now()
            playset = {
                "playset_id": uuid.uuid4().hex,
                "name": _name(name),
                "revision": 1,
                "created_at": now,
                "updated_at": now,
                "origin": copy.deepcopy(origin) if origin else {"kind": "ogas"},
                "entries": _entries(list(entries)),
            }
            self._document["playsets"][playset["playset_id"]] = playset
            self._save()
            return copy.deepcopy(playset)

    def copy(self, playset_id: str, name: Any) -> dict:
        with self._lock:
            source = self._get(playset_id)
            return self.create(name, source["entries"], origin={
                "kind": "copy", "from_playset_id": playset_id, "from_revision": source["revision"]})

    def _mutate(self, playset_id: str, expected_revision: Any, mutate) -> dict:
        with self._lock:
            playset = self._get(playset_id)
            if expected_revision is not None:
                if type(expected_revision) is not int:
                    raise PlaysetError("expected_revision must be an integer.")
                if expected_revision != playset["revision"]:
                    raise PlaysetConflict(
                        f"Playset changed (revision {playset['revision']}, expected {expected_revision}).")
            updated = copy.deepcopy(playset)
            mutate(updated)
            updated["revision"] += 1
            updated["updated_at"] = _now()
            self._document["playsets"][playset_id] = updated
            self._save()
            return copy.deepcopy(updated)

    def rename(self, playset_id: str, name: Any, *, expected_revision: Any = None) -> dict:
        new_name = _name(name)
        return self._mutate(playset_id, expected_revision, lambda p: p.update(name=new_name))

    def replace_entries(self, playset_id: str, entries: Any, *, expected_revision: Any = None) -> dict:
        validated = _entries(entries)
        return self._mutate(playset_id, expected_revision, lambda p: p.update(entries=validated))

    def delete(self, playset_id: str) -> None:
        with self._lock:
            self._get(playset_id)
            del self._document["playsets"][playset_id]
            if self._document["current_playset_id"] == playset_id:
                self._document["current_playset_id"] = None
            self._save()

    def set_current(self, playset_id: str | None) -> None:
        with self._lock:
            if playset_id is not None:
                self._get(playset_id)
            self._document["current_playset_id"] = playset_id
            self._save()


def apply_operations(entries: list[dict], operations: Any, catalog_lookup) -> list[dict]:
    """Apply ``add`` / ``remove`` / ``enable`` / ``disable`` / ``move`` operations in order.

    ``catalog_lookup(mod_id)`` returns the catalog record used to snapshot display hints
    when a mod is added; unknown mods cannot be added.
    """

    if not isinstance(operations, list) or not operations:
        raise PlaysetError("operations must be a non-empty list.")
    result = copy.deepcopy(entries)

    def position(mod_id: str) -> int:
        for index, entry in enumerate(result):
            if entry["mod_id"] == mod_id:
                return index
        raise PlaysetError(f"Mod is not in the playset: {mod_id}")

    def index_value(value: Any, upper: int) -> int:
        if type(value) is not int or not 0 <= value <= upper:
            raise PlaysetError(f"index must be an integer between 0 and {upper}.")
        return value

    for operation in operations:
        if not isinstance(operation, dict):
            raise PlaysetError("Each operation must be an object.")
        op = operation.get("op")
        mod_id = _mod_id(operation.get("mod_id"))
        if op == "add":
            if any(entry["mod_id"] == mod_id for entry in result):
                raise PlaysetError(f"Mod is already in the playset: {mod_id}")
            info = catalog_lookup(mod_id)
            if info is None:
                raise PlaysetError(f"Mod is not installed: {mod_id}")
            enabled = operation.get("enabled", True)
            if not isinstance(enabled, bool):
                raise PlaysetError("enabled must be a boolean.")
            entry = {"mod_id": mod_id, "enabled": enabled, "name": info.name, "registry_path": info.registry_path}
            if info.steam_id:
                entry["steam_id"] = info.steam_id
            index = operation.get("index", len(result))
            result.insert(index_value(index, len(result)), entry)
        elif op == "remove":
            result.pop(position(mod_id))
        elif op in {"enable", "disable"}:
            result[position(mod_id)]["enabled"] = op == "enable"
        elif op == "move":
            entry = result.pop(position(mod_id))
            result.insert(index_value(operation.get("index"), len(result)), entry)
        else:
            raise PlaysetError(f"Unknown playset operation: {op!r}")
    return result
