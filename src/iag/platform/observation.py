"""Pinned local saves and empire-visible state for every platform consumer."""

from __future__ import annotations
from iag.core.tool_timing import acquire, timed

from collections.abc import Callable, Mapping
import copy
import functools
import hashlib
import math
import io
import json
import re
import threading
import time
import zipfile
import zlib
from pathlib import Path

from iag.stellaris.game_knowledge import detect_game_root, parse_clausewitz
from iag.stellaris.state.empire_profiles import cultural_envoy_ships, ideology_eligibility, leader_roster, market_profile, willpower_observation
from iag.stellaris.state.decision_evidence import project_decision_evidence
from iag.stellaris.state.expansion_order_facts import surveyed_by, surveyed_planet_ids
from iag.stellaris.state.fleet_profiles import float_scalar, hyperlane_neighbors, integer_values, optional_section
from iag.stellaris.state.planet_profiles import outer_blocks, quoted_scalar
from iag.platform.game_names import game_names, name_sources
from iag.stellaris.state.saved_names import name_projection, saved_object_name
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot

DATE = re.compile(r'(?m)^date="([^"]+)"')
MONTHLY_AUTOSAVE = re.compile(r'autosave_(\d{4}\.\d{2}\.01)\.sav', re.IGNORECASE)
COUNTRY_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[{}=]|[^\s{}=#"]+')


def _map_systems(index, systems):
    objects = index.optional_numeric_map("galactic_object")
    bypasses = index.optional_numeric_map("bypasses")
    for system in systems:
        visited = system.get("discovered_by_owner") or system.get("owned_by_owner")
        if not visited:
            if not system.get("map_known"):
                continue
            system = {k: system[k] for k in ("system_id", "name_key", "saved_name", "star_class",
                                             "galactic_position", "hyperlane_neighbors", "map_known")}
            system.update(discovered_by_owner=False, owned_by_owner=False, survey_status="unknown")
        block = objects.get(system["system_id"]) or ""
        features = {quoted_scalar(bypasses.get(i) or "", "type")
                    for key in ("bypasses", "natural_wormholes") for i in integer_values(block, key)}
        system["map_features"] = sorted(features & {"lgate", "gateway", "wormhole"})
        yield system


def _map_survey_status(bodies, surveyed, planets, owner):
    """Map evidence only. A body's surveyed_by is a country reference, not a bit mask."""
    count = sum(body in surveyed or surveyed_by(planets.get(body) or "", owner) for body in bodies)
    if not count:
        return "unknown"
    return "surveyed" if count == len(bodies) else "partial"


@functools.lru_cache(maxsize=4096)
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


# The reader's domains, and the ones each department's native tools and orders work on. The economy
# department also commands the civilian ships and stations, which are fleets.
DOMAINS = frozenset({"economy", "military", "diplomacy"})
APPLICATION_DOMAINS = {
    "economy_governance": frozenset({"economy", "military"}),
    "fleet_operations": frozenset({"military"}),
    "etc": frozenset({"diplomacy"}),
    "event_choices": frozenset(),
}


class DepartmentView(Mapping):
    """A command that needs only identity and raw state never projects the empire."""
    def __init__(self, snapshot, country_id, project):
        self.project = project
        self.snapshot = snapshot
        self._orders = {}
        self.header = dict(country_id=country_id, game_date=snapshot.game_date,
                           game_version=snapshot.game_version, snapshot_id=snapshot.identity.sha256)

    def order_domain(self, key):
        if key not in self._orders:
            owner = self.header["country_id"]
            if key == "military":
                domain = self.snapshot.fleet_profile(owner=owner)
                domain = {**domain, "systems": [r for r in domain.get("systems", ())
                                                if r.get("discovered_by_owner") or r.get("owned_by_owner")]}
            elif key == "research":
                domain = self.snapshot.research_profile(owner=owner, game_root=None)
            else:
                domain = self.snapshot.economy_state(owner=owner)
            self._orders[key] = domain
        return self._orders[key]

    @functools.cached_property
    def view(self):
        return self.project()

    def __getitem__(self, key):
        return self.header[key] if key in self.header else self.view[key]

    def __len__(self):
        return len(self.view)

    def __iter__(self):
        return iter(self.view)


class ObservationSource:
    def __init__(self, archive: Path, *, name_settings=None, history=None):
        self.agent_history = history
        self.archive = archive
        archive.mkdir(parents=True, exist_ok=True)
        self.snapshot: WorldSnapshot | None = None
        self._save_snapshot: WorldSnapshot | None = None
        self._live_reader = None
        self._willpower_recorded = False
        self.original: Path | None = None
        self.source_signature: tuple | None = None
        self._loaded_save: tuple[Path, int] | None = None
        self.revision = 0
        self.game_date: str | None = None
        self.timeline = history.timeline if history else 0
        self._world_key = None
        self._lock = threading.RLock()
        self._countries_cache = None
        self._visible = {}  # country -> (projection key, projection)
        self._live_world = {}  # country -> the reading of the running game everyone shares
        self._reading = threading.RLock()
        self._pending_reads = {}
        self._read_at = {}  # (country, domain) -> when its last read from the game began
        self._live_player = None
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

    def attach_live_reader(self, reader) -> None:
        """Supply observations from running game memory while connected."""
        with self._lock:
            if self._live_reader is not reader:
                self._live_reader = reader
                self._countries_cache = None
                self._visible.clear()
                self._live_world.clear()
                self._read_at.clear()

    def detach_live_reader(self) -> None:
        """Fall back to save-backed snapshots when disconnected from a running game."""
        with self._lock:
            if self._live_reader is not None:
                self._live_reader = None
                self.snapshot = self._save_snapshot
                self._countries_cache = None
                self._visible.clear()
                self._live_world.clear()
                self._read_at.clear()

    def live_active(self) -> bool:
        with self._lock:
            return self._live_reader is not None

    @timed("refresh")
    def refresh_live(self, country_id: int | None = None, *, only: frozenset[str] | None = None, warm: bool = False):
        """Read the running game (no pause required) and share the reading.

        `only` names the domains a query or an order is about to use: the empire's own objects
        in them are read from the game this instant, the rest of the reading stays as it was.
        Without it the whole world is walked, which is what the scheduler tick does to keep the
        shared reading current. The game is read outside the lock, so readers of the current
        reading never wait on the next one.
        """
        reader = self._live_reader
        if reader is None:
            return None
        asked = time.monotonic()
        scoped = country_id is not None and only is not None
        key = (id(reader), country_id)
        if scoped:
            with self._lock:
                self._pending_reads.setdefault(key, set()).update(only)
        with acquire(self._reading, "reader_wait"):
            with self._lock:
                if reader is not self._live_reader:
                    self._pending_reads.pop(key, None)
                    return None
                if scoped:
                    # Include the domains requested by other departments already in line.
                    # A request arriving after the read begins still gets its own fresh read.
                    if all(self._read_at.get((country_id, d), 0) >= asked for d in only | {"country"}):
                        return self._live_world[country_id]
                    only = only | self._pending_reads.pop(key, set())
            started = time.monotonic()
            live_snap = reader.read_world(country_id, only=only)
            with self._lock:
                if self._live_reader is not reader:
                    return None
                for domain in (DOMAINS if only is None else only) | {"country"}:
                    self._read_at[(live_snap.country_id, domain)] = started
                if country_id is None:
                    self._live_player = live_snap.country_id
                previous_date = self.game_date
                world = (getattr(live_snap, "world_identity", None), getattr(live_snap, "world_generation", None))
                replaced = self._world_key is not None and world != self._world_key
                self._world_key = world
                if replaced or (
                    previous_date
                    and live_snap.game_date
                    and tuple(map(int, live_snap.game_date.split(".")))
                    < tuple(map(int, previous_date.split(".")))
                ):
                    self.timeline += 1
                    if self.agent_history:
                        self.agent_history.unbound(self.timeline)
                    self._live_world.clear()
                    self._read_at.clear()
                self.revision += 1
                self._live_world[live_snap.country_id] = live_snap
                if self._live_player in (None, live_snap.country_id):
                    self.snapshot = live_snap  # the player's reading; another empire's is world(country)
                self.game_date = live_snap.game_date
                self._willpower_recorded = live_snap.willpower_recorded
                self._countries_cache = None
        if warm:  # Snapshot-local memoization shares work with concurrent readers.
            for project in (live_snap.fleet_profile, live_snap.economy_state):
                try:
                    project(owner=live_snap.country_id)
                except (ValueError, KeyError):
                    pass  # visible() reports the domain that cannot be projected
        return live_snap

    def live_world(self, country_id: int | None = None):
        """The shared reading for this empire; the first to ask for an empire takes its first reading."""
        with self._lock:
            shared = self._live_world.get(self._live_player if country_id is None else country_id)
        return shared or self.refresh_live(country_id)

    def world(self, country_id: int):
        """The reading this empire's views are made from."""
        return (self.live_world(country_id) if self._live_reader is not None else None) or self.snapshot

    def renew_live(self):
        """Renew the shared reading of every empire being read, the player's last; returns it."""
        for country in list(self._live_world):
            if country != self._live_player:
                self.refresh_live(country, warm=True)
        return self.refresh_live(warm=True)

    def follow_loaded_save(self, path: Path):
        """Ignore pre-load files newer than the selected save until the game writes again."""
        with self._lock:
            self._world_key = None
            self._loaded_save = (path, max(p.stat().st_mtime_ns for p in path.parent.rglob("*.sav")))
            self.source_signature = None

    def update(self, settings: dict, session_id: str, *, monthly_ready: Callable[[str], bool] | None = None) -> bool:
        source = (
            Path(settings["save_path"]).expanduser()
            if settings.get("save_path")
            else None
        )
        candidates = []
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
            if self.source_signature is None and not self._loaded_save:
                pin = self._history.get(session_id, {}).get("loaded")
                if pin:
                    self._loaded_save = Path(pin[0]), pin[1]
            if self._loaded_save:
                loaded, cutoff = self._loaded_save
                if (not settings.get("save_path") and Path(settings["save_directory"]) == loaded.parent
                        and source.stat().st_mtime_ns <= cutoff and loaded.is_file()):
                    source = loaded
                    monthly_ready = None  # The game already confirmed this exact file.
                else:
                    self._loaded_save = None
            # Record every completed write between two polls, in order. A confirmed load
            # sets the watermark past files left behind by the abandoned branch.
            watermark = previous.get("written_ns")
            if (self.agent_history and candidates and watermark and not self._loaded_save
                    and source.stat().st_mtime_ns > watermark
                    and previous["observation_epoch"] == settings.get("observation_epoch", 0)):
                last_write = source.stat().st_mtime_ns
                writes = sorted((p.stat().st_mtime_ns, p) for p in candidates if p != source)
                for written, path in writes:
                    if watermark < written <= last_write:
                        self._observe_file(path, settings, session_id, monthly_ready)
            return self._observe_file(source, settings, session_id, monthly_ready)

    def _observe_file(self, source, settings, session_id, monthly_ready):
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
            if not self.agent_history:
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
                if (monthly or self.agent_history) and (bad_member := save.testzip()):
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
        # Disk receipts can lag a running game. Only its live clock can rewind it.
        date_rollback = (
            self._live_reader is None
            and self.game_date
            and date
            and tuple(map(int, date.split(".")))
            < tuple(map(int, self.game_date.split(".")))
        )
        if explicit_reload or date_rollback:
            self.timeline += 1
        self.revision += 1
        archived_stat = path.stat()
        save_snapshot = WorldSnapshot(
            SnapshotIdentity(
                path,
                len(data),
                archived_stat.st_mtime_ns,
                digest,
                session_id,
                self.revision,
            ),
            game_date=date,
        )
        if self.agent_history and date:
            self.timeline = self.agent_history.confirm(save_snapshot, source, stat.st_mtime_ns,
                reload=explicit_reload or bool(date_rollback), timeline=self.timeline, world=self._world_key)
        self._save_snapshot = save_snapshot
        if self._live_reader is None:
            self.snapshot = save_snapshot
        dlcs = dict(parse_clausewitz(metadata)).get("required_dlcs")
        self._required_dlcs = tuple(value for key, value in dlcs if key == "__value__") if isinstance(dlcs, list) else ()
        if self._live_reader is None:
            self._willpower_recorded = isinstance(dlcs, list) and ("__value__", "Willpower") in dlcs
            self.game_date = date
        self.original, self.source_signature = source, signature
        self._countries_cache = None
        self._history[session_id] = {
            "game_date": date,
            "timeline": self.timeline,
            "revision": self.revision,
            "snapshot_id": digest,
            "observation_epoch": observation_epoch,
            "written_ns": self._loaded_save[1] if self._loaded_save else stat.st_mtime_ns,
            "loaded": [str(self._loaded_save[0]), self._loaded_save[1]] if self._loaded_save else None,
        }
        history_tmp = self._history_path.with_suffix(".tmp")
        history_tmp.write_text(json.dumps(self._history), encoding="utf-8")
        history_tmp.replace(self._history_path)
        return True

    def receipt_save(self):
        """Use the observed bytes even after the game rotates the original file."""
        from iag.stellaris.execution.save_reconciliation import read_save
        with self._lock:
            identity = self._save_snapshot.identity
            original, _, mtime, *_ = self.source_signature
        evidence = read_save(identity.path)
        if evidence["sha256"] != identity.sha256:
            raise ValueError("Archived save digest mismatch")
        return {**evidence, "index": WorldStateIndex(evidence["gamestate"]),
                "path": Path(original), "name": Path(original).name, "mtime": mtime / 1e9}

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
        """Names of ships in the requested empire's own fleets (live memory when connected)."""
        snapshot = self.world(country_id)
        with self._lock:
            if snapshot is None:
                return []
            owned = {ship_id for fleet in snapshot.fleet_profile(owner=country_id).get("fleets", [])
                     for ship_id in fleet.get("ship_ids", [])}
            ships = snapshot.index.optional_numeric_map("ships")
            localization = self._name_catalog()
            return [{"ship_id": ship_id, **name_projection(saved_object_name(ships[ship_id]), localization)}
                    for ship_id in sorted(owned) if ships.get(ship_id)]

    def countries(self) -> list[dict]:
        world = self.live_world() if self._live_reader is not None else None
        with self._lock:
            localization = self._name_catalog()
            if world is not None:
                if self._countries_cache and self._countries_cache[0] is world:
                    return copy.deepcopy(self._countries_cache[1])
                players = set(world.index.player_slots())
                result = []
                for key, block in world.index.numeric_map("country").items():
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
                self._countries_cache = (world, result)
                return copy.deepcopy(result)
            if self.snapshot is None:
                return []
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
        return self.visible_snapshot(country_id, game_root, presentation=presentation)[0]

    @timed("projection")
    def visible_snapshot(self, country_id, game_root, *, presentation, snapshot=None, focus=None):
        """An empire's view and the reading it was made from."""
        from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot

        if snapshot is None:
            snapshot = self.world(country_id)
        if snapshot is None:
            raise RuntimeError("No game observation is available.")
        is_live = isinstance(snapshot, LiveWorldSnapshot)
        if not is_live:
            focus = None  # Saved views share the complete projection, including the save version.
        obs_source = "running_game" if is_live else "save"
        if country_id not in snapshot.index.numeric_map("country"):
            raise ValueError("The configured empire is absent from this game state.")
        with acquire(self._lock, "projection_wait"):
            localization = self._name_catalog(presentation)
            projection_key = (snapshot.identity, country_id, game_root, self._name_revision, focus)
            cached = self._visible.get(country_id)
            revision, timeline = self.revision, self.timeline
            game_date = snapshot.game_date if is_live else self.game_date
            willpower = self._willpower_recorded
        if cached and cached[0] == projection_key:
            return copy.deepcopy(cached[1]), snapshot

        # All projection inputs refer to this snapshot. Other empires may publish
        # new readings while we localize names and assemble the requested domain.
        from iag.stellaris.state.diplomacy_profiles import diplomacy_profile
        errors = {}
        domains = {}
        factories = {
            "diplomacy": lambda: diplomacy_profile(snapshot, country_id, localization=localization),
            "economy": lambda: snapshot.economy_state(owner=country_id),
            "military": lambda: copy.deepcopy(
                snapshot.fleet_profile(owner=country_id)
            ),
            "research": lambda: copy.deepcopy(
                snapshot.research_profile(owner=country_id, game_root=game_root)
            ),
        }
        if focus == "fleet_orders":
            factories = {"military": dict}
        elif focus == "system":
            factories = {"military": factories["military"]}
        elif focus in ("outliner", "economy", "diplomacy"):
            requested = {"military", "economy", focus}
            factories = {key: fn for key, fn in factories.items() if key in requested}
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
        game_version = snapshot.game_version if is_live else source_save.get("version")
        fleet = domains.get("military", {})
        fleet.pop("player_country_ids", None)
        visible_systems = list(_map_systems(snapshot.index, fleet.get("systems", [])))
        known = {s["system_id"] for s in visible_systems}
        surveyed = surveyed_planet_ids(snapshot.index, country_id) if visible_systems else set()
        for system in visible_systems:
            system["hyperlane_neighbors"] = [
                n for n in system.get("hyperlane_neighbors", []) if n in known
            ]
            if "planet_ids" not in system:
                continue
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
        if focus == "outliner":
            from iag.stellaris.state.governance_observations_t378 import owned_sectors, sector_rows
            from iag.stellaris.state.player_action_observations_t378 import army_observations
            sectors = owned_sectors(snapshot.index, country_id)
            economy["governance_observations"] = {"records": [
                {"kind": "sector", "identity": str(sid), "details": details}
                for sid, details in sector_rows(snapshot.index, country_id, sectors)]}
            fleet["player_action_observations"] = {"armies": army_observations(snapshot.index, country_id)}
        elif focus in ("system", "fleet_orders"):
            from iag.stellaris.execution.navigation_actions_t378 import observe
            fleet["player_action_observations"] = {"navigation": observe(snapshot.index, country_id)}
        if focus in ("system", "fleet_orders", "outliner"):
            stamps = getattr(snapshot, "domain_timestamps", {})
            if "military" in stamps:
                sources = ({"military", "galaxy_map"} if focus == "system" else
                           DOMAINS | {"research", "galaxy_map"})
                relevant = {k:v for k,v in stamps.items() if k in sources}
                fleet["stale_domains"] = [k for k,v in relevant.items() if v["game_date"] != game_date]
                fleet["read_status"] = ("partial" if any(v.get("status") == "partial" for v in relevant.values())
                                        else "stale" if fleet["stale_domains"] else "read")
            return {"session_id":snapshot.identity.campaign_id, "country_id":country_id, "domains":domains,
                    "source":obs_source, "game_date":game_date, "game_version":game_version, "errors":errors,
                    "snapshot_id":snapshot.identity.sha256, "domain_timestamps":stamps}, snapshot
        if game_root and visible_systems and "economy" in domains and focus not in ("outliner", "diplomacy"):
            from iag.stellaris.state.strategic_view import expansion_targets
            economy["expansion_targets"] = list(expansion_targets(snapshot.index, country_id, visible_systems, game_root))
        fleet["wars"] = domains.get("diplomacy", {}).get("wars", [])
        roster = leader_roster(snapshot.index, country_id, localization)
        from iag.stellaris.state.leader_actions import posts as leader_posts
        ideology = ideology_eligibility(snapshot.index, country_id)
        if willpower:
            ideology = {**(ideology or {}), "willpower": willpower_observation(
                snapshot.index, country_id, economy.get("country", {}).get("stockpile", {}),
                visible_systems=known, roster=roster,
            )}
            ideology["willpower"]["cultural_envoys"] = cultural_envoy_ships(snapshot.index, fleet)
            if ideology["willpower"]["local_ideologies"]:
                ideology["coverage"] = "local_ideology_evidence"
        if focus == "diplomacy":
            from iag.stellaris.state.governance_query_completion_t378 import correct_pending_summary
            if game_version == "4.6.2":
                ideology = correct_pending_summary(ideology, snapshot.index, country_id)
            if ideology is not None:
                economy["ideology"] = ideology
        elif "economy" in domains:
            from iag.stellaris.game_knowledge import normalized_version
            economy["leader_roster"] = roster
            if (normalized_version(str(game_version or "")) or "").startswith("4.6."):
                economy["leader_posts"] = leader_posts(snapshot.index, country_id, "economy")
            economy["market"] = market_profile(snapshot.index, country_id)
            if normalized_version(str(game_version or "")) == "4.6.2":
                from iag.stellaris.state.governance_observations_t378 import governance_observations
                from iag.stellaris.state.governance_observations_t378_catalog import installed_catalog
                try:
                    from iag.stellaris.state.governance_query_completion_t378 import (
                        complete_governance, correct_pending_summary,
                    )
                    economy["governance_observations"] = complete_governance(
                        governance_observations(
                            snapshot.index, country_id, game_date=game_date,
                            snapshot_id=snapshot.identity.sha256, localization=localization,
                            catalog=installed_catalog(game_root) if game_root else None,
                            source=obs_source),
                        snapshot.index, country_id, game_date=game_date,
                        snapshot_id=snapshot.identity.sha256, source=obs_source)
                    ideology = correct_pending_summary(ideology, snapshot.index, country_id)
                except (ValueError, KeyError) as error:
                    errors["governance_observations"] = str(error)
                from iag.stellaris.state.species_mega_observations_t378 import species_mega_observations
                from iag.stellaris.state.species_mega_observations_t378_catalog import installed_catalog as species_mega_catalog
                try:
                    economy["species_mega_observations"] = species_mega_observations(
                        snapshot.index, country_id, snapshot_id=snapshot.identity.sha256,
                        game_date=game_date,
                        catalog=species_mega_catalog(game_root) if game_root else None,
                        source=obs_source)
                except (ValueError, KeyError) as error:
                    errors["species_mega_observations"] = str(error)
            if ideology is not None:
                economy["ideology"] = ideology
        if "military" in domains and focus not in ("economy", "diplomacy"):
            from iag.stellaris.game_knowledge import normalized_version
            fleet["leader_roster"] = copy.deepcopy(roster)
            if (normalized_version(str(game_version or "")) or "").startswith("4.6."):
                fleet["leader_posts"] = leader_posts(snapshot.index, country_id, "military")
            fleet["owned_colony_links"] = [
                {"colony_id": row["colony_id"], "planet_id": row["planet_id"]}
                for row in economy.get("planets", []) if type(row.get("colony_id")) is int
            ]
            if normalized_version(str(game_version or "")) == "4.6.2":
                from iag.stellaris.state.player_action_observations_t378 import (
                    military_family_observations,
                )
                try:
                    fleet["player_action_observations"] = military_family_observations(
                        snapshot, country_id, game_root=game_root,
                        known_technologies=research.get("known_technologies", ()))
                except (ValueError, KeyError) as error:
                    errors["military_action_observations"] = str(error)
            if willpower:
                fleet["galactic_halls"] = ideology["willpower"]["galactic_halls"]
                fleet["arkship_halls"] = ideology["willpower"]["arkship_halls"]
                fleet["cultural_envoys"] = ideology["willpower"]["cultural_envoys"]
        if ideology is not None and "diplomacy" in domains:
            domains["diplomacy"]["ideology"] = copy.deepcopy(ideology)
        project_decision_evidence(domains)
        from iag.stellaris.game_knowledge import normalized_version
        if normalized_version(game_version or "") == "4.6.2":
            for domain in domains.values():
                domain["handbook_topic"] = "decision_checks"
        if is_live:
            for dom_name, dom_data in domains.items():
                if isinstance(dom_data, dict) and dom_name in snapshot.domain_timestamps:
                    sources = {dom_name, "research"}
                    if dom_name in ("economy", "military", "diplomacy"):
                        sources.update(("diplomacy", "military", "economy", "galaxy_map"))
                    stamps = {k: dict(v) for k, v in snapshot.domain_timestamps.items() if k in sources}
                    dom_data["observed_at"] = dict(stamps[dom_name])
                    dom_data["read_sources"] = stamps
                    dom_data["stale_domains"] = [k for k, v in stamps.items() if v["game_date"] != game_date]
                    dom_data["read_status"] = ("partial" if errors or any(v.get("status") == "partial" for v in stamps.values())
                                               else "stale" if dom_data["stale_domains"] else "read")
        result = {
            "session_id": snapshot.identity.campaign_id,
            "country_id": country_id,
            "game_date": game_date,
            "revision": revision,
            "timeline": timeline,
            "snapshot_id": snapshot.identity.sha256,
            "source": obs_source,
            "game_version": game_version,
            "domains": domains,
            "visibility": "owned_country_and_observed_contacts",
            "errors": errors,
        }
        if is_live:
            result["paused"] = snapshot.paused
            result["domain_timestamps"] = copy.deepcopy(snapshot.domain_timestamps)
            result["live_telemetry"] = copy.deepcopy(snapshot.telemetry)
        from iag.stellaris.game_knowledge import normalized_version, SUPPORTED_46_SAVE_RULE_VERSIONS
        if normalized_version(result["game_version"]) in SUPPORTED_46_SAVE_RULE_VERSIONS:
            result["player_events"] = copy.deepcopy(snapshot.index.player_events(country_id, game_date))
            if is_live and "events" in snapshot.domain_timestamps:
                result["player_events"]["observed_at"] = dict(snapshot.domain_timestamps["events"])
        if not focus:
            cached = copy.deepcopy(result)
            with self._lock:
                if revision == self.revision and timeline == self.timeline:
                    self._visible[country_id] = (projection_key, cached)
        return result, snapshot

    def galaxy_map(self, country_id: int, *, adjacent_to=None, direction=None, feature=None) -> dict:
        """Default camera orientation. A filtered answer contains only matching systems and their approach."""
        state, snapshot = self.visible_snapshot(country_id, None, presentation=None, focus="system")
        visible_by_id = {
            s["system_id"]: s
            for s in state["domains"].get("military", {}).get("systems", [])
        }
        raw = snapshot.index.optional_numeric_map("galactic_object")
        if direction and adjacent_to is None:
            raise ValueError("direction requires adjacent_to")
        if adjacent_to is not None:
            origin = visible_by_id.get(adjacent_to)
            if not origin:
                raise ValueError("Choose a known origin system_id")
            candidates = set(origin["hyperlane_neighbors"])
            center = origin["galactic_position"]
        else:
            candidates = visible_by_id if feature else raw
        output = []
        edges = set()
        for key in sorted(candidates):
            block = raw.get(key) or ""
            coordinate = optional_section(block, "coordinate")
            x, y = float_scalar(coordinate, "x"), float_scalar(coordinate, "y")
            vis = visible_by_id.get(key)
            features = vis["map_features"] if vis else []
            if feature and feature not in features:
                continue
            bearing = None
            if adjacent_to is not None:
                angle = math.atan2(center["x"] - x, center["y"] - y)
                bearing = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[round(angle * 4 / math.pi) % 8]
                if direction and direction != bearing:
                    continue
            display_name = vis.get("display_name") if vis is not None else None
            survey_status = vis["survey_status"] if vis is not None else "unknown"
            output.append(
                {
                    "id": key,
                    "system_id": key,
                    "name": display_name,
                    "x": x,
                    "y": y,
                    "star_class": quoted_scalar(block, "star_class") if vis else None,
                    "discovered": bool(vis and (vis.get("discovered_by_owner") or vis.get("owned_by_owner"))),
                    **({"map_known": True, "map_features": features} if vis else {}),
                    **({"direction": bearing} if bearing else {}),
                    "owned": bool(vis.get("owned_by_owner", False)) if vis is not None else False,
                    "surveyed": survey_status == "surveyed",
                    "survey_status": survey_status,
                }
            )
            if adjacent_to is not None:
                edges.add((adjacent_to, key))
            elif not feature:
                for neighbor in hyperlane_neighbors(block):
                    if neighbor in raw:
                        edges.add(tuple(sorted((key, neighbor))))
        result = {
            "systems": output,
            "edges": [{"source": a, "target": b} for a, b in sorted(edges)],
            "source": state["source"],
            "game_date": state["game_date"],
            "source_snapshot": state["snapshot_id"],
            "country_id": country_id,
        }
        if "domain_timestamps" in state and "galaxy_map" in state["domain_timestamps"]:
            result["observed_at"] = dict(state["domain_timestamps"]["galaxy_map"])
        return result
