"""Pinned local saves and empire-visible state for every platform consumer."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import threading
import zipfile
from pathlib import Path

from iag.stellaris.state.fleet_profiles import float_scalar, name_hint, optional_section
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot

DATE = re.compile(r'(?m)^date="([^"]+)"')
COUNTRY_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[{}=]|[^\s{}=#"]+')


def country_type(block: str) -> str | None:
    """Read only the top-level country type, never a nested government/ship type."""
    depth = 0
    key = None
    expecting_value = False
    for match in COUNTRY_TOKEN.finditer(block):
        value = match.group()
        if value.startswith("#"):
            continue
        if value == "{":
            depth += 1
            key, expecting_value = None, False
        elif value == "}":
            depth -= 1
        elif depth == 0:
            if value == "=":
                expecting_value = True
            elif expecting_value:
                if key == "type":
                    return value.strip('"')
                key, expecting_value = None, False
            else:
                key = value
    return None


class ObservationSource:
    def __init__(self, archive: Path):
        self.archive = archive
        archive.mkdir(parents=True, exist_ok=True)
        self.snapshot: WorldSnapshot | None = None
        self.original: Path | None = None
        self.source_signature: tuple | None = None
        self.revision = 0
        self.game_date: str | None = None
        self.timeline = 0
        self._lock = threading.RLock()
        self._countries_cache = None
        self._history_path = archive / "observations.json"
        try:
            self._history = json.loads(self._history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._history = {}

    def update(self, settings: dict, session_id: str) -> bool:
        source = (
            Path(settings["save_path"]).expanduser()
            if settings.get("save_path")
            else None
        )
        if source is None and settings.get("save_directory"):
            candidates = list(
                Path(settings["save_directory"]).expanduser().rglob("*.sav")
            )
            source = (
                max(candidates, key=lambda p: p.stat().st_mtime_ns)
                if candidates
                else None
            )
        if source is None or not source.is_file():
            raise FileNotFoundError(
                "Configure a Stellaris save file or autosave directory."
            )
        with self._lock:
            previous = self._history.get(session_id, {})
            observation_epoch = settings.get("observation_epoch", 0)
            if (
                isinstance(observation_epoch, bool)
                or not isinstance(observation_epoch, int)
                or observation_epoch < 0
            ):
                raise ValueError("observation_epoch must be a nonnegative integer.")
            if self.snapshot is None:
                self.game_date = previous.get("game_date")
                self.timeline = int(previous.get("timeline", 0))
                self.revision = int(previous.get("revision", 0))
            stat = source.stat()
            signature = (
                str(source.resolve()),
                stat.st_size,
                stat.st_mtime_ns,
                session_id,
                observation_epoch,
            )
            if signature == self.source_signature:
                return False
            # One read supplies metadata, digest and archived bytes. A changing autosave is retried.
            data = source.read_bytes()
            after = source.stat()
            if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise RuntimeError(
                    "Autosave is still changing; observation will retry."
                )
            with zipfile.ZipFile(io.BytesIO(data)) as save:
                metadata = save.read("meta").decode("utf-8-sig", errors="replace")
                save.getinfo("gamestate")
            match = DATE.search(metadata)
            date = match.group(1) if match else None
            digest = hashlib.sha256(data).hexdigest()
            path = self.archive / (digest + ".sav")
            if not path.exists():
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
            explicit_reload = bool(previous) and observation_epoch != previous.get(
                "observation_epoch", 0
            )
            date_rollback = (
                self.game_date
                and date
                and tuple(map(int, date.split(".")))
                < tuple(map(int, self.game_date.split(".")))
            )
            if explicit_reload or date_rollback:
                self.timeline += 1
            self.revision += 1
            archived_stat = path.stat()
            self.snapshot = WorldSnapshot(
                SnapshotIdentity(
                    path,
                    len(data),
                    archived_stat.st_mtime_ns,
                    digest,
                    session_id,
                    self.revision,
                )
            )
            self.game_date, self.original, self.source_signature = (
                date,
                source,
                signature,
            )
            self._countries_cache = None
            self._history[session_id] = {
                "game_date": date,
                "timeline": self.timeline,
                "revision": self.revision,
                "snapshot_id": digest,
                "observation_epoch": observation_epoch,
            }
            history_tmp = self._history_path.with_suffix(".tmp")
            history_tmp.write_text(json.dumps(self._history), encoding="utf-8")
            history_tmp.replace(self._history_path)
            return True

    def countries(self) -> list[dict]:
        if self.snapshot is None:
            return []
        with self._lock:
            if self._countries_cache is None:
                players = set(self.snapshot.index.player_countries())
                result = []
                for key, block in self.snapshot.index.numeric_map("country").items():
                    if not block:
                        continue
                    kind = country_type(block)
                    normal = kind == "default"
                    result.append(
                        {
                            "country_id": key,
                            "name": name_hint(block) or str(key),
                            "human_player": key in players,
                            "country_type": kind,
                            "normal": normal,
                            "eligible": normal,
                            "ai_selectable": normal and key not in players,
                            "ineligible_reason": None
                            if normal
                            else "special_country_type"
                            if kind
                            else "unknown_country_type",
                        }
                    )
                self._countries_cache = result
            return copy.deepcopy(self._countries_cache)

    def visible(self, country_id: int, game_root: Path | None = None) -> dict:
        with self._lock:
            snapshot = self.snapshot
            if snapshot is None:
                raise RuntimeError("No game observation is available.")
            if country_id not in snapshot.index.numeric_map("country"):
                raise ValueError("The configured empire is absent from this save.")
            errors = {}
            domains = {}
            factories = {
                "diplomacy": lambda: self._diplomacy_profile(snapshot, country_id),
                "economy": lambda: copy.deepcopy(
                    snapshot.economy_state(owner=country_id)
                ),
                "military": lambda: copy.deepcopy(
                    snapshot.fleet_profile(owner=country_id)
                ),
                "research": lambda: copy.deepcopy(
                    snapshot.research_profile(owner=country_id, game_root=game_root)
                ),
            }
            for domain, factory in factories.items():
                try:
                    domains[domain] = factory()
                except (ValueError, KeyError) as error:
                    errors[domain] = str(error)
            economy = domains.get("economy", {})
            economy.pop(
                "player", None
            )  # The save's local player is not necessarily this managed empire.
            economy.pop("source_save", None)
            fleet = domains.get("military", {})
            fleet.pop("player_country_ids", None)
            visible_systems = [
                s
                for s in fleet.get("systems", [])
                if s.get("discovered_by_owner") or s.get("owned_by_owner")
            ]
            known = {s["system_id"] for s in visible_systems}
            for system in visible_systems:
                system["hyperlane_neighbors"] = [
                    n for n in system.get("hyperlane_neighbors", []) if n in known
                ]
                # Unsurveyed object tables in a save are omniscient; don't expose their contents.
                if not system.get("fully_surveyed_by_owner") and not system.get(
                    "owned_by_owner"
                ):
                    for key in (
                        "planet_ids",
                        "primary_stellar_planet_id",
                        "starbase_indices",
                        "coordinate_targets",
                        "move_destination",
                    ):
                        system.pop(key, None)
            fleet["systems"] = visible_systems
            research = domains.get("research", {})
            research.pop("player_country_ids", None)
            return {
                "session_id": snapshot.identity.campaign_id,
                "country_id": country_id,
                "game_date": self.game_date,
                "revision": self.revision,
                "timeline": self.timeline,
                "snapshot_id": snapshot.identity.sha256,
                "source": "save",
                "domains": domains,
                "visibility": "owned_country_and_observed_contacts",
                "errors": errors,
            }

    @staticmethod
    def _diplomacy_profile(snapshot, country_id):
        from iag.stellaris.state.diplomacy_profiles import diplomacy_profile

        return diplomacy_profile(snapshot, country_id)

    def galaxy_map(self, country_id: int) -> dict:
        state = self.visible(country_id)
        systems = state["domains"].get("military", {}).get("systems", [])
        raw = (
            self.snapshot.index.optional_numeric_map("galactic_object")
            if self.snapshot
            else {}
        )
        output = []
        edges = set()
        for system in systems:
            key = system["system_id"]
            coordinate = optional_section(raw.get(key) or "", "coordinate")
            x, y = float_scalar(coordinate, "x"), float_scalar(coordinate, "y")
            output.append(
                {
                    "id": key,
                    "system_id": key,
                    "name": system.get("display_name_hint") or str(key),
                    "x": x,
                    "y": y,
                    "owned": system.get("owned_by_owner", False),
                    "surveyed": system.get("fully_surveyed_by_owner", False),
                }
            )
            edges.update(
                tuple(sorted((key, neighbor)))
                for neighbor in system.get("hyperlane_neighbors", [])
            )
        return {
            "systems": output,
            "edges": [{"source": a, "target": b} for a, b in sorted(edges)],
            "source_snapshot": state["snapshot_id"],
            "country_id": country_id,
        }
