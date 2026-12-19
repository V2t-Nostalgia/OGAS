"""Live memory world reader and WorldStateIndex adapter for running Stellaris.

Reads live game objects directly from the running Stellaris process over the
read-only Native Runtime pipe (zero disk saves, zero pause required) using the
engine's own CWriter text serializer (`output_mode="text"`). Produces a
`LiveWorldStateIndex` / `LiveWorldSnapshot` duck-typing `WorldStateIndex` and
`WorldSnapshot` so every existing state projection consumes live memory facts
without drifting from the save schema.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from functools import lru_cache
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any
import uuid

from iag.stellaris.execution.native_object_state import NativeObjectState
from iag.stellaris.execution.native_runtime import (
    NativeRecoveredCommandCatalog,
    NativeRuntimeClient,
    NativeRuntimeError,
)
from iag.stellaris.state.extract_game_state import extract_game_state
from iag.stellaris.state.fleet_profiles import direct_bare_scalar, known_system_ids, optional_section, owned_fleet_ids
from iag.stellaris.state.planet_profiles import (
    district_slot_objects,
    integer_list,
    object_reference_list,
    scalar,
)
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot

INVALID_REF = 0xFFFFFFFF

# Native C++ class name -> canonical save table name used by WorldStateIndex.
NATIVE_TO_TABLE: dict[str, str] = {
    "CCountry": "country",
    "CColony": "colony",
    "CPlanet": "planets",
    "CDistrict": "districts",
    "CZone": "zones",
    "CDistrictZoneSlot": "zone_slots",
    "CBuilding": "buildings",
    "CPopGroup": "pop_groups",
    "CPopJob": "pop_jobs",
    "CDeposit": "deposit",
    "CFleet": "fleet",
    "CShip": "ships",
    "CShipDesign": "ship_design",
    "CFleetTemplate": "fleet_template",
    "CArmy": "army",
    "CStarbase": "starbase",
    "CConstructionQueue": "construction_queues",
    "CConstructionQueueItem": "construction_items",
    "CGalacticObject": "galactic_object",
    "CLeader": "leaders",
    "CSpecies": "species_db",
    "CSector": "sectors",
    "CMegaStructure": "megastructures",
    "CPopFaction": "pop_factions",
    "CWar": "war",
    "CFederation": "federation",
    "CTruce": "truce",
    "CAgreement": "agreements",
    "CTradeDeal": "trade_deal",
    "CCouncilPosition": "council_positions",
    "CSituation": "situations",
    "CArchaeologicalSite": "archaeological_sites",
    "CAstralRift": "astral_rifts",
    "CBypass": "bypasses",
    "CResolution": "resolution",
    "CIdeology": "ideologies",
    "CTenet": "tenets",
    "CFirstContact": "first_contacts",
    "CEspionageOperation": "espionage_operations",
    "CSpyNetwork": "spy_networks",
    "CExhibit": "exhibits",
    "CPatronRelation": "patron_relations",
}

LIVE_TABLE_NAMES: frozenset[str] = frozenset(NATIVE_TO_TABLE.values()) | frozenset({"dead_ship"})

WORLD_ROOT_TO_SECTION: dict[str, str] = {
    "CMarket": "market",
    "CSlaveMarketManager": "slave_market_manager",
    "CGalacticCommunity": "galactic_community",
    "CGalaxyConfig": "galaxy",
    "COpenPlayerEventSelectionHistory": "open_player_event_selection_history",
    "COpenPlayerEvents": "player_events",
}

# Save sections that wrap their numeric map inside a single child container key.
WRAPPED_SECTION_KEYS: dict[str, tuple[str, str]] = {
    "council_positions": ("council_positions", "council_positions"),
    "ideologies": ("ideologies", "ideologies"),
    "agreements": ("agreements", "agreements"),
    "situations": ("situations", "situations"),
    "archaeological_sites": ("archaeological_sites", "sites"),
    "first_contacts": ("first_contacts", "contacts"),
    "espionage_operations": ("espionage_operations", "operations"),
    "astral_rifts": ("astral_rifts", "rifts"),
}

CONSTRUCTION_TABLES = ("construction_queues", "construction_items")

# Small/medium governance & diplomacy databases read cleanly by enumeration.
SMALL_ENUM_TYPES: tuple[str, ...] = (
    "CSector",
    "CMegaStructure",
    "CPopFaction",
    "CWar",
    "CFederation",
    "CTruce",
    "CAgreement",
    "CTradeDeal",
    "CCouncilPosition",
    "CSituation",
    "CArchaeologicalSite",
    "CAstralRift",
    "CBypass",
    "CResolution",
    "CIdeology",
    "CTenet",
    "CFirstContact",
    "CEspionageOperation",
    "CSpyNetwork",
    "CExhibit",
    "CPatronRelation",
)

# The tables each domain's walk fills, and the costly projection made from them.
DOMAIN_TABLES: dict[str, tuple[str, ...]] = {
    "economy": ("colony", "planets", "districts", "zones", "zone_slots", "buildings", "pop_groups", "pop_jobs",
                "deposit"),
    "military": ("starbase", "fleet", "ships", "ship_design", "fleet_template", "army", "megastructures", "bypasses"),
    "diplomacy": ("leaders", "species_db", *(NATIVE_TO_TABLE[kind] for kind in SMALL_ENUM_TYPES
                                             if kind not in {"CMegaStructure", "CBypass"})),
}
DOMAIN_PROJECTION = {"economy": "economy_state", "military": "fleet_profile"}

# Regexes for fast ID link extraction without full AST parsing.
_SIMPLE_REF_RE_CACHE: dict[str, re.Pattern[str]] = {}
_SHIP_DESIGN_BLOCK_RE = re.compile(r"\bship_design\s*=\s*(\d+)")
_DESIGN_FIELD_RE = re.compile(r"\bdesign\s*=\s*(\d+)")
_TEMPLATE_REF_RE = re.compile(r"\bfleet_template\s*=\s*(\d+)")
_VERSION_NUM_RE = re.compile(r"\b(\d+\.\d+\.\d+)\b")


def _ref_pattern(key: str) -> re.Pattern[str]:
    pat = _SIMPLE_REF_RE_CACHE.get(key)
    if pat is None:
        pat = re.compile(rf"(?m)^\s*{re.escape(key)}\s*=\s*(\d+)\s*$")
        _SIMPLE_REF_RE_CACHE[key] = pat
    return pat


def _scalar_ref(block: str | None, key: str) -> int | None:
    if not block:
        return None
    val = scalar(block, key)
    if val is None or val < 0 or val >= INVALID_REF:
        return None
    return val


@lru_cache(maxsize=8192)
def _ship_links(raw):
    designs = _valid_ints(int(m) for m in _SHIP_DESIGN_BLOCK_RE.findall(raw) + _DESIGN_FIELD_RE.findall(raw))
    return tuple(designs), _scalar_ref(raw, "fleet")


def _all_refs(block: str | None, key: str) -> list[int]:
    if not block:
        return []
    out: list[int] = []
    for raw in _ref_pattern(key).findall(block):
        val = int(raw)
        if 0 <= val < INVALID_REF:
            out.append(val)
    return out


def _valid_ints(values: Iterable[int | None]) -> list[int]:
    return [v for v in values if isinstance(v, int) and 0 <= v < INVALID_REF]


def _read_owned_shipyards(tables, actor, fetch):
    """Follow the current roster to every yard and source hull in this country."""
    from iag.stellaris.state.fleet_profiles import _fleet_coordinate, integer_values

    fetch([("CCountry", actor)])
    country = tables["country"][actor]
    known = known_system_ids(country, owner=actor, systems=tables["galactic_object"])
    for name in ("fleet", "ships", "galactic_object", "starbase", "ship_design",
                 "construction_queues", "construction_items"):
        tables[name] = {}
    fetch([("CFleet", ref) for ref in _valid_ints(owned_fleet_ids(country))])
    # A station is one of our fleet's ships. Use current locations to find
    # possible bases, then let starbase_identity_profiles prove ownership.
    fleets = tables["fleet"].values()
    locations = {(_fleet_coordinate(raw) or {}).get("origin") for raw in fleets}
    ships = {ref for raw in fleets for ref in integer_values(raw, "ships")}
    fetch([("CGalacticObject", ref) for ref in sorted(locations & known)]
          + [("CShip", ref) for ref in sorted(ships)])
    bases = {ref for raw in tables["galactic_object"].values()
             for ref in _valid_ints([*integer_values(raw, "starbases"), _scalar_ref(raw, "starbase")])}
    designs = set(integer_values(optional_section(country, "ship_design_collection"), "ship_design"))
    designs.update(_scalar_ref(optional_section(raw, "ship_design_implementation"), "design")
                   for raw in tables["ships"].values())
    fetch([("CStarbase", ref) for ref in sorted(bases)]
          + [("CShipDesign", ref) for ref in sorted(_valid_ints(designs))])
    queues, yards = set(), set()
    for raw in tables["starbase"].values():
        if _scalar_ref(raw, "station") not in ships:
            continue
        yard = _scalar_ref(raw, "shipyard_build_queue")
        if yard is not None:
            yards.add(yard)
            queues.update(_valid_ints([yard, _scalar_ref(raw, "build_queue")]))
    fetch([("CConstructionQueue", ref) for ref in sorted(queues)])
    items = [("CConstructionQueueItem", ref) for q in yards
             for ref in integer_values(tables["construction_queues"][q], "items")]
    if items:
        first, *others = sorted(yards)
        fetch(items, queue_id=first, related=others)


def _linked_queue_rows(rows, queue, *others):
    from iag.stellaris.state.fleet_profiles import integer_values
    children = {ref for kind, ref in rows if kind == "CConstructionQueueItem"}
    linked = set()
    for ref in (queue, *others):
        parent = rows.get(("CConstructionQueue", ref))
        if not parent:
            raise ValueError(f"Construction queue {ref} disappeared")
        items = set(integer_values(parent, "items"))
        if missing := items - children:
            raise ValueError(f"Queue {ref} changed during observation: {sorted(missing)}")
        linked.update(items)
    return {key: value for key, value in rows.items()
            if key[0] != "CConstructionQueueItem" or key[1] in linked}


@lru_cache(maxsize=2048)
def _fixed_sensor_origin(raw):
    """Only zero-power civilian installations have a fixed location and class."""
    from iag.stellaris.state.fleet_profiles import _fleet_coordinate, float_scalar
    if (direct_bare_scalar(raw, "ship_class") in {"shipclass_mining_station", "shipclass_research_station"}
            and float_scalar(raw, "military_power") == 0):
        return (_fleet_coordinate(raw) or {}).get("origin")
    return None


def _situation_planets(situations, actor):
    from iag.stellaris.state.domain_facts import fields
    targets = set()
    for raw in situations.values():
        row = fields(raw)
        if row.get("country") != str(actor) or row.get("killed") == "yes":
            continue
        target = dict(row.get("target") or ())
        if target.get("type") == "planet" and str(target.get("id")).isdigit():
            targets.add(int(target["id"]))
    return targets


def _render_numeric_map(entries: Mapping[int, str | None]) -> str:
    if not entries:
        return "\n"
    parts: list[str] = ["\n"]
    for ref_id in sorted(entries):
        block = entries[ref_id]
        if block is None:
            parts.append(f"{ref_id}=none\n")
        else:
            parts.append(f"{ref_id}=\n{{\n{block}\n}}\n")
    return "".join(parts)


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _normalize_game_version(raw: str | None) -> str:
    if not raw:
        return "4.6.2"
    m = _VERSION_NUM_RE.search(str(raw))
    return m.group(1) if m else str(raw)


def _rid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


class LiveWorldStateIndex(WorldStateIndex):
    """WorldStateIndex backed directly by CWriter text blocks read from live memory."""

    def __init__(
        self,
        *,
        tables: Mapping[str, Mapping[int, str | None]],
        roots: Mapping[str, str],
        player_slots: tuple[int, ...],
        game_date: str,
        game_version: str,
    ) -> None:
        self._tables: dict[str, dict[int, str | None]] = {
            name: dict(sorted(entries.items(), key=lambda kv: kv[0] & 0x00FFFFFF))
            for name, entries in tables.items()
        }
        self._roots: dict[str, str] = dict(roots)
        self._player_slots = tuple(player_slots)
        self.game_date = game_date
        self.game_version = game_version
        open_events = self._roots.get("player_events", "")
        header_parts = [
            f'version="{game_version}"\n',
            f'date="{game_date}"\n',
        ]
        if open_events:
            header_parts.append(open_events)
            if not open_events.endswith("\n"):
                header_parts.append("\n")
        super().__init__("".join(header_parts))

    def numeric_map(self, name: str) -> dict[int, str | None]:
        if name in self._tables:
            return self._tables[name]
        if name in LIVE_TABLE_NAMES:
            return {}
        return super().numeric_map(name)

    def optional_numeric_map(self, name: str) -> dict[int, str | None]:
        if name in self._tables:
            return self._tables[name]
        if name in LIVE_TABLE_NAMES:
            return {}
        return super().optional_numeric_map(name)

    def planets(self) -> dict[int, str | None]:
        return self._tables.get("planets", {})

    def starbases(self) -> dict[int, str | None]:
        return self._tables.get("starbase", {})

    def construction_queues(self) -> dict[int, str | None]:
        return self._tables.get("construction_queues", {})

    def construction_items(self) -> dict[int, str | None]:
        return self._tables.get("construction_items", {})

    def player_slots(self) -> tuple[int, ...]:
        return self._player_slots

    def section(self, name: str, *, allow_indent: bool = False) -> str:
        if name in self._roots:
            return self._roots[name]
        if name == "player":
            return self._memo(
                ("live_section", "player"),
                lambda: "".join(f"{{\n\tcountry={cid}\n}}\n" for cid in self._player_slots) or "\n",
            )
        if name == "planets":
            return self._memo(
                ("live_section", "planets"),
                lambda: f"\nplanet={{{_render_numeric_map(self.planets())}}}\n",
            )
        if name == "starbase_mgr":
            return self._memo(
                ("live_section", "starbase_mgr"),
                lambda: f"\nstarbases={{{_render_numeric_map(self.starbases())}}}\n",
            )
        if name == "construction":
            return self._memo(
                ("live_section", "construction"),
                lambda: (
                    f"\nqueue_mgr={{\nqueues={{{_render_numeric_map(self.construction_queues())}}}\n}}\n"
                    f"item_mgr={{\nitems={{{_render_numeric_map(self.construction_items())}}}\n}}\n"
                ),
            )
        if name in WRAPPED_SECTION_KEYS:
            table_name, inner_key = WRAPPED_SECTION_KEYS[name]
            return self._memo(
                ("live_section", name),
                lambda t=table_name, k=inner_key: f"\n{k}={{{_render_numeric_map(self._tables.get(t, {}))}}}\n",
            )
        if name in self._tables or name in LIVE_TABLE_NAMES:
            return self._memo(
                ("live_section", name),
                lambda n=name: _render_numeric_map(self._tables.get(n, {})),
            )
        return super().section(name, allow_indent=allow_indent)


class LiveWorldSnapshot(WorldSnapshot):
    """WorldSnapshot backed by a LiveWorldStateIndex (never reads saves on disk)."""

    def __init__(
        self,
        *,
        identity: SnapshotIdentity,
        live_index: LiveWorldStateIndex,
        game_date: str,
        native_game_date: int,
        game_version: str,
        paused: bool,
        world_identity: int,
        world_generation: int,
        country_id: int,
        player_country_id: int | None,
        galaxy_uuid: str | None,
        ironman: bool,
        domain_timestamps: Mapping[str, dict[str, Any]],
        telemetry: Mapping[str, Any],
        willpower_recorded: bool = False,
    ) -> None:
        super().__init__(identity, game_date=game_date)
        self._live_index = live_index
        self.native_game_date = native_game_date
        self.game_version = game_version
        self.paused = paused
        self.world_identity = world_identity
        self.world_generation = world_generation
        self.country_id = country_id
        self.player_country_id = player_country_id
        self.galaxy_uuid = galaxy_uuid
        self.ironman = ironman
        self.domain_timestamps = {k: dict(v) for k, v in domain_timestamps.items()}
        self.telemetry = dict(telemetry)
        self.willpower_recorded = willpower_recorded

    @property
    def text(self) -> str:
        return self._live_index.text

    @property
    def index(self) -> WorldStateIndex:
        return self._live_index

    def source_identity(self) -> dict[str, Any]:
        return {
            "source": "running_game",
            "world_identity": self.world_identity,
            "world_generation": self.world_generation,
            "game_date": self.game_date,
            "native_game_date": self.native_game_date,
            "snapshot_id": self.identity.sha256,
        }

    def _economy_state_base(self, *, owner: int | None = None) -> dict[str, Any]:
        def build() -> dict[str, Any]:
            state = extract_game_state(
                self.text,
                save_path=None,
                owner=owner,
                state_index=self.index,
            )
            dq = state.get("data_quality")
            if isinstance(dq, dict):
                dq["source_kind"] = "running_game_memory"
                dq["fact_priority"] = "authoritative_live_memory"
                dq["limitations"] = [
                    "Values are read directly from running game memory without pausing or saving.",
                    "UI rounding may differ from stored floating-point values.",
                ]
            return state

        return self._memo(("economy_state", owner), build)


@dataclass
class _CachedObject:
    text: str
    sha256: str
    native_date: int
    fetched_at: float
    total_bytes: int


@dataclass
class _ReadMetrics:
    slice_elapsed_ms: list[float] = field(default_factory=list)
    by_type: dict[str, int] = field(default_factory=dict)
    deferred: dict[str, int] = field(default_factory=dict)
    objects_fetched: int = 0
    objects_from_cache: int = 0
    missing: list[tuple[str, int | None]] = field(default_factory=list)
    bytes_fetched: int = 0
    enum_calls: int = 0
    enum_elapsed_ms: float = 0.0
    root_calls: int = 0

    def summary(self, wall_ms: float) -> dict[str, Any]:
        slices = sorted(self.slice_elapsed_ms)
        max_slice = slices[-1] if slices else 0.0
        p95_slice = slices[min(len(slices) - 1, int(len(slices) * 0.95))] if slices else 0.0
        avg_slice = (sum(slices) / len(slices)) if slices else 0.0
        total_gt = sum(slices) + self.enum_elapsed_ms
        rate = (self.objects_fetched / (wall_ms / 1000.0)) if wall_ms > 0 else 0.0
        gt_rate = (self.objects_fetched / (sum(slices) / 1000.0)) if slices and sum(slices) > 0 else 0.0
        total_objs = self.objects_fetched + self.objects_from_cache
        return {
            "wall_ms": round(wall_ms, 2),
            "slice_count": len(slices),
            "game_thread_total_ms": round(total_gt, 3),
            "game_thread_serialize_ms": round(sum(slices), 3),
            "game_thread_enum_ms": round(self.enum_elapsed_ms, 3),
            "game_thread_max_slice_ms": round(max_slice, 3),
            "game_thread_p95_slice_ms": round(p95_slice, 3),
            "game_thread_avg_slice_ms": round(avg_slice, 3),
            "objects_fetched": self.objects_fetched,
            "fetched_by_type": self.by_type, "deferred_by_type": self.deferred,
            "objects_from_cache": self.objects_from_cache,
            "objects_unresolved": len(self.missing),
            "cache_hit_rate": round(self.objects_from_cache / total_objs, 4) if total_objs else 0.0,
            "bytes_fetched": self.bytes_fetched,
            "objects_per_sec_wall": round(rate, 1),
            "objects_per_sec_game_thread": round(gt_rate, 1),
            "enum_calls": self.enum_calls,
        }


class LiveWorldReader:
    """Incremental, time-sliced live memory reader for running Stellaris 4.6.2+.

    No pause is ever required. Keeps game-thread stall per Idle frame bounded
    by `slice_budget_us` (default 8000 us = 8 ms) and caches semi-static
    objects (galaxy systems, species, designs, surveyed planets, foreign
    entities) across reads while refreshing owned/dynamic objects as the
    in-game date or tick advances.
    """

    def __init__(
        self,
        client: NativeRuntimeClient | str | Path,
        *,
        session_id: str | None = None,
        slice_budget_us: int = 8000,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.client = (
            NativeRuntimeClient(client, timeout_seconds=timeout_seconds)
            if isinstance(client, (str, Path))
            else client
        )
        self.session_id = session_id
        self.slice_budget_us = max(1000, min(int(slice_budget_us), 8000))
        self._lock = threading.RLock()
        self._catalog: NativeRecoveredCommandCatalog | None = None
        self._game_version: str | None = None
        self._tokens: dict[tuple[int, int, int], str] = {}  # one read grant per empire, kept for the world's life
        self._world_key: tuple[int, int] | None = None
        self._cache: dict[tuple[str, int], _CachedObject] = {}
        self._galaxy_config: str | None = None
        self._enum_cache: dict[str, tuple[tuple[int, ...], int, float]] = {}
        self._revision = 0
        self._last: dict[int, LiveWorldSnapshot] = {}  # the last walk for each empire
        self._surveyed: dict[int, set[int]] = {}
        self._last_month_key: dict[int, str] = {}
        self._shipyards = {}

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()
            self._galaxy_config = None
            self._enum_cache.clear()
            self._last.clear()
            self._last_month_key.clear()
            self._shipyards.clear()
            self._surveyed.clear()

    def _ensure_catalog_and_grant(
        self, country_id: int
    ) -> tuple[NativeRecoveredCommandCatalog, dict[str, Any], dict[str, Any], str]:
        sess = self.client.session_identity(request_id=_rid("live-sess"))
        camp = self.client.inspect_campaign_identity()
        if not camp.get("in_campaign") or not camp.get("game_started"):
            raise NativeRuntimeError("Running game is not in an active campaign.")
        world_identity = int(sess["world_identity"])
        world_generation = int(sess.get("world_generation", 0))
        native_date = int(sess["game_date"])
        controller_id = int(sess["country_id"])

        if self._catalog is None or self._catalog.process_id != int(sess["process_id"]):
            self._catalog = self.client.describe_recovered_commands(request_id=_rid("live-cat"))
            self._tokens.clear()
            try:
                tools = self.client.describe_tools()
                self._game_version = _normalize_game_version(tools.game_version)
            except Exception:
                self._game_version = "4.6.2"

        if "text" not in self._catalog.native_object_output_modes:
            raise NativeRuntimeError(
                "Loaded Native Runtime does not advertise text-mode serialization (r34 required)."
            )

        world_key = (world_identity, world_generation)
        if self._world_key != world_key:
            self.clear_cache()
            self._world_key = world_key
            self._tokens.clear()

        grant_key = (world_identity, self._catalog.instance_id, country_id)
        if grant_key not in self._tokens:
            token = secrets.token_hex(32)
            self.client.bind_native_read(
                request_id=_rid("live-bind"),
                country_id=country_id,
                controller_country_id=controller_id,
                catalog=self._catalog,
                expected_world=world_identity,
                expected_date=native_date,
                token=token,
            )
            self._tokens[grant_key] = token

        return self._catalog, sess, camp, self._tokens[grant_key]

    def _enumerate(
        self,
        *,
        catalog: NativeRecoveredCommandCatalog,
        country_id: int,
        world_identity: int,
        native_date: int,
        token: str,
        native_type: str,
        metrics: _ReadMetrics,
        cache_same_date: bool = False,
        force: bool = False,
    ) -> tuple[int, ...]:
        if native_type not in catalog.native_reference_query_types:
            return ()
        if cache_same_date and not force:
            cached = self._enum_cache.get(native_type)
            if cached is not None and cached[1] == native_date:
                return cached[0]
        domain = self.client.enumerate_native_references(
            request_id=_rid("live-enum"),
            country_id=country_id,
            catalog=catalog,
            expected_world=world_identity,
            expected_date=native_date,
            token=token,
            native_type=native_type,
            frozen=False,
            authorization="read_only",
            time_budget_us=min(self.slice_budget_us, catalog.native_object_time_budget_us),
        )
        metrics.enum_calls += 1
        metrics.enum_elapsed_ms += domain.elapsed_ns / 1e6
        refs = tuple(domain.references)
        self._enum_cache[native_type] = (refs, native_date, time.monotonic())
        return refs

    def _fetch_objects(
        self,
        *,
        catalog: NativeRecoveredCommandCatalog,
        country_id: int,
        world_identity: int,
        native_date: int,
        token: str,
        requests: Sequence[tuple[str, int]],
        metrics: _ReadMetrics,
        refresh: bool = False,
        refresh_refs: Iterable[int | tuple[str, int]] = (),
        refresh_if_older_than_date: int | None = None,
        refresh_period_days: int | None = None,
        max_bytes_per_object: int = 512 * 1024,
    ) -> dict[tuple[str, int], str]:
        """Fetch objects in short game-thread slices; serve cached hits locally."""
        supported = set(catalog.native_object_query_types)
        results: dict[tuple[str, int], str] = {}
        to_fetch: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        due = []
        for kind, ref in requests:
            if kind not in supported or ref < 0 or ref >= INVALID_REF:
                continue
            key = (kind, ref)
            if key in seen:
                continue
            seen.add(key)
            cached = self._cache.get(key)
            if cached is not None and not refresh and ref not in refresh_refs and key not in refresh_refs:
                cutoff = refresh_if_older_than_date
                if refresh_period_days:
                    # Spread background work across game days, even after a cold
                    # start when every object has the same read timestamp.
                    day = native_date // 24
                    cutoff = (day - (day - ref) % refresh_period_days) * 24
                if refresh_period_days and cached.native_date < cutoff:
                    due.append((cached.native_date, key, cached))
                    continue
                if cutoff is None or cached.native_date >= cutoff:
                    results[key] = cached.text
                    metrics.objects_from_cache += 1
                    continue
            to_fetch.append(key)

        # Background objects can all age out while the engine advances between
        # reads. Drain oldest first. New, local and explicitly targeted objects
        # above never share this budget.
        if due:
            due.sort(key=lambda entry: entry[0])
            for n, (_, key, cached) in enumerate(due):
                if n < 32:
                    to_fetch.append(key)
                else:
                    results[key] = cached.text
                    metrics.objects_from_cache += 1
                    metrics.deferred[key[0]] = metrics.deferred.get(key[0], 0) + 1

        if not to_fetch:
            return results

        effective_max = min(max_bytes_per_object, catalog.native_object_query_max_bytes)
        slice_budget = min(self.slice_budget_us, catalog.native_object_time_budget_us)
        # Keep each wire batch modest so selector encoding stays well below 60 KB
        # and unresolved references can be isolated cleanly.
        chunk_size = 512
        for chunk_start in range(0, len(to_fetch), chunk_size):
            chunk = to_fetch[chunk_start : chunk_start + chunk_size]
            cursor = 0
            span = chunk_size
            while cursor < len(chunk):
                pending = tuple(chunk[cursor:cursor + span])
                try:
                    batch = self.client.inspect_native_objects(
                        request_id=_rid("live-obj"),
                        country_id=country_id,
                        catalog=catalog,
                        expected_world=world_identity,
                        expected_date=native_date,
                        token=token,
                        objects=pending,
                        max_bytes_per_object=effective_max,
                        output_mode="text",
                        frozen=False,
                        authorization="read_only",
                        response_budget=catalog.native_object_response_budget,
                        time_budget_us=slice_budget,
                    )
                except NativeRuntimeError as error:
                    if "identity_changed" in str(error):
                        raise
                    # Isolate a stale/deleted reference in this slice without failing the read.
                    if len(pending) == 1:
                        self._cache.pop(pending[0], None)
                        metrics.missing.append(pending[0])
                        cursor += 1
                        span = chunk_size
                        continue
                    span = len(pending) // 2
                    continue

                metrics.slice_elapsed_ms.append(batch.elapsed_ns / 1e6)
                for obj in batch.objects:
                    key = (obj.native_type, int(obj.reference))
                    if not getattr(obj, "resolved", True):
                        self._cache.pop(key, None)
                        metrics.missing.append(key)
                        continue
                    text = self._store_object(obj, batch.game_date, metrics)
                    results[key] = text

                span = chunk_size
                if batch.next_index is None:
                    cursor += len(pending)
                    continue
                if batch.next_index > 0:
                    cursor += batch.next_index
                elif batch.completed_count > 0:
                    cursor += batch.completed_count
                else:
                    # Single item did not fit or stalled; retry once with max allowed bytes.
                    item = pending[0]
                    try:
                        one = self.client.inspect_native_object(
                            request_id=_rid("live-big"),
                            country_id=country_id,
                            catalog=catalog,
                            expected_world=world_identity,
                            expected_date=native_date,
                            token=token,
                            native_type=item[0],
                            reference=item[1],
                            operation="serialize",
                            max_bytes=catalog.native_object_query_max_bytes,
                            output_mode="text",
                            frozen=False,
                            authorization="read_only",
                            response_budget=catalog.native_object_response_budget,
                            time_budget_us=catalog.native_object_time_budget_us,
                        )
                        metrics.slice_elapsed_ms.append(one.elapsed_ns / 1e6)
                        if getattr(one, "resolved", True):
                            results[item] = self._store_object(one, one.game_date_after, metrics)
                        else:
                            self._cache.pop(item, None)
                            metrics.missing.append(item)
                    except NativeRuntimeError:
                        self._cache.pop(item, None)
                        metrics.missing.append(item)
                    cursor += 1
        return results

    def _store_object(
        self, obj: NativeObjectState, native_date: int, metrics: _ReadMetrics
    ) -> str:
        raw = bytes.fromhex(obj.data_hex or "")
        text = raw.decode("utf-8", errors="replace")
        entry = _CachedObject(
            text=text,
            sha256=obj.sha256 or hashlib.sha256(raw).hexdigest(),
            native_date=native_date,
            fetched_at=time.monotonic(),
            total_bytes=obj.total_bytes or len(raw),
        )
        assert obj.reference is not None
        self._cache[(obj.native_type, int(obj.reference))] = entry
        metrics.objects_fetched += 1
        metrics.by_type[obj.native_type] = metrics.by_type.get(obj.native_type, 0) + 1
        metrics.bytes_fetched += len(raw)
        return text

    def _fetch_world_roots(
        self,
        *,
        catalog: NativeRecoveredCommandCatalog,
        country_id: int,
        world_identity: int,
        native_date: int,
        token: str,
        metrics: _ReadMetrics,
        force: bool = False,
        sections: frozenset[str] | None = None,
    ) -> dict[str, str]:
        roots: dict[str, str] = {}
        available = set(catalog.native_world_root_query_types)
        slice_budget = min(self.slice_budget_us, catalog.native_object_time_budget_us)
        to_fetch: list[str] = []
        for root_type, section_name in WORLD_ROOT_TO_SECTION.items():
            if root_type not in available or (sections is not None and section_name not in sections):
                continue
            # Orders, votes and popups can change while the game is paused.
            # Only the galaxy configuration is immutable for this campaign.
            if root_type == "CGalaxyConfig" and not force and self._galaxy_config is not None:
                roots[section_name] = self._galaxy_config
                metrics.objects_from_cache += 1
                continue
            to_fetch.append(root_type)

        if not to_fetch:
            return roots

        for root_type in to_fetch:
            section_name = WORLD_ROOT_TO_SECTION[root_type]
            try:
                obj = self.client.inspect_native_object(
                    request_id=_rid("live-root"),
                    country_id=country_id,
                    catalog=catalog,
                    expected_world=world_identity,
                    expected_date=native_date,
                    token=token,
                    native_type=root_type,
                    reference=None,
                    operation="serialize_root",
                    max_bytes=min(2 * 1024 * 1024, catalog.native_object_query_max_bytes),
                    output_mode="text",
                    frozen=False,
                    authorization="read_only",
                    response_budget=catalog.native_object_response_budget,
                    time_budget_us=slice_budget,
                )
                metrics.slice_elapsed_ms.append(obj.elapsed_ns / 1e6)
                metrics.root_calls += 1
                raw = bytes.fromhex(obj.data_hex or "")
                text = raw.decode("utf-8", errors="replace")
                metrics.objects_fetched += 1
                metrics.bytes_fetched += len(raw)
                if root_type == "CGalaxyConfig":
                    self._galaxy_config = text
                roots[section_name] = text
            except NativeRuntimeError:
                metrics.missing.append((root_type, None))
                roots.setdefault(section_name, "")
        return roots

    def _player_slots(self, default_player: int | None) -> tuple[int, ...]:
        try:
            guard = self.client.inspect_multiplayer_guard()
            seats = getattr(guard, "seats", None) or ()
            slots = tuple(
                int(seat.country_id)
                for seat in seats
                if getattr(seat, "country_id", None) is not None
                and 0 <= int(seat.country_id) < INVALID_REF
            )
            if slots:
                return slots
        except Exception:
            pass
        if default_player is not None and 0 <= default_player < INVALID_REF:
            return (int(default_player),)
        return ()

    def station_snapshot(self, base, system_id):
        return self._point_snapshot(base, system_id)

    def event_snapshot(self, base):
        return self._point_snapshot(base, None)

    def country_snapshot(self, base, *, market=False):
        return self._point_snapshot(base, None, country_roots=frozenset({"market"} if market else ()))

    def building_queues_snapshot(self, base):
        return self._point_snapshot(base, None, building_queues=True)

    def situation_snapshot(self, base):
        return self._point_snapshot(base, None, situations=True)

    def shipyards_snapshot(self, base):
        return self._point_snapshot(base, None, shipyards=True)

    def shipyard_snapshot(self, base, yard, design=None):
        return self._point_snapshot(base, None, yard=yard, design=design)

    def proposal_snapshot(self, base, recipient):
        return self._point_snapshot(base, None, recipient=recipient)

    def leader_snapshot(self, base, leader, fleet, position=None):
        return self._point_snapshot(base, None, leader_post=(leader, fleet, position))

    def colony_queue_snapshot(self, base, colony, army):
        return self._point_snapshot(base, None, colony_queue=(colony, army))

    def _point_snapshot(self, base, system_id, *, country_roots=None, building_queues=False, shipyards=False, yard=None, design=None, situations=False, colony_queue=None, leader_post=None, recipient=None):
        """An isolated order witness never publishes over a concurrent galaxy walk."""
        from iag.stellaris.state.fleet_profiles import integer_values
        actor = base.country_id
        catalog = self._catalog
        token = self._tokens.get((base.world_identity, catalog.instance_id, actor))
        if not token or self._world_key != (base.world_identity, base.world_generation):
            raise ValueError("Order witness world changed")
        # Private scratch tables; never publish a scoped read as a world observation.
        scratch = LiveWorldReader(self.client, session_id=self.session_id, slice_budget_us=self.slice_budget_us)
        tables = dict(base.tables)
        metrics = _ReadMetrics()
        started = time.monotonic()
        def fetch(requests, *, queue_id=None, related=()):
            if queue_id is not None:
                # A job may finish between following the queue link and reading
                # its children. Sample the parent with the children in this slice.
                requests = [*requests, *(("CConstructionQueue", q) for q in (queue_id, *related))]
            rows = scratch._fetch_objects(
                catalog=catalog, country_id=actor, world_identity=base.world_identity,
                native_date=base.native_game_date, token=token, requests=requests, metrics=metrics,
                refresh=queue_id is not None, max_bytes_per_object=catalog.native_object_query_max_bytes)
            if queue_id is not None:
                rows = _linked_queue_rows(rows, queue_id, *related)
                requests = [key for key in requests if key[0] != "CConstructionQueueItem"]
                tables["construction_items"] = {}
            if missing := set(requests) - rows.keys():
                raise ValueError(f"Order witness reference changed: {sorted(missing)}")
            for (kind, ref), raw in rows.items():
                name = NATIVE_TO_TABLE[kind]
                if tables[name] is base.tables[name]:
                    tables[name] = dict(tables[name])
                tables[name][ref] = raw

        roots = base.index._roots
        if situations:
            refs = scratch._enumerate(catalog=catalog, country_id=actor, world_identity=base.world_identity,
                native_date=base.native_game_date, token=token, metrics=metrics, native_type="CSituation", force=True)
            tables["situations"] = {}
            fetch([("CCountry", actor), *(("CSituation", ref) for ref in refs)])
            fetch([("CPlanet", pid) for pid in _situation_planets(tables["situations"], actor)])
            roots = {}
        elif recipient is not None:
            from iag.stellaris.state.fleet_profiles import country_relation_profiles
            fetch([("CCountry", actor)])
            contact = country_relation_profiles(tables["country"][actor]).get(recipient)
            if recipient == actor or not contact or not (contact["contact"] or contact["communications"]):
                raise ValueError("No diplomatic contact with the recipient")
            fetch([("CCountry", recipient)])
            roots = {}
        elif leader_post is not None:
            leader, fleet, position = leader_post
            fetch([("CCountry", actor), ("CLeader", leader)])
            if position is not None:
                government = optional_section(tables["country"][actor], "government")
                if position not in integer_values(government or "", "council_positions"):
                    raise ValueError("Council seat is no longer owned")
                fetch([("CCouncilPosition", position)])
                if _scalar_ref(tables["council_positions"][position], "country") != actor:
                    raise ValueError("Council seat changed country")
            if fleet is not None:
                if fleet not in owned_fleet_ids(tables["country"][actor]):
                    raise ValueError("Science fleet is no longer owned")
                fetch([("CFleet", fleet)])
                fetch([("CShip", ref) for ref in integer_values(tables["fleet"][fleet], "ships")])
            roots = {}
        elif building_queues:
            # The native selector supplies slots and checks each building. The
            # ranking needs the treasury and outstanding building orders only.
            fetch([("CCountry", actor)])
            colonies = _valid_ints(integer_values(tables["country"][actor], "owned_planets"))
            fetch([("CColony", ref) for ref in colonies])
            surfaces = {}
            for ref in colonies:
                carrier = optional_section(tables["colony"][ref], "carrier")
                if carrier and direct_bare_scalar(carrier, "type") == "planet":
                    planet = _scalar_ref(carrier, "reference")
                    if planet is None:
                        raise ValueError("Colony carrier changed")
                    surfaces[planet] = ref
            fetch([("CPlanet", ref) for ref in surfaces])
            queues = []
            for ref, colony in surfaces.items():
                surface = tables["planets"][ref]
                if _scalar_ref(surface, "owner") != actor or _scalar_ref(surface, "colony") != colony:
                    raise ValueError("Colony ownership changed")
                queue = _scalar_ref(surface, "build_queue")
                if queue is not None:
                    queues.append(queue)
            tables["construction_queues"] = {}
            tables["construction_items"] = {}
            fetch([("CConstructionQueue", q) for q in queues])
            items = [("CConstructionQueueItem", item) for q in queues
                     for item in integer_values(tables["construction_queues"][q], "items")]
            if items:
                fetch(items, queue_id=queues[0], related=queues[1:])
            roots = {}
        elif colony_queue is not None:
            colony, army = colony_queue
            fetch([("CCountry", actor), ("CColony", colony)])
            block = tables["colony"][colony]
            planet = _scalar_ref(optional_section(block, "carrier"), "reference")
            if planet is None:
                raise ValueError("Colony carrier changed")
            fetch([("CPlanet", planet)])
            surface = tables["planets"][planet]
            if _scalar_ref(surface, "owner") != actor or _scalar_ref(surface, "colony") != colony:
                raise ValueError("Colony ownership changed")
            queue = _scalar_ref(block, "army_build_queue") if army else _scalar_ref(surface, "build_queue")
            if queue is None:
                raise ValueError("Colony queue unavailable")
            tables["construction_queues"] = {}
            tables["construction_items"] = {}
            fetch([("CConstructionQueue", queue)])
            items = integer_values(tables["construction_queues"][queue], "items")
            if items:
                fetch([("CConstructionQueueItem", ref) for ref in items], queue_id=queue)
            roots = {}
        elif shipyards:
            _read_owned_shipyards(tables, actor, fetch)
            roots = {}
        elif yard is not None:
            # Follow the full ownership chain and the queue actually attached
            # to this base. Another yard's orders cannot witness this Post.
            requests = [("CCountry", actor), ("CStarbase", yard)]
            if design is not None:
                requests.append(("CShipDesign", design))
            fetch(requests)
            starbase = tables["starbase"][yard]
            station = _scalar_ref(starbase, "station")
            queue = _scalar_ref(starbase, "shipyard_build_queue")
            if station is None or queue is None:
                raise ValueError("Shipyard no longer available")
            queues = _valid_ints([queue, _scalar_ref(starbase, "build_queue")])
            fetch([("CShip", station), *(("CConstructionQueue", ref) for ref in queues)])
            fleet = _scalar_ref(tables["ships"][station], "fleet")
            if fleet not in owned_fleet_ids(tables["country"][actor]):
                raise ValueError("Shipyard ownership changed")
            items = integer_values(tables["construction_queues"][queue], "items")
            fetch([("CFleet", fleet), *(("CConstructionQueueItem", ref) for ref in items)], queue_id=queue)
            roots = {}
        elif country_roots is not None:
            fetch([("CCountry", actor)])
            roots = scratch._fetch_world_roots(
                catalog=catalog, country_id=actor, world_identity=base.world_identity,
                native_date=base.native_game_date, token=token, metrics=metrics, sections=country_roots)
            if metrics.missing or roots.keys() != country_roots:
                raise ValueError("Incomplete country witness")
        elif system_id is None:
            # Selection history and country effects have their own
            # witness. Never wait for an unrelated full galaxy refresh.
            fetch([("CCountry", actor)])
            sections = frozenset({"player_events", "open_player_event_selection_history"})
            roots = scratch._fetch_world_roots(
                catalog=catalog, country_id=actor, world_identity=base.world_identity,
                native_date=base.native_game_date, token=token, metrics=metrics, sections=sections)
            if metrics.missing or roots.keys() != sections:
                raise ValueError("Incomplete event history")
            for kind in ("CFirstContact", "CPopFaction"):
                if kind in catalog.native_object_query_types and kind in catalog.native_reference_query_types:
                    refs = scratch._enumerate(catalog=catalog, country_id=actor, world_identity=base.world_identity,
                        native_date=base.native_game_date, token=token, metrics=metrics, native_type=kind, force=True)
                    tables[NATIVE_TO_TABLE[kind]] = {}
                    fetch([(kind, ref) for ref in refs])
                else:
                    tables[NATIVE_TO_TABLE[kind]] = {}
        else:
            fetch([("CCountry", actor), ("CGalacticObject", system_id)])
            system = tables["galactic_object"][system_id]
            planets = _all_refs(system, "planet")
            bases = _valid_ints(integer_values(system, "starbases"))
            fleets = owned_fleet_ids(tables["country"][actor])
            fetch([("CPlanet", p) for p in planets] + [("CStarbase", ref) for ref in bases]
                  + [("CFleet", f) for f in fleets])
            stations = [_scalar_ref(tables["starbase"][ref], "station") for ref in bases]
            fetch([("CDeposit", ref) for p in planets for ref in integer_values(tables["planets"][p], "deposits")]
                  + [("CShip", ship) for ship in stations if ship is not None])
        session = self.client.session_identity(request_id=_rid("station"))
        campaign = self.client.inspect_campaign_identity()
        if ((session["world_identity"], session.get("world_generation", 0)) != self._world_key
                or self._world_key != (base.world_identity, base.world_generation)
                or campaign.get("galaxy_uuid") != base.galaxy_uuid):
            raise ValueError("Order witness campaign changed")
        date = campaign["date"]
        index = LiveWorldStateIndex(tables=tables, roots=roots, player_slots=base.index.player_slots(),
                                    game_date=date, game_version=base.game_version)
        from dataclasses import replace
        digest = hashlib.sha256(f"{base.identity.sha256}:{date}:{system_id}".encode())
        for item, value in sorted(scratch._cache.items()):
            digest.update(f"{item}:{value.sha256}".encode())
        if system_id is None:
            for key in sorted(roots):
                digest.update(roots[key].encode())
        snap = LiveWorldSnapshot(
            identity=replace(base.identity, sha256=digest.hexdigest(), modified_ns=time.time_ns()),
            live_index=index, game_date=date, native_game_date=session["game_date"], game_version=base.game_version,
            paused=session["paused"], world_identity=base.world_identity, world_generation=base.world_generation,
            country_id=actor, player_country_id=base.player_country_id, galaxy_uuid=base.galaxy_uuid,
            ironman=base.ironman, domain_timestamps=base.domain_timestamps,
            telemetry=metrics.summary(1000 * (time.monotonic() - started)))
        snap.tables = tables
        if situations or country_roots is not None:
            domain = "situations" if situations else "market" if country_roots else "research"
            snap.domain_timestamps[domain] = {"status": "read", "game_date": date,
                "source": "running_game", "native_game_date": session["game_date"]}
        return snap

    def read_world(
        self,
        country_id: int | None = None,
        *,
        force_refresh: bool = False,
        refresh_foreign: bool = False,
        only: frozenset[str] | None = None,
    ) -> LiveWorldSnapshot:
        """Read the running game's world as `country_id` sees it.

        `only` names the domains to read now ("economy", "military", "diplomacy"): the empire's
        own objects in them are read from the game this instant, and every other domain stays as
        the last walk left it. Without it the whole world is walked.
        """
        with self._lock:
            t_start = time.perf_counter()
            if country_id is None:
                sess0 = self.client.session_identity(request_id=_rid("live-cid"))
                country_id = int(sess0["country_id"])
            catalog, sess, camp, token = self._ensure_catalog_and_grant(country_id)
            world_identity = int(sess["world_identity"])
            world_generation = int(sess.get("world_generation", 0))
            native_date = int(sess["game_date"])
            paused = bool(sess.get("paused"))
            game_date = str(camp.get("date") or "")
            game_version = self._game_version or "4.6.2"
            month_key = game_date[:7] if len(game_date) >= 7 else game_date
            month_changed = self._last_month_key.get(country_id, month_key) != month_key

            metrics = _ReadMetrics()
            previous = self._last.get(country_id) if only is not None else None
            if previous is None:
                only = None
            yards_only = only is not None and "shipyards" in only and not only.intersection({"military", "ships"})
            ships_only = yards_only or (only is not None and "ships" in only and "military" not in only)
            if ships_only:
                only = only | {"military"}
            now = force_refresh or only is not None
            domain_timestamps: dict[str, dict[str, Any]] = dict(previous.domain_timestamps) if previous else {}
            tables: dict[str, dict[int, str | None]] = {name: {} for name in LIVE_TABLE_NAMES}
            if previous:
                for name in CONSTRUCTION_TABLES:
                    tables[name] = dict(previous.tables[name])
                if ships_only:
                    for name in DOMAIN_TABLES["military"]:
                        tables[name] = dict(previous.tables[name])
                for domain, names in DOMAIN_TABLES.items():
                    if domain not in only:
                        tables.update({name: previous.tables[name] for name in names})
            queue_ids: set[int] = set()

            def walk(domain: str) -> bool:
                return only is None or domain in only

            recorded = 0
            def mark_domain(name: str, t0: float, fetched_before: int, slices_before: int) -> None:
                nonlocal recorded
                missing = metrics.missing[recorded:]
                recorded = len(metrics.missing)
                dom_slices = metrics.slice_elapsed_ms[slices_before:]
                domain_timestamps[name] = {
                    "source": "running_game",
                    "status": "partial" if missing else "read",
                    "unresolved": [{"type": kind, "id": ref} for kind, ref in missing],
                    "game_date": game_date,
                    "native_game_date": native_date,
                    "observed_at_utc": _now_utc_iso(),
                    "read_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "game_thread_max_slice_ms": round(max(dom_slices, default=0.0), 3),
                    "objects_fetched": metrics.objects_fetched - fetched_before,
                }

            # -----------------------------------------------------------------
            # 1. Country & Research (CCountry — target country ALWAYS fresh!)
            # -----------------------------------------------------------------
            t_dom = time.perf_counter()
            f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
            country_refs = self._enumerate(
                catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                native_type="CCountry",
                metrics=metrics,
                cache_same_date=True,
                force=force_refresh,
            )
            # Always read target country fresh (covers live stockpile/research/policies/diplomacy).
            own_country_map = self._fetch_objects(
                catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                requests=[("CCountry", country_id)],
                metrics=metrics,
                refresh=True,
                max_bytes_per_object=catalog.native_object_query_max_bytes,
            )
            own_country_block = own_country_map.get(("CCountry", country_id), "")
            if not own_country_block:
                raise NativeRuntimeError(f"Configured empire {country_id} not readable from live memory.")
            tables["country"][country_id] = own_country_block

            other_country_refs = [r for r in country_refs if r != country_id]
            from iag.stellaris.state.fleet_profiles import country_relation_profiles
            contacts = {ref for ref, relation in country_relation_profiles(own_country_block).items()
                        if relation["contact"] or relation["communications"]}
            # A first contact and a transfer can both occur within one month.
            # Refresh both sides for bilateral queries and countries in sensor range.
            sensor_ids = set(integer_list(own_country_block, "sensor_range_fleets"))
            visible_owners = set()
            unseen = sensor_ids - set(owned_fleet_ids(own_country_block))
            if unseen and walk("military") and not ships_only:
                for ref in other_country_refs:
                    cached = self._cache.get(("CCountry", ref))
                    if cached and unseen.intersection(fleets := owned_fleet_ids(cached.text)):
                        visible_owners.add(ref)
                        unseen.difference_update(fleets)
            foreign = contacts if walk("diplomacy") or walk("relations") else set()
            if walk("military") and not ships_only:
                foreign = foreign | (set(other_country_refs) if unseen else visible_owners)
            other_countries = self._fetch_objects(
                catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                requests=[("CCountry", r) for r in other_country_refs],
                metrics=metrics,
                refresh=force_refresh or refresh_foreign,
                refresh_refs=foreign,
                # Hidden countries are refreshed on contact or first sensor evidence.
                refresh_period_days=360 if only is None else None,
                max_bytes_per_object=catalog.native_object_query_max_bytes,
            )
            for ref in other_country_refs:
                if ("CCountry", ref) in other_countries:
                    tables["country"][ref] = other_countries[("CCountry", ref)]
            # A fleet may have transferred since its previous owner was read.
            # If that roster dropped the handle, resolve its new owner this turn.
            if walk("military") and visible_owners and not unseen:
                remaining = sensor_ids - set(owned_fleet_ids(own_country_block))
                for ref in foreign:
                    if block := tables["country"].get(ref):
                        remaining.difference_update(owned_fleet_ids(block))
                if remaining:
                    missing = self._fetch_objects(
                        catalog=catalog, country_id=country_id, world_identity=world_identity,
                        native_date=native_date, token=token, metrics=metrics,
                        requests=[("CCountry", ref) for ref in other_country_refs if ref not in foreign],
                        refresh=True, max_bytes_per_object=catalog.native_object_query_max_bytes)
                    tables["country"].update({ref: block for (_, ref), block in missing.items()})
            mark_domain("research", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 2. Full Galaxy Geometry (ALL CGalacticObject — unclipped!)
            # -----------------------------------------------------------------
            t_dom = time.perf_counter()
            f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
            fixed_in_system = {}
            if previous and not (walk("military") or (month_changed and walk("economy"))
                                 or force_refresh or refresh_foreign):
                tables["galactic_object"] = previous.tables["galactic_object"]
                known_systems = known_system_ids(
                    own_country_block, owner=country_id, systems=tables["galactic_object"]
                )
            else:
                system_refs = self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CGalacticObject",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                # Cold start reads all systems; warm reads serve cached systems and
                # refresh known/owned/border systems only on month tick or forced refresh.
                cached_systems = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CGalacticObject", r) for r in system_refs],
                    metrics=metrics,
                    refresh=force_refresh,
                    max_bytes_per_object=256 * 1024,
                )
                for ref in system_refs:
                    if ("CGalacticObject", ref) in cached_systems:
                        tables["galactic_object"][ref] = cached_systems[("CGalacticObject", ref)]

                known_systems = known_system_ids(
                    own_country_block, owner=country_id, systems=tables["galactic_object"]
                )
                if known_systems and (month_changed or refresh_foreign or walk("military")) and not force_refresh:
                    # Sensor changes and local claims must never await the map sweep.
                    local_planets = set(integer_list(own_country_block, "controlled_planets"))
                    local_systems = {sid for sid in known_systems
                                     if (blk := tables["galactic_object"].get(sid)) and (
                                         _scalar_ref(blk, "owner") == country_id or
                                         sensor_ids.intersection(integer_list(blk, "fleet_presence")) or
                                         local_planets.intersection(_all_refs(blk, "planet")))}
                    refreshed_known = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CGalacticObject", r) for r in sorted(known_systems)],
                        metrics=metrics,
                        refresh=refresh_foreign,
                        refresh_refs=local_systems,
                        refresh_period_days=30,
                        max_bytes_per_object=256 * 1024,
                    )
                    for ref in known_systems:
                        if ("CGalacticObject", ref) in refreshed_known:
                            block = refreshed_known[("CGalacticObject", ref)]
                            tables["galactic_object"][ref] = block
                            if ref in local_systems and walk("military") and not ships_only:
                                for fid in integer_list(block, "fleet_presence"):
                                    fixed_in_system[fid] = ref
                    known_systems = known_system_ids(
                        own_country_block, owner=country_id, systems=tables["galactic_object"]
                    )
                mark_domain("galaxy_map", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 3. Economy: Colonies, Planets, Districts, Zones, Slots, Buildings,
            #    PopGroups, PopJobs, Deposits, Construction Queues/Items
            # -----------------------------------------------------------------
            if walk("economy"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
                colony_refs = self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CColony",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                owned_colony_ids = set(_valid_ints(integer_list(own_country_block, "owned_planets")))
                # Refresh owned colonies when unpaused or date advanced; cache foreign colonies.
                own_col_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CColony", r) for r in sorted(owned_colony_ids)],
                    metrics=metrics,
                    refresh=now or (not paused),
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=256 * 1024,
                )
                other_colony_refs = [r for r in colony_refs if r not in owned_colony_ids]
                other_col_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CColony", r) for r in other_colony_refs],
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    refresh_period_days=30,
                    max_bytes_per_object=256 * 1024,
                )
                for ref in colony_refs:
                    blk = own_col_data.get(("CColony", ref)) or other_col_data.get(("CColony", ref))
                    if blk is not None:
                        tables["colony"][ref] = blk

                # Gather planets: owned colony planets + surveyed + known-system planets (cached).
                colony_planets = {}
                for cid, block in tables["colony"].items():
                    carrier = optional_section(block, "carrier") if block else None
                    if carrier and direct_bare_scalar(carrier, "type") == "planet":
                        colony_planets[cid] = _scalar_ref(carrier, "reference")
                owned_planet_ids = {pid for cid, pid in colony_planets.items() if cid in owned_colony_ids and pid is not None}
                colonized_planet_ids = set(_valid_ints(colony_planets.values()))

                from iag.stellaris.state.expansion_order_facts import country_surveyed_planet_ids
                surveyed_planet_ids = country_surveyed_planet_ids(own_country_block)
                known_system_planet_ids: set[int] = set()
                for sid in known_systems:
                    sblk = tables["galactic_object"].get(sid)
                    if sblk:
                        known_system_planet_ids.update(_all_refs(sblk, "planet"))

                new_surveys = surveyed_planet_ids - self._surveyed.get(country_id, set())
                own_planets_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CPlanet", r) for r in sorted(owned_planet_ids)],
                    metrics=metrics,
                    refresh=now or (not paused),
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=256 * 1024,
                )
                secondary_planet_ids = sorted(
                    (surveyed_planet_ids | known_system_planet_ids | colonized_planet_ids) - owned_planet_ids
                )
                active_anomalies = {ref for ref in surveyed_planet_ids
                                    if (cached := self._cache.get(("CPlanet", ref)))
                                    and "anomaly=" in cached.text}
                sec_planets_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CPlanet", r) for r in secondary_planet_ids],
                    refresh_refs=new_surveys | active_anomalies,
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    refresh_period_days=30,
                    max_bytes_per_object=256 * 1024,
                )
                for (kind, pid), blk in own_planets_data.items():
                    tables["planets"][pid] = blk
                for (kind, pid), blk in sec_planets_data.items():
                    tables["planets"][pid] = blk

                # Follow exact economy sub-object references from owned colonies & planets.
                district_ids: set[int] = set()
                pop_group_ids: set[int] = set()
                pop_job_ids: set[int] = set()
                building_ids: set[int] = set()
                own_deposit_ids: set[int] = set()
                other_deposit_ids: set[int] = set()

                for cid in owned_colony_ids:
                    cblk = tables["colony"].get(cid)
                    if not cblk:
                        continue
                    district_ids.update(_valid_ints(integer_list(cblk, "districts")))
                    pop_group_ids.update(_valid_ints(integer_list(cblk, "pop_groups")))
                    pop_job_ids.update(_valid_ints(integer_list(cblk, "pop_jobs")))
                    building_ids.update(_valid_ints(integer_list(cblk, "buildings")))
                    qid = _scalar_ref(cblk, "army_build_queue")
                    if qid is not None:
                        queue_ids.add(qid)

                for pid in owned_planet_ids:
                    pblk = tables["planets"].get(pid)
                    if not pblk:
                        continue
                    district_ids.update(_valid_ints(integer_list(pblk, "districts")))
                    building_ids.update(_valid_ints(integer_list(pblk, "buildings")))
                    own_deposit_ids.update(_valid_ints(integer_list(pblk, "deposits")))
                    for qkey in ("build_queue", "army_construction_queue", "army_queue"):
                        qid = _scalar_ref(pblk, qkey)
                        if qid is not None:
                            queue_ids.add(qid)

                for pid in surveyed_planet_ids | known_system_planet_ids:
                    if pid in owned_planet_ids:
                        continue
                    pblk = tables["planets"].get(pid)
                    if pblk:
                        other_deposit_ids.update(_valid_ints(integer_list(pblk, "deposits")))

                # Read districts -> zone_slots -> zones -> buildings + pop_groups + pop_jobs + deposits.
                if district_ids:
                    d_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CDistrict", r) for r in sorted(district_ids)],
                        metrics=metrics,
                        refresh=force_refresh,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    zone_slot_ids: set[int] = set()
                    zone_ids: set[int] = set()
                    for (_, did), dblk in d_data.items():
                        tables["districts"][did] = dblk
                        zone_slot_ids.update(_valid_ints(district_slot_objects(dblk)))
                        zone_ids.update(_valid_ints(object_reference_list(dblk, "zones")))

                    if zone_slot_ids:
                        zs_data = self._fetch_objects(
                            catalog=catalog,
                            country_id=country_id,
                            world_identity=world_identity,
                            native_date=native_date,
                            token=token,
                            requests=[("CDistrictZoneSlot", r) for r in sorted(zone_slot_ids)],
                            metrics=metrics,
                            refresh=force_refresh,
                            refresh_if_older_than_date=native_date,
                            max_bytes_per_object=32 * 1024,
                        )
                        for (_, zsid), zsblk in zs_data.items():
                            tables["zone_slots"][zsid] = zsblk
                            zid = _scalar_ref(zsblk, "zone")
                            if zid is not None:
                                zone_ids.add(zid)

                    if zone_ids:
                        z_data = self._fetch_objects(
                            catalog=catalog,
                            country_id=country_id,
                            world_identity=world_identity,
                            native_date=native_date,
                            token=token,
                            requests=[("CZone", r) for r in sorted(zone_ids)],
                            metrics=metrics,
                            refresh=force_refresh,
                            refresh_if_older_than_date=native_date,
                            max_bytes_per_object=32 * 1024,
                        )
                        for (_, zid), zblk in z_data.items():
                            tables["zones"][zid] = zblk
                            building_ids.update(_valid_ints(integer_list(zblk, "buildings")))

                # Batch-fetch owned buildings, pop_groups, pop_jobs, owned deposits together (always fresh on date change).
                econ_batch: list[tuple[str, int]] = (
                    [("CBuilding", r) for r in sorted(building_ids)]
                    + [("CPopGroup", r) for r in sorted(pop_group_ids)]
                    + [("CPopJob", r) for r in sorted(pop_job_ids)]
                    + [("CDeposit", r) for r in sorted(own_deposit_ids)]
                )
                if econ_batch:
                    eb_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=econ_batch,
                        metrics=metrics,
                        refresh=force_refresh,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (kind, ref), blk in eb_data.items():
                        tables[NATIVE_TO_TABLE[kind]][ref] = blk

                revealed = {ref for pid in new_surveys | active_anomalies
                            for ref in integer_list(tables["planets"].get(pid) or "", "deposits")}
                other_dep_list = sorted(other_deposit_ids - own_deposit_ids)
                if other_dep_list:
                    od_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CDeposit", r) for r in other_dep_list],
                        metrics=metrics,
                        refresh=force_refresh or refresh_foreign,
                        refresh_refs=revealed,
                        refresh_period_days=30,
                        max_bytes_per_object=32 * 1024,
                    )
                    for (_, ref), blk in od_data.items():
                        tables["deposit"][ref] = blk

                self._surveyed[country_id] = set(surveyed_planet_ids).intersection(tables["planets"])
                mark_domain("economy", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 4. Military: Starbases, Fleets, Ships, Designs, Templates,
            #    Armies, Construction Queues & Items
            # -----------------------------------------------------------------
            if walk("own_fleets") and not walk("military"):
                # A stance or order receipt needs the actor's current roster and
                # fleet records. No designs, shipyard queues or foreign sensors.
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
                ids = sorted(_valid_ints(owned_fleet_ids(own_country_block)))
                fleets = self._fetch_objects(
                    catalog=catalog, country_id=country_id, world_identity=world_identity,
                    native_date=native_date, token=token, requests=[("CFleet", ref) for ref in ids],
                    metrics=metrics, refresh=True, max_bytes_per_object=256 * 1024)
                tables["fleet"] = dict(tables["fleet"])
                for ref in ids:
                    tables["fleet"][ref] = fleets.get(("CFleet", ref))
                mark_domain("own_fleets", t_dom, f_before, s_before)
            colony_queues = queue_ids.copy()
            if walk("military"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)

                # Follow the map's references. Walking every hidden base here also
                # pulls its ship, fleet, queues and designs into every empire's read.
                owned_starbase_ids: set[int] = set()
                for sid in known_systems:
                    sblk = tables["galactic_object"].get(sid)
                    if sblk:
                        owned_starbase_ids.update(_valid_ints(integer_list(sblk, "starbases")))
                        sb = _scalar_ref(sblk, "starbase")
                        if sb is not None:
                            owned_starbase_ids.add(sb)

                # Starbases and owned fleets are independent roots of a shipyard
                # observation. Fetch both on the same main-thread visit.
                own_fleet_ids = set(_valid_ints(owned_fleet_ids(own_country_block)))
                roots = [("CStarbase", r) for r in sorted(owned_starbase_ids)]
                if ships_only:
                    roots.extend(("CFleet", r) for r in sorted(own_fleet_ids))
                    tables["starbase"].clear()
                    for ref in own_fleet_ids:
                        tables["fleet"].pop(ref, None)
                sb_fresh = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=roots,
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    refresh_refs={("CFleet", ref) for ref in own_fleet_ids} |
                                 {ref for ref in owned_starbase_ids
                                  if (cached := self._cache.get(("CStarbase", ref)))
                                  and (ship := self._cache.get(("CShip", _scalar_ref(cached.text, "station"))))
                                  and _scalar_ref(ship.text, "fleet") in own_fleet_ids},
                    refresh_period_days=30,
                    max_bytes_per_object=(256 if ships_only else 64) * 1024,
                )
                station_ship_ids: set[int] = set()
                known_stations: set[int] = set()
                starbase_queues_by_station: dict[int, list[int]] = {}
                design_ids: set[int] = set()
                for ref in sorted(owned_starbase_ids):
                    blk = sb_fresh.get(("CStarbase", ref))
                    if blk is not None:
                        tables["starbase"][ref] = blk
                        design_ids.update(_valid_ints(int(m) for m in _DESIGN_FIELD_RE.findall(blk)))
                        st_ship = _scalar_ref(blk, "station")
                        if st_ship is not None:
                            station_ship_ids.add(st_ship)
                            if ref in owned_starbase_ids:
                                known_stations.add(st_ship)
                            sb_qs = [
                                qid
                                for qkey in ("build_queue", "shipyard_build_queue")
                                if (qid := _scalar_ref(blk, qkey)) is not None
                            ]
                            if sb_qs:
                                starbase_queues_by_station[st_ship] = sb_qs

                # Fleets: own fleets always fresh when unpaused; visible fleets refreshed on date change.
                visible_fleet_ids = set()
                if not ships_only:
                    visible_fleet_ids.update(_valid_ints(integer_list(own_country_block, "sensor_range_fleets")))
                    for sid in known_systems:
                        sblk = tables["galactic_object"].get(sid)
                        if sblk:
                            visible_fleet_ids.update(_valid_ints(integer_list(sblk, "fleet_presence")))
                own_fleet_data = ({k: v for k, v in sb_fresh.items() if k[0] == "CFleet"}
                                  if ships_only else self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CFleet", r) for r in sorted(own_fleet_ids)],
                    metrics=metrics,
                    refresh=now or (not paused),
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=256 * 1024,
                ))
                other_visible_fleets = sorted(visible_fleet_ids - own_fleet_ids)
                # The fresh sensor list, owner roster and current system must all
                # still contain the full reference. A missing link forces a new read.
                roster = {fid for ref in foreign if (block := tables["country"].get(ref))
                          for fid in owned_fleet_ids(block)}
                stationary = {fid for fid in sensor_ids.intersection(fixed_in_system, roster)
                              if (cached := self._cache.get(("CFleet", fid)))
                              and _fixed_sensor_origin(cached.text) == fixed_in_system[fid]}
                vis_fleet_data = self._fetch_objects(
                    catalog=catalog, country_id=country_id, world_identity=world_identity,
                    native_date=native_date, token=token, metrics=metrics,
                    requests=[("CFleet", r) for r in other_visible_fleets],
                    refresh=force_refresh or refresh_foreign,
                    refresh_refs=sensor_ids - stationary,
                    refresh_period_days=30,
                    max_bytes_per_object=256 * 1024,
                )
                for (_, fid), fblk in (*own_fleet_data.items(), *vis_fleet_data.items()):
                    tables["fleet"][fid] = fblk

                # Sensors report a foreign fleet's location, class and power
                # directly. Only owned hulls and station ownership need CShip.
                own_ship_ids: set[int] = set()
                for fid in own_fleet_ids:
                    fblk = tables["fleet"].get(fid)
                    if fblk:
                        own_ship_ids.update(_valid_ints(integer_list(fblk, "ships")))
                ship_fresh = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CShip", r) for r in sorted(own_ship_ids)],
                    metrics=metrics,
                    refresh=now,
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=128 * 1024,
                )
                other_ship_ids = sorted(station_ship_ids - own_ship_ids)
                ship_other = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CShip", r) for r in other_ship_ids],
                    refresh_refs={r for (_, fid), blk in vis_fleet_data.items() if fid in sensor_ids
                                  for r in integer_list(blk, "ships")},
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    refresh_period_days=30,
                    max_bytes_per_object=128 * 1024,
                )
                # Also catch station fleet IDs & starbase queues referenced by starbase station ships!
                extra_station_fleets: set[int] = set()
                known_station_fleets: set[int] = set()
                for (_, shid), shblk in (*ship_fresh.items(), *ship_other.items()):
                    tables["ships"][shid] = shblk
                    designs, sfid = _ship_links(shblk)
                    design_ids.update(designs)
                    if sfid is not None:
                        if sfid not in tables["fleet"]:
                            extra_station_fleets.add(sfid)
                            if shid in known_stations:
                                known_station_fleets.add(sfid)
                        if sfid in own_fleet_ids and shid in starbase_queues_by_station:
                            queue_ids.update(starbase_queues_by_station[shid])

                if extra_station_fleets:
                    sf_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CFleet", r) for r in sorted(extra_station_fleets)],
                        metrics=metrics,
                        refresh=force_refresh or refresh_foreign,
                        refresh_refs=known_station_fleets & sensor_ids,
                        refresh_period_days=30,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (_, fid), fblk in sf_data.items():
                        tables["fleet"][fid] = fblk

                # Fleet templates referenced by own country (and owned fleets).
                template_ids: set[int] = set(
                    _valid_ints(int(m) for m in _TEMPLATE_REF_RE.findall(own_country_block))
                )
                template_ids.update(_valid_ints(integer_list(own_country_block, "fleet_template")))
                if template_ids:
                    ft_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CFleetTemplate", r) for r in sorted(template_ids)],
                        metrics=metrics,
                        refresh=now,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, tid), tblk in ft_data.items():
                        tables["fleet_template"][tid] = tblk
                        design_ids.update(_valid_ints(int(m) for m in _DESIGN_FIELD_RE.findall(tblk)))

                # Ship designs from country catalog, ships and templates.
                design_ids.update(_valid_ints(integer_list(own_country_block, "ship_design")))
                design_ids.update(_valid_ints(integer_list(own_country_block, "designs")))
                design_ids.update(_valid_ints(integer_list(own_country_block, "custom_designs")))
                if design_ids:
                    sd_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CShipDesign", r) for r in sorted(design_ids)],
                        refresh_period_days=30,
                        metrics=metrics,
                        refresh=force_refresh,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (_, did), dblk in sd_data.items():
                        tables["ship_design"][did] = dblk

                # Shipyard and civilian orders don't need to enumerate every garrison.
                # Preserve the previous military timestamp until a full military read.
                if ships_only:
                    tables["army"] = previous.tables["army"]
                army_refs = () if ships_only else self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CArmy",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                if army_refs:
                    own_armies = {ref for ref in army_refs
                                  if (prior := self._cache.get(("CArmy", ref)))
                                  and _scalar_ref(prior.text, "owner") == country_id}
                    own_armies.update(_valid_ints(integer_list(own_country_block, "owned_armies")))
                    army_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CArmy", r) for r in army_refs],
                        metrics=metrics,
                        refresh=force_refresh or refresh_foreign,
                        refresh_refs=own_armies,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, aid), ablk in army_data.items():
                        tables["army"][aid] = ablk
                        # Ensure transport fleet is also present if army is embarked on own fleet.
                        afid = _scalar_ref(ablk, "fleet")
                        if afid is not None and afid not in tables["fleet"] and _scalar_ref(ablk, "owner") == country_id:
                            extra = self._fetch_objects(
                                catalog=catalog,
                                country_id=country_id,
                                world_identity=world_identity,
                                native_date=native_date,
                                token=token,
                                requests=[("CFleet", afid)],
                                metrics=metrics,
                                refresh=True,
                                max_bytes_per_object=128 * 1024,
                            )
                            if ("CFleet", afid) in extra:
                                tables["fleet"][afid] = extra[("CFleet", afid)]

                # A shipyard quote uses the bases, not the galaxy's map markers.
                map_requests = []
                for kind in (() if yards_only else ("CMegaStructure", "CBypass")):
                    refs = self._enumerate(
                        catalog=catalog, country_id=country_id, world_identity=world_identity,
                        native_date=native_date, token=token, native_type=kind, metrics=metrics,
                        cache_same_date=True, force=force_refresh,
                    )
                    map_requests.extend((kind, ref) for ref in refs)
                if map_requests:
                    map_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=map_requests,
                        metrics=metrics,
                        refresh=force_refresh,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (kind, mid), mblk in map_data.items():
                        tables[NATIVE_TO_TABLE[kind]][mid] = mblk
                        if kind == "CMegaStructure" and _scalar_ref(mblk, "owner") == country_id:
                            mq = _scalar_ref(mblk, "build_queue")
                            if mq is not None:
                                queue_ids.add(mq)

                if not ships_only:
                    domain_timestamps.pop("ships", None)
                if not yards_only:
                    domain_timestamps.pop("shipyards", None)
                mark_domain("shipyards" if yards_only else "ships" if ships_only else "military",
                            t_dom, f_before, s_before)

            # Construction queues & items of the domains just walked. An item its queue no longer
            # lists is gone.
            item_queues = {}
            for qid in queue_ids:
                for iid in _valid_ints(integer_list(tables["construction_queues"].get(qid) or "", "items")):
                    tables["construction_items"].pop(iid, None)
                tables["construction_queues"].pop(qid, None)
            item_ids: set[int] = set()
            if queue_ids:
                q_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CConstructionQueue", r) for r in sorted(queue_ids)],
                    metrics=metrics,
                    refresh=now or (not paused),
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=64 * 1024,
                )
                for (_, qid), qblk in q_data.items():
                    tables["construction_queues"][qid] = qblk
                    for item in _valid_ints(integer_list(qblk, "items")):
                        item_queues[item] = qid
                        item_ids.add(item)
            if item_ids:
                qi_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CConstructionQueueItem", r) for r in sorted(item_ids)],
                    metrics=metrics,
                    refresh=now or (not paused),
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=64 * 1024,
                )
                for (_, iid), iblk in qi_data.items():
                    tables["construction_items"][iid] = iblk
            # Queue reads follow both owner walks. Attribute gaps to their source,
            # never to the next domain (usually diplomacy).
            for kind, ref in metrics.missing[recorded:]:
                qid = ref if kind == "CConstructionQueue" else item_queues[ref]
                domain = ("economy" if qid in colony_queues else
                          "shipyards" if yards_only else "ships" if ships_only else "military")
                stamp = domain_timestamps[domain]
                stamp["status"] = "partial"
                stamp["unresolved"].append({"type": kind, "id": ref})
            recorded = len(metrics.missing)

            # -----------------------------------------------------------------
            # 5. Governance, Leaders, Species, Diplomacy (Wars, Federations,
            #    Truces, Agreements, Resolutions, Ideologies, World Roots)
            # -----------------------------------------------------------------
            if walk("leaders") and not walk("diplomacy"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
                tables["leaders"] = dict(previous.tables["leaders"])
                refs = _valid_ints(integer_list(own_country_block, "owned_leaders"))
                leaders = self._fetch_objects(
                    catalog=catalog, country_id=country_id, world_identity=world_identity,
                    native_date=native_date, token=token, requests=[("CLeader", r) for r in refs],
                    metrics=metrics, refresh=True, max_bytes_per_object=64 * 1024)
                for ref in refs:
                    tables["leaders"][ref] = leaders.get(("CLeader", ref))
                mark_domain("leaders", t_dom, f_before, s_before)

            if walk("diplomacy"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)

                # Leaders owned by this country and its recruitment pool.
                leader_refs = self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CLeader",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                if leader_refs:
                    own_leader_ids = set(_valid_ints(integer_list(own_country_block, "owned_leaders")))
                    ruler_id = _scalar_ref(own_country_block, "ruler")
                    if ruler_id is not None:
                        own_leader_ids.add(ruler_id)
                    # Refresh transfers in both directions, and known foreign rulers.
                    for ref in contacts:
                        ruler = _scalar_ref(tables["country"].get(ref) or "", "ruler")
                        if ruler is not None:
                            own_leader_ids.add(ruler)
                    own_leader_ids.update(r for r in leader_refs
                                          if (prior := self._cache.get(("CLeader", r)))
                                          and _scalar_ref(prior.text, "country") == country_id)
                    lead_reqs_own = [("CLeader", r) for r in leader_refs if r in own_leader_ids]
                    lead_reqs_other = [("CLeader", r) for r in leader_refs if r not in own_leader_ids]
                    lo_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=lead_reqs_own,
                        metrics=metrics,
                        refresh=now,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    lother_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=lead_reqs_other,
                        metrics=metrics,
                        refresh=force_refresh or refresh_foreign,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, lid), lblk in (*lo_data.items(), *lother_data.items()):
                        tables["leaders"][lid] = lblk

                # Species references are enumerated independently of the monthly refresh.
                species_refs = self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CSpecies",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                if species_refs:
                    sp_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CSpecies", r) for r in species_refs],
                        metrics=metrics,
                        refresh=force_refresh or refresh_foreign,
                        refresh_period_days=30,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, spid), spblk in sp_data.items():
                        tables["species_db"][spid] = spblk

            scoped_types = {"first_contacts": "CFirstContact", "situations": "CSituation"}
            if walk("diplomacy") or any(walk(domain) for domain in scoped_types):
                types = SMALL_ENUM_TYPES
                if not walk("diplomacy"):
                    t_dom = time.perf_counter()
                    f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
                    types = [kind for domain, kind in scoped_types.items() if walk(domain)]
                    for kind in types:
                        tables[NATIVE_TO_TABLE[kind]] = {}
                small_reqs: list[tuple[str, int]] = []
                for ntype in types:
                    if ntype in {"CMegaStructure", "CBypass"}:
                        continue  # Already fetched above.
                    refs = self._enumerate(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        native_type=ntype,
                        metrics=metrics,
                        cache_same_date=True,
                        force=force_refresh,
                    )
                    for ref in refs:
                        small_reqs.append((ntype, ref))
                if small_reqs:
                    scoped = {"CSpyNetwork": "owner", "CPatronRelation": "owner",
                              "CFirstContact": "owner", "CCouncilPosition": "country"}
                    active = {(kind, ref) for kind, ref in small_reqs if kind not in scoped
                              or not (cached := self._cache.get((kind, ref)))
                              or _scalar_ref(cached.text, scoped[kind]) == country_id}
                    sm_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=small_reqs,
                        metrics=metrics, refresh_refs=active,
                        refresh=force_refresh or refresh_foreign,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (kind, ref), blk in sm_data.items():
                        tables[NATIVE_TO_TABLE[kind]][ref] = blk

                if walk("situations") and not walk("economy"):
                    targets = _situation_planets(tables["situations"], country_id)
                    planets = self._fetch_objects(catalog=catalog, country_id=country_id,
                        world_identity=world_identity, native_date=native_date, token=token, metrics=metrics,
                        requests=[("CPlanet", pid) for pid in targets], refresh=True)
                    tables["planets"] = dict(tables["planets"])
                    for pid in targets:
                        tables["planets"][pid] = planets.get(("CPlanet", pid))
                if walk("diplomacy"):
                    for domain in scoped_types:
                        domain_timestamps.pop(domain, None)
                    mark_domain("diplomacy", t_dom, f_before, s_before)
                else:
                    mark_domain("situations" if walk("situations") else "first_contacts", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 6. World Roots & Open Player Events
            # -----------------------------------------------------------------
            t_dom = time.perf_counter()
            f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
            sections = None
            if previous and not (force_refresh or refresh_foreign or walk("events")):
                sections = set()
                if walk("economy") or walk("market"):
                    sections.add("market")
                if walk("economy"):
                    sections.add("slave_market_manager")
                if walk("diplomacy"):
                    sections.add("galactic_community")
            roots = self._fetch_world_roots(
                sections=sections, catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                metrics=metrics,
                force=force_refresh,
            )
            if sections is None:
                mark_domain("events", t_dom, f_before, s_before)
            else:
                roots = {**previous.index._roots, **roots}
                if metrics.missing[recorded:]:
                    mark_domain("world_roots", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 7. Assemble LiveWorldStateIndex & LiveWorldSnapshot
            # -----------------------------------------------------------------
            self._revision += 1
            player_slots = self._player_slots(camp.get("player_country_id"))
            live_index = LiveWorldStateIndex(
                tables=tables,
                roots=roots,
                player_slots=player_slots,
                game_date=game_date,
                game_version=game_version,
            )
            wall_ms = (time.perf_counter() - t_start) * 1000.0
            telemetry = metrics.summary(wall_ms)
            telemetry["sensor_count"] = len(sensor_ids)
            telemetry["fixed_contacts"] = len(stationary) if walk("military") else 0
            snap_digest = hashlib.sha256(
                f"live:{world_identity}:{world_generation}:{native_date}:{country_id}:{self._revision}".encode("ascii")
            ).hexdigest()
            identity = SnapshotIdentity(
                path=Path(f"live://running_game/{world_identity}/{native_date}/{self._revision}"),
                size=metrics.bytes_fetched,
                modified_ns=time.time_ns(),
                sha256=snap_digest,
                campaign_id=self.session_id,
                revision=self._revision,
            )
            galaxy_txt = roots.get("galaxy", "")
            willpower_recorded = (
                "ideologies_enabled=yes" in galaxy_txt
                or "standard_ideology_module" in own_country_block
                or bool(tables.get("ideologies"))
            )
            snapshot = LiveWorldSnapshot(
                identity=identity,
                live_index=live_index,
                game_date=game_date,
                native_game_date=native_date,
                game_version=game_version,
                paused=paused,
                world_identity=world_identity,
                world_generation=world_generation,
                country_id=country_id,
                player_country_id=camp.get("player_country_id"),
                galaxy_uuid=camp.get("galaxy_uuid"),
                ironman=bool(camp.get("ironman")),
                domain_timestamps=domain_timestamps,
                telemetry=telemetry,
                willpower_recorded=willpower_recorded,
            )
            snapshot.country_refs = frozenset(country_refs)
            snapshot.tables = tables
            history = self._shipyards.get(country_id)
            if walk("military"):
                from iag.stellaris.state.shipyard_history import observe_shipyards
                history = observe_shipyards(live_index, country_id, game_date, own_ship_ids, history)
                self._shipyards[country_id] = history
            snapshot.shipyard_departures = history.departures if history else ()
            if previous:  # the costly projection of a domain not read now is still the one made for it
                kept = {kind for domain, kind in DOMAIN_PROJECTION.items() if domain not in only}
                snapshot._values.update({key: made for key, made in previous._values.items()
                                         if key[0] in kept and made.done()})
            if walk("economy") or walk("military"):
                self._last_month_key[country_id] = month_key
            self._last[country_id] = snapshot
            return snapshot
