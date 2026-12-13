"""Pinned local saves and empire-visible state for every platform consumer."""

from __future__ import annotations

from collections.abc import Callable
import copy
import hashlib
import io
import json
import re
import threading
import zipfile
import zlib
from pathlib import Path

from iag.stellaris.game_knowledge import detect_game_root, parse_clausewitz
from iag.stellaris.state.empire_profiles import cultural_envoy_ships, ideology_eligibility, leader_roster, market_profile, willpower_observation
from iag.stellaris.state.decision_evidence import project_decision_evidence
from iag.stellaris.state.expansion_order_facts import surveyed_by, surveyed_planet_ids
from iag.stellaris.state.fleet_profiles import float_scalar, optional_section
from iag.stellaris.state.planet_profiles import outer_blocks
from iag.platform.game_names import game_names, name_sources
from iag.stellaris.state.saved_names import name_projection, saved_object_name
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot

DATE = re.compile(r'(?m)^date="([^"]+)"')
MONTHLY_AUTOSAVE = re.compile(r'autosave_(\d{4}\.\d{2}\.01)\.sav', re.IGNORECASE)
COUNTRY_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[{}=]|[^\s{}=#"]+')


def _map_survey_status(bodies, surveyed, planets, owner):
    """Map evidence only. A body's surveyed_by is a country reference, not a bit mask."""
    count = sum(body in surveyed or surveyed_by(planets.get(body) or "", owner) for body in bodies)
    if not count:
        return "unknown"
    return "surveyed" if count == len(bodies) else "partial"


def country_type(block: str) -> str | None:
    """Read only the top-level country type, never a nested government/ship type."""
    # Preserve the token boundaries of every nested value. Comments have
    # their own quoting rules and are consumed by COUNTRY_TOKEN below.
    if "#" not in block and (children := outer_blocks(block)):
        parts = []
        start = 0
        for left, right in children.items():
            parts.append(block[start:left + 1])
            start = right
        block = "".join((*parts, block[start:]))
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
    def __init__(self, archive: Path, *, name_settings=None):
        self.archive = archive
        archive.mkdir(parents=True, exist_ok=True)
        self.snapshot: WorldSnapshot | None = None
        self._willpower_recorded = False
        self.original: Path | None = None
        self.source_signature: tuple | None = None
        self._loaded_save: tuple[Path, int] | None = None
        self.revision = 0
        self.game_date: str | None = None
        self.timeline = 0
        self._lock = threading.RLock()
        self._countries_cache = None
        self._visible_key = None
        self._visible_result = None
        self._name_settings = name_settings
        self._settings = {}
        self._required_dlcs = ()
        self._name_context = None
        self._name_revision = 0
        self._localization = {}
        self.name_error = None
        self._history_path = archive / "observations.json"
        try:
            self._history = json.loads(self._history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._history = {}

    def follow_loaded_save(self, path: Path):
        """Ignore pre-load files newer than the selected save until the game writes again."""
        with self._lock:
            self._loaded_save = (path, max(p.stat().st_mtime_ns for p in path.parent.rglob("*.sav")))
            self.source_signature = None

    def update(self, settings: dict, session_id: str, *, monthly_ready: Callable[[str], bool] | None = None) -> bool:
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
            if self._loaded_save:
                loaded, cutoff = self._loaded_save
                if (not settings.get("save_path") and Path(settings["save_directory"]) == loaded.parent
                        and source.stat().st_mtime_ns <= cutoff and loaded.is_file()):
                    source = loaded
                    monthly_ready = None  # The game already confirmed this exact file.
                else:
                    self._loaded_save = None
            self._settings = settings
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
            monthly = MONTHLY_AUTOSAVE.fullmatch(source.name) if (
                monthly_ready is not None and not settings.get("save_path")
            ) else None
            if monthly and not monthly_ready(monthly[1]):
                return False
            # One read supplies metadata, digest and archived bytes. A changing autosave is retried.
            data = source.read_bytes()
            after = source.stat()
            if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise RuntimeError(
                    "Autosave is still changing; observation will retry."
                )
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as save:
                    metadata = save.read("meta").decode("utf-8-sig", errors="replace")
                    save.getinfo("gamestate")
                    if monthly and (bad_member := save.testzip()):
                        raise zipfile.BadZipFile(f"Invalid member {bad_member}")
            except (zipfile.BadZipFile, EOFError, KeyError, zlib.error) as error:
                raise RuntimeError(f"Could not read Stellaris save {source.name}; observation will retry.") from error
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
            dlcs = dict(parse_clausewitz(metadata)).get("required_dlcs")
            self._required_dlcs = tuple(value for key, value in dlcs if key == "__value__") if isinstance(dlcs, list) else ()
            self._willpower_recorded = isinstance(dlcs, list) and ("__value__", "Willpower") in dlcs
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

    def _name_catalog(self, presentation=None):
        settings, playset = presentation or (self._name_settings() if self._name_settings else (self._settings, None))
        keys = ("game_root", "player_language", "enabled_mods", "read_launcher_order",
                "mod_user_data_dir", "dlc_load_path", "rules")
        context = ({key: settings.get(key) for key in keys}, self._required_dlcs, playset)
        if context != self._name_context:
            root = detect_game_root(settings)
            self.name_error = None
            if root:
                root = root.resolve()
                try:
                    self._localization = game_names(name_sources(root, settings, self._required_dlcs, playset),
                                                    settings.get("player_language"))
                except (OSError, ValueError, zipfile.BadZipFile) as error:
                    self.name_error = str(error)
                    self._localization = game_names(((root, ()),), settings.get("player_language"))
            else:
                self._localization = {}
            self._name_context = context
            self._name_revision += 1
            self._countries_cache = None
        return self._localization

    @property
    def name_revision(self):
        with self._lock:
            self._name_catalog()
            return self._name_revision

    def display_name(self, key):
        return self.saved_display_name({"key": key}) if key else None

    def saved_display_name(self, tree):
        with self._lock:
            return name_projection(tree, self._name_catalog())["name"]

    def name_resolver(self):
        """Use one language and playset for the entire Bridge projection."""
        with self._lock:
            catalog = self._name_catalog()

        def resolve(value):
            tree = {"key": value} if isinstance(value, str) and value else value
            return name_projection(tree, catalog)["name"]

        return resolve

    def ship_names(self, country_id):
        """Names of ships in the requested empire's own save-backed fleets."""
        with self._lock:
            if self.snapshot is None:
                return []
            owned = {ship_id for fleet in self.snapshot.fleet_profile(owner=country_id).get("fleets", [])
                     for ship_id in fleet.get("ship_ids", [])}
            ships = self.snapshot.index.optional_numeric_map("ships")
            localization = self._name_catalog()
            return [{"ship_id": ship_id, **name_projection(saved_object_name(ships[ship_id]), localization)}
                    for ship_id in sorted(owned) if ships.get(ship_id)]

    def countries(self) -> list[dict]:
        if self.snapshot is None:
            return []
        with self._lock:
            localization = self._name_catalog()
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
                            **name_projection(saved_object_name(block), localization),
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

    def visible(self, country_id: int, game_root: Path | None = None, *, presentation=None) -> dict:
        with self._lock:
            snapshot = self.snapshot
            if snapshot is None:
                raise RuntimeError("No game observation is available.")
            if country_id not in snapshot.index.numeric_map("country"):
                raise ValueError("The configured empire is absent from this save.")
            localization = self._name_catalog(presentation)
            projection_key = (snapshot.identity, country_id, game_root, self._name_revision)
            if projection_key == self._visible_key:
                return copy.deepcopy(self._visible_result)
            errors = {}
            domains = {}
            factories = {
                "diplomacy": lambda: self._diplomacy_profile(snapshot, country_id),
                "economy": lambda: snapshot.economy_state(owner=country_id),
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
            source_save = economy.pop("source_save", None) or {}
            fleet = domains.get("military", {})
            fleet.pop("player_country_ids", None)
            visible_systems = [
                s
                for s in fleet.get("systems", [])
                if s.get("discovered_by_owner") or s.get("owned_by_owner")
            ]
            known = {s["system_id"] for s in visible_systems}
            surveyed = surveyed_planet_ids(snapshot.index, country_id) if visible_systems else set()
            for system in visible_systems:
                system["hyperlane_neighbors"] = [
                    n for n in system.get("hyperlane_neighbors", []) if n in known
                ]
                system["survey_status"] = _map_survey_status(
                    system["planet_ids"], surveyed, snapshot.index.planets(), country_id
                )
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
                        "owner_country_id",
                    ):
                        system.pop(key, None)
            fleet["systems"] = visible_systems
            research = domains.get("research", {})
            research.pop("player_country_ids", None)
            for group in (visible_systems, fleet.get("fleets", []), fleet.get("hostile_targets", [])):
                for item in group:
                    name = item.get("saved_name") or ({"key": item["name_key"]} if item.get("name_key") else None)
                    item["display_name"] = name_projection(name, localization)["name"]
            roster = leader_roster(snapshot.index, country_id, localization)
            from iag.stellaris.state.leader_actions import posts as leader_posts
            ideology = ideology_eligibility(snapshot.index, country_id)
            if self._willpower_recorded:
                ideology = {**(ideology or {}), "willpower": willpower_observation(
                    snapshot.index, country_id, economy.get("country", {}).get("stockpile", {}),
                    visible_systems=known, roster=roster,
                )}
                ideology["willpower"]["cultural_envoys"] = cultural_envoy_ships(snapshot.index, fleet)
                if ideology["willpower"]["local_ideologies"]:
                    ideology["coverage"] = "local_ideology_evidence"
            if "economy" in domains:
                economy["leader_roster"] = roster
                if str(source_save.get("version", "")).startswith("4.6."):
                    economy["leader_posts"] = leader_posts(snapshot.index, country_id, "economy")
                economy["market"] = market_profile(snapshot.index, country_id)
                from iag.stellaris.game_knowledge import normalized_version
                if normalized_version(str(source_save.get("version", ""))) == "4.6.2":
                    from iag.stellaris.state.governance_observations_t378 import governance_observations
                    from iag.stellaris.state.governance_observations_t378_catalog import installed_catalog
                    try:
                        from iag.stellaris.state.governance_query_completion_t378 import (
                            complete_governance, correct_pending_summary,
                        )
                        economy["governance_observations"] = complete_governance(
                            governance_observations(
                                snapshot.index, country_id, game_date=self.game_date,
                                snapshot_id=snapshot.identity.sha256, localization=localization,
                                catalog=installed_catalog(game_root) if game_root else None),
                            snapshot.index, country_id, game_date=self.game_date,
                            snapshot_id=snapshot.identity.sha256)
                        ideology = correct_pending_summary(ideology, snapshot.index, country_id)
                    except (ValueError, KeyError) as error:
                        errors["governance_observations"] = str(error)
                    from iag.stellaris.state.species_mega_observations_t378 import species_mega_observations
                    from iag.stellaris.state.species_mega_observations_t378_catalog import installed_catalog as species_mega_catalog
                    try:
                        economy["species_mega_observations"] = species_mega_observations(
                            snapshot.index, country_id, snapshot_id=snapshot.identity.sha256,
                            game_date=self.game_date,
                            catalog=species_mega_catalog(game_root) if game_root else None)
                    except (ValueError, KeyError) as error:
                        errors["species_mega_observations"] = str(error)
                if ideology is not None:
                    economy["ideology"] = ideology
            if "military" in domains:
                fleet["leader_roster"] = copy.deepcopy(roster)
                if str(source_save.get("version", "")).startswith("4.6."):
                    fleet["leader_posts"] = leader_posts(snapshot.index, country_id, "military")
                fleet["owned_colony_links"] = [
                    {"colony_id": row["colony_id"], "planet_id": row["planet_id"]}
                    for row in economy.get("planets", []) if type(row.get("colony_id")) is int
                ]
                from iag.stellaris.game_knowledge import normalized_version
                if normalized_version(str(source_save.get("version", ""))) == "4.6.2":
                    from iag.stellaris.state.player_action_observations_t378 import (
                        military_family_observations,
                    )
                    try:
                        fleet["player_action_observations"] = military_family_observations(
                            snapshot, country_id, game_root=game_root,
                            known_technologies=research.get("known_technologies", ()))
                    except (ValueError, KeyError) as error:
                        errors["military_action_observations"] = str(error)
                if self._willpower_recorded:
                    fleet["galactic_halls"] = ideology["willpower"]["galactic_halls"]
                    fleet["arkship_halls"] = ideology["willpower"]["arkship_halls"]
                    fleet["cultural_envoys"] = ideology["willpower"]["cultural_envoys"]
            if ideology is not None and "diplomacy" in domains:
                domains["diplomacy"]["ideology"] = copy.deepcopy(ideology)
            project_decision_evidence(domains)
            result = {
                "session_id": snapshot.identity.campaign_id,
                "country_id": country_id,
                "game_date": self.game_date,
                "revision": self.revision,
                "timeline": self.timeline,
                "snapshot_id": snapshot.identity.sha256,
                "source": "save",
                "game_version": source_save.get("version"),
                "domains": domains,
                "visibility": "owned_country_and_observed_contacts",
                "errors": errors,
            }
            from iag.stellaris.game_knowledge import normalized_version, SUPPORTED_46_SAVE_RULE_VERSIONS
            if normalized_version(result["game_version"]) in SUPPORTED_46_SAVE_RULE_VERSIONS:
                result["player_events"] = copy.deepcopy(snapshot.index.player_events(country_id, self.game_date))
            self._visible_result = copy.deepcopy(result)
            self._visible_key = projection_key
            return result

    def _diplomacy_profile(self, snapshot, country_id):
        from iag.stellaris.state.diplomacy_profiles import diplomacy_profile

        return diplomacy_profile(snapshot, country_id, localization=self._localization)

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
                    "name": system.get("display_name"),
                    "x": x,
                    "y": y,
                    "owned": system.get("owned_by_owner", False),
                    "surveyed": system["survey_status"] == "surveyed",
                    "survey_status": system["survey_status"],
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
