"""Playset operations exposed to Platform: one object owns store, catalog and materializer."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .catalog import OK, ModCatalog, discover_mods
from .launcher import read_launcher_playsets
from .materialize import Materializer, resolve_entries
from .store import PlaysetError, PlaysetStore, apply_operations


@dataclass(frozen=True)
class ModEnvironment:
    user_dir: Path
    steam_libraries: tuple[Path, ...]
    game_version: str | None


class PlaysetService:
    def __init__(self, data_dir: Path, environment: Callable[[], ModEnvironment]):
        self.root = Path(data_dir)
        self.environment = environment
        self.store = PlaysetStore(self.root / "playsets.json")
        self.materializer = Materializer(self.root)
        self._lock = threading.RLock()

    # -- catalog ------------------------------------------------------------
    def catalog(self) -> ModCatalog:
        env = self.environment()
        return discover_mods(env.user_dir, steam_libraries=env.steam_libraries, game_version=env.game_version)

    def mods(self) -> dict[str, Any]:
        return self.catalog().as_dict()

    # -- views --------------------------------------------------------------
    def view(self, playset: dict, catalog: ModCatalog) -> dict[str, Any]:
        entries = resolve_entries(playset, catalog)
        enabled = [row for row in entries if row["enabled"]]
        blocking = [row for row in enabled if row["status"] != OK]
        return {
            **{key: playset[key] for key in ("playset_id", "name", "revision", "created_at", "updated_at", "origin")},
            "is_current": playset["playset_id"] == self.store.current_playset_id,
            "entries": entries,
            "summary": {
                "mod_count": len(entries),
                "enabled_count": len(enabled),
                "blocking_count": len(blocking),
                "version_mismatch_count": sum(1 for row in enabled if row["version_status"] == "mismatch"),
                "launchable": not blocking,
            },
        }

    def list(self) -> dict[str, Any]:
        catalog = self.catalog()
        return {"current_playset_id": self.store.current_playset_id,
                "playsets": [self.view(p, catalog) for p in self.store.list()]}

    def get(self, playset_id: str) -> dict[str, Any]:
        return self.view(self.store.get(playset_id), self.catalog())

    # -- mutations ----------------------------------------------------------
    def create(self, payload: dict) -> dict[str, Any]:
        catalog = self.catalog()
        entries = []
        for item in payload.get("mods", []):
            mod_id = item.get("mod_id") if isinstance(item, dict) else item
            entries = apply_operations(entries, [{"op": "add", "mod_id": mod_id,
                                                  "enabled": item.get("enabled", True) if isinstance(item, dict) else True}],
                                       catalog.get)
        playset = self.store.create(payload.get("name"), entries)
        if payload.get("make_current") is True:
            self.store.set_current(playset["playset_id"])
        return self.view(self.store.get(playset["playset_id"]), catalog)

    def copy(self, playset_id: str, payload: dict) -> dict[str, Any]:
        return self.view(self.store.copy(playset_id, payload.get("name")), self.catalog())

    def rename(self, playset_id: str, payload: dict) -> dict[str, Any]:
        return self.view(self.store.rename(playset_id, payload.get("name"),
                                           expected_revision=payload.get("expected_revision")), self.catalog())

    def delete(self, playset_id: str) -> dict[str, Any]:
        self.store.delete(playset_id)
        return {"deleted": playset_id, "current_playset_id": self.store.current_playset_id}

    def set_current(self, playset_id: str | None) -> dict[str, Any]:
        self.store.set_current(playset_id)
        return {"current_playset_id": self.store.current_playset_id}

    def modify_mods(self, playset_id: str, payload: dict) -> dict[str, Any]:
        catalog = self.catalog()
        with self._lock:
            playset = self.store.get(playset_id)
            if ("operations" in payload) == ("entries" in payload):
                raise PlaysetError("Send either operations or the complete ordered entries list.")
            if "operations" in payload:
                entries = apply_operations(playset["entries"], payload["operations"], catalog.get)
            else:
                entries = payload["entries"]
                if not isinstance(entries, list):
                    raise PlaysetError("entries must be a list.")
                known = {entry["mod_id"]: entry for entry in playset["entries"]}
                rebuilt = []
                for item in entries:
                    if not isinstance(item, dict):
                        raise PlaysetError("Playset entries must be objects.")
                    mod_id = item.get("mod_id")
                    base = known.get(mod_id)
                    if base is None:
                        info = catalog.get(mod_id) if isinstance(mod_id, str) else None
                        if info is None:
                            raise PlaysetError(f"Mod is not installed: {mod_id}")
                        base = {"mod_id": mod_id, "name": info.name, "registry_path": info.registry_path,
                                **({"steam_id": info.steam_id} if info.steam_id else {})}
                    rebuilt.append({**base, "enabled": item.get("enabled", True)})
                entries = rebuilt
            updated = self.store.replace_entries(playset_id, entries,
                                                 expected_revision=payload.get("expected_revision"))
        return self.view(updated, catalog)

    # -- Launcher import ----------------------------------------------------
    def launcher_playsets(self) -> dict[str, Any]:
        snapshot = read_launcher_playsets(self.environment().user_dir)
        return {"database_sha256": snapshot.sha256,
                "playsets": [playset.summary() for playset in snapshot.playsets]}

    def import_launcher(self, payload: dict) -> dict[str, Any]:
        wanted = payload.get("launcher_playset_ids")
        if wanted is not None and (not isinstance(wanted, list) or not all(isinstance(v, str) for v in wanted)):
            raise PlaysetError("launcher_playset_ids must be a list of strings.")
        snapshot = read_launcher_playsets(self.environment().user_dir)
        selected = [p for p in snapshot.playsets if wanted is None or p.launcher_playset_id in wanted]
        unknown = sorted(set(wanted or ()) - {p.launcher_playset_id for p in snapshot.playsets})
        if unknown:
            raise PlaysetError("Unknown Launcher playset: " + ", ".join(unknown))
        imported_at = datetime.now(UTC).isoformat(timespec="seconds")
        created, warnings = [], []
        for launcher in selected:
            playset = self.store.create(launcher.name, list(launcher.entries), origin={
                "kind": "launcher_import", "launcher_playset_id": launcher.launcher_playset_id,
                "launcher_database_sha256": snapshot.sha256, "imported_at": imported_at})
            created.append(playset)
            if launcher.disabled_dlc_count:
                warnings.append(f"{launcher.name}: {launcher.disabled_dlc_count} disabled DLC setting(s) were not "
                                "imported; OGAS keeps the existing dlc_load.json disabled_dlcs.")
            if launcher.is_active and payload.get("make_active_current") is True:
                self.store.set_current(playset["playset_id"])
        catalog = self.catalog()
        return {"imported": [self.view(self.store.get(p["playset_id"]), catalog) for p in created],
                "current_playset_id": self.store.current_playset_id,
                "launcher_database_sha256": snapshot.sha256, "warnings": warnings}

    # -- materialization ----------------------------------------------------
    def materialize(self, playset_id: str) -> dict[str, Any]:
        with self._lock:
            catalog = self.catalog()
            return self.materializer.apply(self.materializer.plan(self.store.get(playset_id), catalog))

    def verify(self, record: dict) -> list[dict]:
        return self.materializer.verify(record)

    def dlc_load_status(self) -> dict[str, Any]:
        state = self.materializer.state()
        last = state.get("last")
        return {"last_materialization": last,
                "intact": (not self.materializer.verify(last)) if last else None,
                "backups": self.materializer.backups()}

    def restore(self, payload: dict) -> dict[str, Any]:
        backup_id = payload.get("backup_id")
        force = payload.get("force", False)
        if backup_id is not None and not isinstance(backup_id, str):
            raise PlaysetError("backup_id must be a string.")
        if not isinstance(force, bool):
            raise PlaysetError("force must be a boolean.")
        with self._lock:
            return self.materializer.restore(backup_id, force=force)
