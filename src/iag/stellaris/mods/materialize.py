"""Write a playset as the engine's direct-start input and keep it verifiable.

Measured on Stellaris 4.5.4 (T-033, Linux Headless): the engine reads
``<user dir>/dlc_load.json`` at start; ``enabled_mods`` order is the load order and
a later entry overrides an earlier one for the same relative file path. Entries
must be ``mod/<file>.mod`` registry descriptors under the user directory:
absolute paths outside it and missing descriptors are skipped silently, so OGAS
checks them itself.  The engine does not rewrite the file.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .catalog import MISSING, OK, ModCatalog
from .descriptor import GENERATED_PREFIX, render_generated_descriptor
from .store import atomic_write_bytes

DLC_LOAD = "dlc_load.json"
MAX_DLC_LOAD_BYTES = 1 << 20


class MaterializationError(RuntimeError):
    def __init__(self, code: str, message: str, problems: list[dict] | None = None):
        super().__init__(message)
        self.code = code
        self.problems = problems or []


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _registry_target(user_dir: Path, registry_path: str) -> Path:
    relative = PurePosixPath(registry_path)
    if (len(relative.parts) != 2 or relative.parts[0] != "mod" or relative.suffix.lower() != ".mod"
            or relative.name in {".", ".."}):
        raise MaterializationError("playset_unresolved", f"Unsupported registry path: {registry_path}")
    return user_dir / "mod" / relative.name


def resolve_entries(playset: dict, catalog: ModCatalog) -> list[dict]:
    """Every entry with its current catalog status, for display and launch checks."""

    rows = []
    for position, entry in enumerate(playset["entries"]):
        info = catalog.get(entry["mod_id"])
        row = {"position": position, "mod_id": entry["mod_id"], "enabled": entry["enabled"],
               "name": info.name if info else entry.get("name") or entry["mod_id"]}
        if info is None:
            row.update(status=MISSING, version_status="unknown", problems=["mod_not_installed"],
                       registry_path=entry.get("registry_path"), source=entry["mod_id"].split(":", 1)[0])
        else:
            row.update(status=info.status, version_status=info.version_status, problems=list(info.problems),
                       registry_path=info.registry_path, source=info.source, steam_id=info.steam_id,
                       descriptor_kind=info.descriptor_kind, supported_version=info.supported_version)
        rows.append(row)
    return rows


@dataclass(frozen=True)
class MaterializationPlan:
    playset: dict
    user_dir: Path
    entries: tuple[dict, ...]
    enabled_mods: tuple[str, ...]
    enabled: tuple[dict, ...]
    generated: tuple[tuple[str, bytes], ...]
    blocking: tuple[dict, ...]
    warnings: tuple[str, ...] = field(default=())


class Materializer:
    """Owns OGAS backups and the record of what OGAS last wrote."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir)
        self.backups_dir = self.root / "backups"
        self.state_path = self.root / "materialization.json"

    # -- state --------------------------------------------------------------
    def state(self) -> dict:
        if not self.state_path.is_file():
            return {"last": None, "generated": {}}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save_state(self, state: dict) -> None:
        atomic_write_bytes(self.state_path, json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))

    def backups(self) -> list[dict]:
        if not self.backups_dir.is_dir():
            return []
        rows = []
        for manifest in sorted(self.backups_dir.glob("*/manifest.json")):
            rows.append(json.loads(manifest.read_text(encoding="utf-8")))
        return sorted(rows, key=lambda row: row["created_at"] + row["backup_id"])

    # -- plan / apply -------------------------------------------------------
    def plan(self, playset: dict, catalog: ModCatalog) -> MaterializationPlan:
        user_dir = catalog.user_dir
        entries = resolve_entries(playset, catalog)
        blocking, warnings, enabled_mods, enabled, generated = [], [], [], [], []
        for row in entries:
            if not row["enabled"]:
                continue
            info = catalog.get(row["mod_id"])
            if info is None or info.status != OK:
                blocking.append({"mod_id": row["mod_id"], "name": row["name"], "status": row["status"],
                                 "problems": row["problems"]})
                continue
            if info.version_status == "mismatch":
                warnings.append(f"{info.name} declares supported_version {info.supported_version}, "
                                f"not {catalog.game_version}")
            _registry_target(user_dir, info.registry_path)
            if info.registry_path in enabled_mods:
                blocking.append({"mod_id": row["mod_id"], "name": row["name"], "status": "duplicate_registry_path",
                                 "problems": [info.registry_path]})
                continue
            descriptor_sha = info.descriptor_sha256
            if info.descriptor_kind == "pending_generation":
                data = render_generated_descriptor(
                    embedded=info.embedded, content_path=str(info.content_path).replace("\\", "/"),
                    steam_id=info.steam_id or "", fallback_name=info.name)
                generated.append((info.registry_path, data))
                descriptor_sha = _sha(data)
            enabled_mods.append(info.registry_path)
            enabled.append({"mod_id": info.mod_id, "name": info.name, "registry_path": info.registry_path,
                            "descriptor_sha256": descriptor_sha, "descriptor_kind": info.descriptor_kind})
        return MaterializationPlan(playset=playset, user_dir=user_dir, entries=tuple(entries),
                                   enabled_mods=tuple(enabled_mods), enabled=tuple(enabled),
                                   generated=tuple(generated), blocking=tuple(blocking),
                                   warnings=tuple(warnings))

    def _existing_disabled_dlcs(self, current: bytes | None, warnings: list[str]) -> list[str]:
        if current is None:
            return []
        try:
            document = json.loads(current.decode("utf-8-sig"))
            values = document.get("disabled_dlcs", [])
            if isinstance(values, list) and all(isinstance(v, str) for v in values):
                return values
        except (UnicodeDecodeError, ValueError, AttributeError):
            pass
        warnings.append("Existing dlc_load.json was unreadable; disabled_dlcs written as []. The original is backed up.")
        return []

    def apply(self, plan: MaterializationPlan) -> dict:
        if plan.blocking:
            raise MaterializationError("playset_unresolved",
                                       "Enabled mods are missing or invalid; disable or remove them before launch.",
                                       list(plan.blocking))
        target = plan.user_dir / DLC_LOAD
        if not plan.user_dir.is_dir():
            raise MaterializationError("user_dir_missing", f"Stellaris user directory does not exist: {plan.user_dir}")
        state = self.state()
        current = target.read_bytes() if target.is_file() else None
        if current is not None and len(current) > MAX_DLC_LOAD_BYTES:
            raise MaterializationError("dlc_load_invalid", f"{target} is unexpectedly large")
        warnings = list(plan.warnings)
        backup_id = None
        last_sha = (state.get("last") or {}).get("dlc_load_sha256")
        if current is None or _sha(current) != last_sha:
            backup_id = self._backup(target, current)
        disabled_dlcs = self._existing_disabled_dlcs(current, warnings)
        content = {"disabled_dlcs": disabled_dlcs, "enabled_mods": list(plan.enabled_mods)}
        data = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        generated_records = []
        for registry_path, descriptor in plan.generated:
            path = _registry_target(plan.user_dir, registry_path)
            if not path.name.lower().startswith(GENERATED_PREFIX):
                raise MaterializationError("playset_unresolved", f"Refusing to write non-OGAS descriptor {path}")
            if not path.is_file() or path.read_bytes() != descriptor:
                atomic_write_bytes(path, descriptor)
            generated_records.append({"registry_path": registry_path, "sha256": _sha(descriptor)})
            state.setdefault("generated", {})[registry_path] = _sha(descriptor)
        atomic_write_bytes(target, data)
        record = {
            "schema": "ogas.playset_materialization.v1",
            "materialization_id": uuid.uuid4().hex,
            "playset_id": plan.playset["playset_id"],
            "playset_revision": plan.playset["revision"],
            "playset_name": plan.playset["name"],
            "user_dir": str(plan.user_dir),
            "dlc_load_path": str(target),
            "dlc_load_sha256": _sha(data),
            "content": content,
            "enabled": list(plan.enabled),
            "generated": generated_records,
            "backup_id": backup_id,
            "written_at": _now(),
            "warnings": warnings,
        }
        state["last"] = record
        self._save_state(state)
        return record

    def _backup(self, target: Path, current: bytes | None) -> str:
        backup_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
        directory = self.backups_dir / backup_id
        directory.mkdir(parents=True)
        if current is not None:
            atomic_write_bytes(directory / DLC_LOAD, current)
        manifest = {"backup_id": backup_id, "created_at": _now(), "original_path": str(target),
                    "existed": current is not None, "sha256": _sha(current) if current is not None else None,
                    "size": len(current) if current is not None else None}
        atomic_write_bytes(directory / "manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
        return backup_id

    # -- verification -------------------------------------------------------
    def verify(self, record: dict) -> list[dict]:
        """Re-hash what the engine will read; returns mismatches (empty when intact)."""

        user_dir = Path(record["user_dir"])
        mismatches = []
        target = Path(record["dlc_load_path"])
        actual = _sha(target.read_bytes()) if target.is_file() else None
        if actual != record["dlc_load_sha256"]:
            mismatches.append({"path": str(target), "expected_sha256": record["dlc_load_sha256"],
                               "actual_sha256": actual})
        for item in record["enabled"]:
            path = _registry_target(user_dir, item["registry_path"])
            actual = _sha(path.read_bytes()) if path.is_file() else None
            if actual != item["descriptor_sha256"]:
                mismatches.append({"path": str(path), "mod_id": item["mod_id"],
                                   "expected_sha256": item["descriptor_sha256"], "actual_sha256": actual})
        return mismatches

    # -- restore ------------------------------------------------------------
    def restore(self, backup_id: str | None = None, *, force: bool = False) -> dict:
        state = self.state()
        backups = self.backups()
        if backup_id is None:
            if not backups:
                raise MaterializationError("no_backup", "No dlc_load.json backup exists.")
            manifest = backups[-1]
        else:
            manifest = next((row for row in backups if row["backup_id"] == backup_id), None)
            if manifest is None:
                raise MaterializationError("no_backup", f"Unknown backup: {backup_id}")
        target = Path(manifest["original_path"])
        last = state.get("last") or {}
        current = target.read_bytes() if target.is_file() else None
        current_sha = _sha(current) if current is not None else None
        if not force and current_sha != last.get("dlc_load_sha256"):
            raise MaterializationError(
                "restore_conflict",
                "dlc_load.json changed since OGAS wrote it (for example the Paradox Launcher rewrote it); "
                "pass force=true to overwrite it with the backup.")
        if manifest["existed"]:
            data = (self.backups_dir / manifest["backup_id"] / DLC_LOAD).read_bytes()
            if _sha(data) != manifest["sha256"]:
                raise MaterializationError("backup_corrupt", f"Backup {manifest['backup_id']} failed its hash check.")
            atomic_write_bytes(target, data)
        elif current is not None:
            target.unlink()
        removed = []
        user_dir = target.parent
        for registry_path, sha in list(state.get("generated", {}).items()):
            path = _registry_target(user_dir, registry_path)
            if path.is_file() and _sha(path.read_bytes()) == sha:
                path.unlink()
                removed.append(registry_path)
            state["generated"].pop(registry_path, None)
        state["last"] = None
        self._save_state(state)
        return {"restored_backup_id": manifest["backup_id"], "dlc_load_path": str(target),
                "restored_existed": manifest["existed"], "removed_generated_descriptors": removed,
                "forced": bool(force and current_sha != last.get("dlc_load_sha256"))}
