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
from iag.stellaris.state.fleet_profiles import known_system_ids, optional_section, owned_fleet_ids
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
    by `slice_budget_us` (default 4000 us = 4 ms) and caches semi-static
    objects (galaxy systems, species, designs, surveyed planets, foreign
    entities) across reads while refreshing owned/dynamic objects as the
    in-game date or tick advances.
    """

    def __init__(
        self,
        client: NativeRuntimeClient | str | Path,
        *,
        session_id: str | None = None,
        slice_budget_us: int = 4000,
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
        self._root_cache: dict[str, tuple[str, int, float]] = {}
        self._enum_cache: dict[str, tuple[tuple[int, ...], int, float]] = {}
        self._revision = 0
        self._last: dict[int, LiveWorldSnapshot] = {}  # the last walk for each empire
        self._last_month_key: dict[int, str] = {}

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()
            self._root_cache.clear()
            self._enum_cache.clear()
            self._last.clear()
            self._last_month_key.clear()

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
        refresh_refs: Iterable[int] = (),
        refresh_if_older_than_date: int | None = None,
        max_bytes_per_object: int = 512 * 1024,
    ) -> dict[tuple[str, int], str]:
        """Fetch objects in short game-thread slices; serve cached hits locally."""
        supported = set(catalog.native_object_query_types)
        results: dict[tuple[str, int], str] = {}
        to_fetch: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        for kind, ref in requests:
            if kind not in supported or ref < 0 or ref >= INVALID_REF:
                continue
            key = (kind, ref)
            if key in seen:
                continue
            seen.add(key)
            cached = self._cache.get(key)
            if cached is not None and not refresh and ref not in refresh_refs:
                if refresh_if_older_than_date is None or cached.native_date >= refresh_if_older_than_date:
                    results[key] = cached.text
                    metrics.objects_from_cache += 1
                    continue
            to_fetch.append(key)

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
            while cursor < len(chunk):
                pending = tuple(chunk[cursor:])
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
                except NativeRuntimeError:
                    # Isolate a stale/deleted reference in this slice without failing the read.
                    if len(pending) == 1:
                        self._cache.pop(pending[0], None)
                        metrics.missing.append(pending[0])
                        cursor += 1
                        continue
                    # Split pending chunk in half and fetch individually on failure.
                    for item in pending:
                        try:
                            one = self.client.inspect_native_object(
                                request_id=_rid("live-one"),
                                country_id=country_id,
                                catalog=catalog,
                                expected_world=world_identity,
                                expected_date=native_date,
                                token=token,
                                native_type=item[0],
                                reference=item[1],
                                operation="serialize",
                                max_bytes=effective_max,
                                output_mode="text",
                                frozen=False,
                                authorization="read_only",
                                response_budget=catalog.native_object_response_budget,
                                time_budget_us=slice_budget,
                            )
                            metrics.slice_elapsed_ms.append(one.elapsed_ns / 1e6)
                            if not getattr(one, "resolved", True):
                                self._cache.pop(item, None)
                                metrics.missing.append(item)
                                continue
                            text = self._store_object(one, native_date, metrics)
                            results[item] = text
                        except NativeRuntimeError:
                            self._cache.pop(item, None)
                            metrics.missing.append(item)
                    break

                metrics.slice_elapsed_ms.append(batch.elapsed_ns / 1e6)
                for obj in batch.objects:
                    key = (obj.native_type, int(obj.reference))
                    if not getattr(obj, "resolved", True):
                        self._cache.pop(key, None)
                        metrics.missing.append(key)
                        continue
                    text = self._store_object(obj, batch.game_date, metrics)
                    results[key] = text

                if batch.next_index is None:
                    break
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
    ) -> dict[str, str]:
        roots: dict[str, str] = {}
        available = set(catalog.native_world_root_query_types)
        slice_budget = min(self.slice_budget_us, catalog.native_object_time_budget_us)
        to_fetch: list[str] = []
        for root_type, section_name in WORLD_ROOT_TO_SECTION.items():
            if root_type not in available:
                continue
            cached = self._root_cache.get(root_type)
            # CGalaxyConfig is static for a campaign; refresh others on date change or force.
            if cached is not None and not force and not root_type.startswith("COpenPlayer"):
                if root_type == "CGalaxyConfig" or cached[1] == native_date:
                    roots[section_name] = cached[0]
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
                self._root_cache[root_type] = (text, obj.game_date_after, time.monotonic())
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
            now = force_refresh or only is not None
            domain_timestamps: dict[str, dict[str, Any]] = dict(previous.domain_timestamps) if previous else {}
            tables: dict[str, dict[int, str | None]] = {name: {} for name in LIVE_TABLE_NAMES}
            if previous:
                for name in CONSTRUCTION_TABLES:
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
            other_countries = self._fetch_objects(
                catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                requests=[("CCountry", r) for r in other_country_refs],
                metrics=metrics,
                refresh=force_refresh or refresh_foreign,
                max_bytes_per_object=catalog.native_object_query_max_bytes,
            )
            for ref in other_country_refs:
                if ("CCountry", ref) in other_countries:
                    tables["country"][ref] = other_countries[("CCountry", ref)]
            mark_domain("research", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 2. Full Galaxy Geometry (ALL CGalacticObject — unclipped!)
            # -----------------------------------------------------------------
            t_dom = time.perf_counter()
            f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
            if previous and not (month_changed or force_refresh or refresh_foreign):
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
                if known_systems and (month_changed or refresh_foreign) and not force_refresh:
                    refreshed_known = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CGalacticObject", r) for r in sorted(known_systems)],
                        metrics=metrics,
                        refresh=False,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=256 * 1024,
                    )
                    for ref in known_systems:
                        if ("CGalacticObject", ref) in refreshed_known:
                            tables["galactic_object"][ref] = refreshed_known[("CGalacticObject", ref)]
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
                    max_bytes_per_object=256 * 1024,
                )
                for ref in colony_refs:
                    blk = own_col_data.get(("CColony", ref)) or other_col_data.get(("CColony", ref))
                    if blk is not None:
                        tables["colony"][ref] = blk

                # Gather planets: owned colony planets + surveyed + known-system planets (cached).
                colony_planets = {cid: _scalar_ref(optional_section(block, "carrier"), "reference")
                                  for cid, block in tables["colony"].items() if block}
                owned_planet_ids = {pid for cid, pid in colony_planets.items() if cid in owned_colony_ids and pid is not None}
                colonized_planet_ids = set(_valid_ints(colony_planets.values()))

                from iag.stellaris.state.expansion_order_facts import country_surveyed_planet_ids
                surveyed_planet_ids = country_surveyed_planet_ids(own_country_block)
                known_system_planet_ids: set[int] = set()
                for sid in known_systems:
                    sblk = tables["galactic_object"].get(sid)
                    if sblk:
                        known_system_planet_ids.update(_all_refs(sblk, "planet"))

                # Refresh owned planets when unpaused or date advanced; cache secondary planets.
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
                sec_planets_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CPlanet", r) for r in secondary_planet_ids],
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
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

                # Surveyed/known deposits are cached once fetched.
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
                        refresh=force_refresh,
                        max_bytes_per_object=32 * 1024,
                    )
                    for (_, ref), blk in od_data.items():
                        tables["deposit"][ref] = blk

                mark_domain("economy", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 4. Military: Starbases, Fleets, Ships, Designs, Templates,
            #    Armies, Construction Queues & Items
            # -----------------------------------------------------------------
            if walk("military"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)

                starbase_refs = self._enumerate(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    native_type="CStarbase",
                    metrics=metrics,
                    cache_same_date=True,
                    force=force_refresh,
                )
                owned_starbase_ids: set[int] = set()
                for sid in known_systems:
                    sblk = tables["galactic_object"].get(sid)
                    if sblk:
                        owned_starbase_ids.update(_valid_ints(integer_list(sblk, "starbases")))
                        sb = _scalar_ref(sblk, "starbase")
                        if sb is not None:
                            owned_starbase_ids.add(sb)

                sb_fresh = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CStarbase", r) for r in sorted(owned_starbase_ids)],
                    metrics=metrics,
                    refresh=now or month_changed,
                    max_bytes_per_object=64 * 1024,
                )
                other_sb_refs = [r for r in starbase_refs if r not in owned_starbase_ids]
                sb_cached = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CStarbase", r) for r in other_sb_refs],
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    max_bytes_per_object=64 * 1024,
                )
                station_ship_ids: set[int] = set()
                known_stations: set[int] = set()
                starbase_queues_by_station: dict[int, list[int]] = {}
                design_ids: set[int] = set()
                for ref in starbase_refs:
                    blk = sb_fresh.get(("CStarbase", ref)) or sb_cached.get(("CStarbase", ref))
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
                own_fleet_ids = set(_valid_ints(owned_fleet_ids(own_country_block)))
                visible_fleet_ids: set[int] = set()
                for sid in known_systems:
                    sblk = tables["galactic_object"].get(sid)
                    if sblk:
                        visible_fleet_ids.update(_valid_ints(integer_list(sblk, "fleet_presence")))
                own_fleet_data = self._fetch_objects(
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
                )
                other_visible_fleets = sorted(visible_fleet_ids - own_fleet_ids)
                # Refresh actively moving visible fleets when unpaused so live fleet tracking stays current.
                active_vis_fleets: list[int] = []
                static_vis_fleets: list[int] = []
                for fid in other_visible_fleets:
                    cached_f = self._cache.get(("CFleet", fid))
                    if cached_f is not None and (
                        "state=move_idle" not in cached_f.text
                        or "movement_manager=" in cached_f.text and "target=" in cached_f.text
                    ):
                        active_vis_fleets.append(fid)
                    else:
                        static_vis_fleets.append(fid)
                vis_fleet_data = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CFleet", r) for r in static_vis_fleets],
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    max_bytes_per_object=256 * 1024,
                )
                if active_vis_fleets:
                    active_vis_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CFleet", r) for r in active_vis_fleets],
                        metrics=metrics,
                        refresh=force_refresh or (not paused),
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=256 * 1024,
                    )
                    vis_fleet_data.update(active_vis_data)
                ship_ids: set[int] = set(station_ship_ids)
                for (_, fid), fblk in (*own_fleet_data.items(), *vis_fleet_data.items()):
                    tables["fleet"][fid] = fblk
                    ship_ids.update(_valid_ints(integer_list(fblk, "ships")))

                # Read ships for all fetched fleets and starbases.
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
                    refresh=force_refresh,
                    refresh_if_older_than_date=native_date,
                    max_bytes_per_object=128 * 1024,
                )
                other_ship_ids = sorted(ship_ids - own_ship_ids)
                ship_other = self._fetch_objects(
                    catalog=catalog,
                    country_id=country_id,
                    world_identity=world_identity,
                    native_date=native_date,
                    token=token,
                    requests=[("CShip", r) for r in other_ship_ids],
                    metrics=metrics,
                    refresh=force_refresh or refresh_foreign,
                    max_bytes_per_object=128 * 1024,
                )
                # Also catch station fleet IDs & starbase queues referenced by starbase station ships!
                extra_station_fleets: set[int] = set()
                known_station_fleets: set[int] = set()
                for (_, shid), shblk in (*ship_fresh.items(), *ship_other.items()):
                    tables["ships"][shid] = shblk
                    design_ids.update(_valid_ints(int(m) for m in _SHIP_DESIGN_BLOCK_RE.findall(shblk)))
                    design_ids.update(_valid_ints(int(m) for m in _DESIGN_FIELD_RE.findall(shblk)))
                    sfid = _scalar_ref(shblk, "fleet")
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
                        refresh=force_refresh or refresh_foreign or month_changed,
                        refresh_refs=known_station_fleets if now else (),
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
                        refresh=force_refresh,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, tid), tblk in ft_data.items():
                        tables["fleet_template"][tid] = tblk
                        design_ids.update(_valid_ints(int(m) for m in _DESIGN_FIELD_RE.findall(tblk)))

                # Ship designs from country catalog + ships + templates (cached once fetched).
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
                        metrics=metrics,
                        refresh=force_refresh,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (_, did), dblk in sd_data.items():
                        tables["ship_design"][did] = dblk

                # Armies (enumerate — usually small; refresh fresh on date change).
                army_refs = self._enumerate(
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
                    # Civilian ship orders need our forces. A military read also refreshes
                    # foreign garrisons. New references always go to the game.
                    civilian = only == {"economy", "military"} and not (month_changed or force_refresh or refresh_foreign)
                    own_armies = set()
                    if civilian:
                        for ref in army_refs:
                            prior = self._cache.get(("CArmy", ref))
                            if prior and _scalar_ref(prior.text, "owner") in (None, country_id):
                                own_armies.add(ref)
                    army_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=[("CArmy", r) for r in army_refs],
                        metrics=metrics,
                        refresh=(now or month_changed or refresh_foreign) and not civilian,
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

                # Map markers must also be present on military-only reads.
                map_requests = []
                for kind in ("CMegaStructure", "CBypass"):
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

                mark_domain("military", t_dom, f_before, s_before)

            # Construction queues & items of the domains just walked. An item its queue no longer
            # lists is gone.
            for qid in queue_ids:
                for iid in _valid_ints(integer_list(tables["construction_queues"].get(qid) or "", "items")):
                    tables["construction_items"].pop(iid, None)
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
                    item_ids.update(_valid_ints(integer_list(qblk, "items")))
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

            # -----------------------------------------------------------------
            # 5. Governance, Leaders, Species, Diplomacy (Wars, Federations,
            #    Truces, Agreements, Resolutions, Ideologies, World Roots)
            # -----------------------------------------------------------------
            if walk("diplomacy"):
                t_dom = time.perf_counter()
                f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)

                # Leaders: read all (refresh owned/pool fresh on date change, cache foreign).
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
                    # Refresh owned leaders & any uncached leaders; refresh pool leaders on date change.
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
                        refresh=now or refresh_foreign,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, lid), lblk in (*lo_data.items(), *lother_data.items()):
                        tables["leaders"][lid] = lblk

                # Species (mostly static — fetch all into cache; refresh only on forced refresh).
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
                        max_bytes_per_object=64 * 1024,
                    )
                    for (_, spid), spblk in sp_data.items():
                        tables["species_db"][spid] = spblk

                # All small governance & diplomacy databases in one batched pass.
                small_reqs: list[tuple[str, int]] = []
                for ntype in SMALL_ENUM_TYPES:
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
                    sm_data = self._fetch_objects(
                        catalog=catalog,
                        country_id=country_id,
                        world_identity=world_identity,
                        native_date=native_date,
                        token=token,
                        requests=small_reqs,
                        metrics=metrics,
                        refresh=force_refresh,
                        refresh_if_older_than_date=native_date,
                        max_bytes_per_object=128 * 1024,
                    )
                    for (kind, ref), blk in sm_data.items():
                        tables[NATIVE_TO_TABLE[kind]][ref] = blk

                mark_domain("diplomacy", t_dom, f_before, s_before)

            # -----------------------------------------------------------------
            # 6. World Roots & Open Player Events
            # -----------------------------------------------------------------
            t_dom = time.perf_counter()
            f_before, s_before = metrics.objects_fetched, len(metrics.slice_elapsed_ms)
            roots = self._fetch_world_roots(
                catalog=catalog,
                country_id=country_id,
                world_identity=world_identity,
                native_date=native_date,
                token=token,
                metrics=metrics,
                force=force_refresh,
            )
            mark_domain("events", t_dom, f_before, s_before)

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
            snapshot.tables = tables
            if previous:  # the costly projection of a domain not read now is still the one made for it
                kept = {kind for domain, kind in DOMAIN_PROJECTION.items() if domain not in only}
                snapshot._values.update({key: made for key, made in previous._values.items()
                                         if key[0] in kept and made.done()})
            self._last_month_key[country_id] = month_key
            self._last[country_id] = snapshot
            return snapshot
