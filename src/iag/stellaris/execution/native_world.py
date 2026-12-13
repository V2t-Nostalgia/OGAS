"""Bounded read-only live-object queries with exact-build evidence profiles.

Legacy projections never open process memory for writing. Qualified native
observations use the existing Runtime's authorized game-thread request lane.
Unsupported module implementations remain unavailable, not assumed compatible.
"""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import hashlib
import secrets
import struct
from bisect import bisect_right
from contextlib import contextmanager
from copy import deepcopy
from functools import wraps
from pathlib import Path

from iag.stellaris.execution.native_capabilities import OBJECT_COUNTRY_TYPES

from .native_process import ReadOnlyProcessMemory, SessionChanged, check_process
from .native_world_layout import live_state_layout

OBJECT_COUNTRY_QUERIES = {
    "CLeader": {"rva":0x1d088a0,"offset":0xd8,
                 "signature":"8b87d8000000c3","source":"CLeader::GetOwnerRef const()"},
    "CArmy": {"rva":0x222d090,"offset":0x16c,
                 "signature":"488b05f15450034885c0742a8b8f6c01000089ca81e2ffffff003b50207317488b401848c1e204488b4410084885c074053948207407488b054b015003c3","source":"CArmy::GetOwner const()"},
    "CPopFaction": {"rva":0x1e8e810,"offset":0x20,
                 "signature":"897720c3","source":"CPopFaction::SetCountryRef(TPdxRef<CCountry>)"},
    "CShip": {"rva":0x2acbff0,"offset":0x9c0,
                 "signature":"488b0d8110c6024885c9742a8b87c009000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947307407488b3d5310c602e92ea5e4ff","source":"CShip::GetControllerRef const()"},
    "CPlanet": {"rva":0x1a4e830,"offset":0x4a8,
                 "signature":"8b87a8040000c3","source":"CPlanet::GetControllerRef const()"},
    "CSector": {"rva":40772522,"offset":0x168,
                "signature":"8b81680100003b43200f94c05bc3",
                "source":"CSector::WriteMembers owner / CToggleAutoExpandSectorCommand::IsValid"},
    "CSituation": {"rva":33009341,"offset":0x204,
                   "signature":"4489bb040200004c89b308020000",
                   "source":"CSituation Country constructor / WriteMembers country"},
    "CConstructionQueue": {"rva":40705359,"offset":0x30,
                           "signature":"394a300fb6c00f45c684c00f95c04883c4085b415ec3",
                           "source":"CConstructionQueue::WriteMembers owner / CRemoveBuildableFromQueueCommand::IsValid"},
    "CConstructionQueueItem": {"rva":35104000,"offset":0x20,"through_queue":True,
                               "signature":"4889fe488b0dd6945b034885c974278b462089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947087407488b3d033d5b03e91ed6ffff",
                               "source":"CConstructionQueueItem::GetQueuePosition / WriteMembers queue"},
    "CStarbase": {"rva":33697424,"offset":0x98,"through_object":"CShip",
                  "signature":"488b0de9fa70034885c9742a8b879800000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947187407488b3d93a17003488b07ffa0b0000000",
                  "virtual_slot":0xb0,"virtual_target":44875760,
                  "source":"CStarbase::GetControllerRef / typed station CShip"},
    "CPopJob": {"rva":39347776,"offset":0x1b0,"through_object":"CColony",
                "signature":"488b0d49bf1a034885c9742a8b87b001000089c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941107407488b0df3661a03488b81700f000048b900000000ff0000004885c8740f488b054e691a034885c074048b4018c3b8ffffffffc3",
                "source":"CPopJob::WriteMembers CColony / GetPlanetRef / workforce IsValid"},
    "CPopGroup": {"rva":31895888,"offset":0x1a8,"through_object":"CColony",
                  "signature":"488b0d39748c034885c9742a8b87a801000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947107407488b3de31b8c03e9de909f00",
                  "source":"CPopGroup::GetOwnerRef / typed CColony / GetCarrierOwner"},
}

OBJECT_COUNTRY_QUERY_TYPES = frozenset(OBJECT_COUNTRY_QUERIES) | {"CFleet", "CColony"}
# Query support is not native derived-actor support. The mapped Runtime must
# independently advertise and implement any new actor source before admission.
assert OBJECT_COUNTRY_TYPES <= OBJECT_COUNTRY_QUERY_TYPES

# Participation is not ownership. Final business rules remain native IsValid.
REFERENCE_MEMBER_QUERY_TYPES = frozenset({"CBuilding", "CShipDesign"})
REFERENCE_ROLE_QUERY_TYPES = frozenset({"CMission", "CResolution"}) | REFERENCE_MEMBER_QUERY_TYPES
REFERENCE_MEMBERSHIP_QUERIES = {
    "CShipDesign": (
        {"rva":36965568,"signature":"488d87c0190000c3"},
        {"rva":45037440,"signature":"488b471048634f1c488d1488c3"},
        {"rva":45027792,"signature":"8b872c010000c3"},
    ),
    "CBuilding": (
        {"rva":42479664,"signature":"554157415641554154535089d14889f34989ff488b462083b8a018000000740c488b2d21b9ea02e997000000894c24044d63a7940000004d85e4747c4d8baf8800000049c1e4024531f6660f1f440000488b0d890aeb024885c97434438b44350089c281e2ffffff003b51207322488b491848c1e204488b7c11084885ff74103947087412662e0f1f84000000000090488b3d99b8ea024889dee8618ac4ff4889c5488b004889efff501084c075104983c6044d39f47598488b2d89b8ea028b4c24044c89ff4889ee4889dae81f00000085c00f99c04883c4085b415c415d415e415f5dc3"},
        {"rva":38583088,"signature":"534863473c4885c00f8492000000488b57304c8d0c824c8b05cb7f26034c8b15242e26038b76084d85c00f847c000000458b5820eb18662e0f1f84000000000083ffff75654883c2044c39ca74598b0a89cf81e7ffffff004c89d04439df731a498b401848c1e704488b4438084885c0740539480874034c89d08b88b401000085c97ec1488b98a801000031ff0f1f003934bb74ab4883c7014839f975f2eba54c8b15a12d26034c89d05bc3418b82b401000085c07ef0498bbaa8010000eb0e83f9ff75e24883c2044c39ca74d931c939348f74eb4883c1014839c875f2ebe5"},
        {"rva":42479904,"signature":"554157415641554154535089cb4989d44989f64989ff488b024889d7ff5010bdffffffff84c00f84e1000000498b442420448ba8a01800004585ed0f847e000000498b074c89ffff504084c00f84bb000000498bbf700f0000e8322a0500488b084889c7ff51604889e74489ee89dae8aca61f0041837f7c007e3d49c7c5f8ffffff31ed4989e631db0f1f8000000000498b77704801ee4c89f7e891a61f0084c075514883c3014963477c4983c5d84883c5284839c37cd8bdffffffffeb4e4981c6a0010000418b461485c07e3f498b5608418b74240831c90f1f800000000039348a740b4883c1014839c875f2eb1d89cdeb1983fbffbdffffffff740f4d8b77704d29ee418b461485c07fc189e84883c4085b415c415d415e415f5dc3"},
    ),
}
# Reuse the existing native building Provider's typed database. Building types
# are not part of the generated Serializer-derived definition directory.
REFERENCE_MEMBERSHIP_DEFINITIONS = {
    'CBuildingType': {'database_rva': 0x572edd8, 'data_offset': 0x50, 'count_offset': 0x5c,
        'rva': 41084619, 'signature': '488b1d060700034883c348'},
}
DEFINITION_CONTEXT_QUERIES = {
    'CJobType': {
        'context_type': 'CColony', 'member_type': 'CPopJob',
        'data_offset': 0x38, 'count_offset': 0x44, 'limit': 1024,
        'definition_offset': 0x18, 'backlink_offset': 0x1b0,
        'signatures': (
            {'rva': 42386176, 'signature': '534c635f444d85db74684c8b056f77ec02488b15a00eec024d85c074504c8b4f38458b502049c1e30231ff0f1f440000418b0c3989cb81e3ffffff004889d04439d3731a498b401848c1e304488b4418084885c0740539481074034889d048397018740c4883c7044939fb75c34889d05bc3488b053f0eec025bc3'},
            {'rva': 32136656, 'signature': '554156534989fe4889571889b7b0010000'},
        ),
        'source': 'CColony::GetPopJob / CPopJob::Initialize / typed Serializer',
    },
}
DEFINITION_CONTEXT_TYPES = frozenset(DEFINITION_CONTEXT_QUERIES)
REFERENCE_ROLE_QUERIES = {
    "mission_operator": {"rva": 70365555,
        "signature": "418b859001000083f8ff0f8440010000413b44241c0f8435010000",
        "operator_offset": 0x190, "issuer_offset": 0x194},
    "community_members": {"rva": 39664000,
        "signature": "8b879401000085c07e24488b978801000031c9662e0f1f8400000000000f1f0039348a740c4883c1014839c875f231c0c383f9ff0f95c0c3",
        "data_offset": 0x188, "count_offset": 0x194},
    "community_lookup": {"rva": 40733023,
        "signature": "488d0502ac0503488b00488bb848070000418b742420e806b0efff",
        "world_offset": 0x748},
}
REFERENCE_PARAMETER_CONTROLS = ({
    "validator_rva": 40732848, "rva": 40733061,
    "signature": "41807c2428000f857b010000", "offset": 40,
    "kind": "bool", "value": 0,
    "source": "native_vote_validation_bypass_disabled",
},)

COLONY_CARRIER_QUERY = {
    "getter": {"rva":42353264,"signature":"50488bbf700f0000e833190700488b084889c758ff6160"},
    "lookup": {"rva":42818480,"signature":"4883ec184889f848897c241048c1e81d25f8070000488d0d2c5e9902488d7c2408488d742410ff14084883c418c3"},
    "variants": (
        {"type":"CPlanet","interface_offset":0x20,"vptr_rva":86462576+912,
         "visitor_rva":42840736,"visitor_signature":"488b0d6187e5024885c974268b0689c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941187407488b0d0f1de502488d41204885c9480f44c1c3",
         "owner_rva":27494128,"owner_signature":"8b87b0000000c3"},
        {"type":"CShip","interface_offset":0x40,"vptr_rva":86468016+992,
         "visitor_rva":42840816,"visitor_signature":"488b0d8976e5024885c974268b0689c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941187407488b0d371de502488d41404885c9480f44c1c3",
         "owner_rva":27594496,"owner_signature":"488b0d71c1cd034885c9742a8b878009000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947307407488b3d43c1cd03e9fe69ec00"},
    ),
}

# Exact 4.5.2 Execute/setter bytes bind these bit projections to their native
# semantics. This table adds effect observation, never arbitrary native writes.
SCALAR_EFFECTS = {
    "toggle_building_enabled_command": {
        "object_type": "CBuilding", "object_field": "building",
        "offset": 0x1a8, "width": 4, "mask": 2, "source_field": None,
        "signatures": [
            {"rva": 36503616,
             "hex": "41574156534989fe488b0db93a46034885c97429418b462489c281e2ffffff003b51207318488b491848c1e2044c8b7c11084d85ff74064139470874074c8b3d14e1450331f641f687a801000002400f94c64c89ffe8d6d2f8ff488b0def2446034885c97428418b462089c281e2ffffff003b51207317488b491848c1e204488b5c11084885db74053943107407488b1d9bcc45034889dfe8b340590041f687a80100000275274d8b7720488d3dacd33602be9f030000e8a41b9d014c89f74889de89c25b415e415fe9f2cef9ff5b415e415fc3"},
            {"rva": 36033392, "hex": "8b87a801000083e0fd8d04708987a8010000c3"},
        ],
    },
    "toggle_ai_needs_buildings_command": {
        "object_type": "CCountry",
        "object_field": "country",
        "offset": 1352,
        "width": 4,
        "mask": 1,
        "indirect": 6872,
        "vtable": 86397768,
        "source_field": None,
        "signatures": [
            {
                "rva": 36362128,
                "hex": "488b0df14d48034885c974278b471c89c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941207407488b0d4efa4703488bb9d81a000031f6f6874805000001400f94c6e9cdb24400"
            },
            {
                "rva": 40864432,
                "hex": "8b874805000083e0fe09f0898748050000c3"
            }
        ]
    },
    "set_autopick_leader_traits_command": {
        "object_type": "CCountry",
        "object_field": "country",
        "offset": 10816,
        "width": 1,
        "mask": 64,
        "source_field": None,
        "signatures": [
            {
                "rva": 36340912,
                "hex": "488b0dd1a048034885c974278b471c89c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941207407488b0d2e4d480380b1402a000040c3"
            }
        ]
    },
    "track_all_situations_command": {
        "object_type": "CCountry",
        "object_field": "country",
        "offset": 10816,
        "width": 4,
        "mask": 4,
        "source_field": "track",
        "signatures": [
            {
                "rva": 36326224,
                "hex": "488b0531da48034885c074278b4f1c89ca81e2ffffff003b50207317488b401848c1e204488b4410084885c074053948207407488b058e8648030fb64f208b90402a000083e2fbc1e10209d18988402a0000c3"
            }
        ]
    },
    "toggle_include_in_army_builder_command": {
        "object_type": "CColony",
        "object_field": "colony",
        "offset": 4192,
        "width": 1,
        "mask": 8,
        "source_field": None,
        "signatures": [
            {
                "rva": 36507856,
                "hex": "488b0db91446034885c974278b472089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947107407488b3d66bc4503e9b1035c00"
            },
            {
                "rva": 42538176,
                "hex": "80b76010000008c3"
            }
        ]
    }
}


def discovery_query(method):
    """Memoize observations only, never Broker ownership/permission checks."""
    @wraps(method)
    def query(self, *args, **kwargs):
        if not getattr(self, "_discovery_active", False):
            return method(self, *args, **kwargs)
        key = method.__name__, args, tuple(sorted(kwargs.items()))
        try:
            hash(key)
        except TypeError:
            return method(self, *args, **kwargs)
        return self._observed_query(key, lambda:method(self, *args, **kwargs))
    return query


class ReadOnlyWorld:
    MEMO_MAX_ENTRIES = 4096
    MEMO_MAX_BYTES = 32*1024**2
    MEMO_MAX_ENTRY_BYTES = 1024**2

    def __init__(self, context: dict, sdk: dict):
        self.layout = live_state_layout(sdk["build_id"], context["binary_sha256"])
        self.context, self.sdk = context, sdk
        self.process = Path("/proc") / str(context["pid"])
        with (self.process/"exe").open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest() != context["binary_sha256"]:
                raise ValueError("Mapped binary fingerprint changed")
        self.regions = []
        self.memory = ReadOnlyProcessMemory(self.process)
        self._discovery_active = False
        self._query_memo, self._checked_dependencies, self._dependency_frames = {}, {}, []
        self._observation_epoch = None
        self._memo_bytes = 0
        self.query_metrics = {name:0 for name in ("read_calls", "read_bytes", "fd_opens", "map_refreshes",
            "refresh_reused", "query_hits", "query_misses", "query_invalidations", "dependency_reads", "query_evictions", "map_parses")}
        self.refresh()

    def refresh(self, *, force=False):
        try:
            self._refresh(force=force)
        except SessionChanged:
            self.close()
            raise

    def close(self):
        self.memory.close()
        self.invalidate_observations()

    def _refresh(self, *, force=False):
        if getattr(self, "_discovery_active", False) and not force:
            self.query_metrics["refresh_reused"] += 1
            return
        check_process(self.context)
        if hasattr(self, "query_metrics"):
            self.query_metrics["map_refreshes"] += 1
        raw_maps = (self.process / "maps").read_text()
        if raw_maps != getattr(self,"_parsed_maps_text",None):
            regions, bases = [], []
            for line in raw_maps.splitlines():
                fields = line.split()
                if fields[1].startswith("r"):
                    regions.append(tuple(int(v,16) for v in fields[0].split("-")))
                if fields[-1] == self.context["executable"] and int(fields[2],16) == 0:
                    bases.append(int(fields[0].split("-")[0],16))
            if len(bases) != 1:
                raise SessionChanged("Mapped executable changed")
            self.base, self.regions = bases[0], regions
            self._region_starts = [a for a,_ in regions]
            self._last_region = None
            self._parsed_maps_text = raw_maps
            if hasattr(self,"query_metrics"):
                self.query_metrics["map_parses"] += 1
        if self.u64(self.base + self.layout.address(0x5733568)) != self.context["world_identity"]:
            raise SessionChanged("Loaded world changed")

    def read(self, address: int, size: int) -> bytes:
        region = getattr(self,"_last_region",None)
        valid = region is not None and region[0] <= address and address+size <= region[1]
        if not valid:
            starts = getattr(self,"_region_starts",None)
            if starts is None:
                region = next(((a,b) for a,b in self.regions if a <= address and address+size <= b),None)
            else:
                position = bisect_right(starts,address)-1
                region = self.regions[position] if position >= 0 else None
            valid = region is not None and region[0] <= address and address+size <= region[1]
        if not 0 <= size <= 1024**2 or not valid:
            raise OSError("State query exceeds readable mapping or budget")
        self._last_region = region
        opened_before = self.memory.open_count
        try:
            value = self.memory.read(address, size)
            if hasattr(self, "query_metrics"):
                self.query_metrics["read_calls"] += 1
                self.query_metrics["read_bytes"] += size
            for frame in getattr(self, "_dependency_frames", ()):
                key = address, size
                if key in frame and frame[key] != value:
                    frame["unstable"] = True
                frame[key] = value
            return value
        finally:
            if hasattr(self, "query_metrics"):
                self.query_metrics["fd_opens"] += self.memory.open_count - opened_before

    def invalidate_observations(self):
        self._query_memo.clear()
        self._checked_dependencies.clear()
        self._observation_epoch = None
        self._memo_bytes = 0

    def native_object_state(self, client, catalog, frame, native_type, reference, *,
                            operation="serialize", accessor="-", max_bytes=8192, request_id,
                            output_mode="hash", paths=(), frozen=True, authorization="research",
                            response_budget=None, time_budget_us=None):
        """Fresh object data, never a cached legality proof or a captured pointer."""
        self._check_native_query_frame(catalog, frame, frozen=frozen, authorization=authorization)
        token = self._native_query_token(authorization)
        result = client.inspect_native_object(
            request_id=request_id, country_id=self.context["country_id"], catalog=catalog,
            expected_world=frame["world_identity"], expected_date=frame["game_date"], token=token,
            native_type=native_type, reference=reference, operation=operation, accessor=accessor, max_bytes=max_bytes,
            output_mode=output_mode, paths=paths, frozen=frozen, authorization=authorization,
            response_budget=response_budget, time_budget_us=time_budget_us)
        check_process(self.context)
        return result

    def native_object_states(self, client, catalog, frame, objects, *, max_bytes_per_object=4096, request_id,
                             output_mode="hash", paths_by_type=None, frozen=True, authorization="research",
                             response_budget=None, time_budget_us=None):
        self._check_native_query_frame(catalog, frame, frozen=frozen, authorization=authorization)
        result = client.inspect_native_objects(
            request_id=request_id, country_id=self.context["country_id"], catalog=catalog,
            expected_world=frame["world_identity"], expected_date=frame["game_date"], token=self._native_query_token(authorization),
            objects=objects, max_bytes_per_object=max_bytes_per_object, output_mode=output_mode,
            paths_by_type=paths_by_type, frozen=frozen, authorization=authorization,
            response_budget=response_budget, time_budget_us=time_budget_us)
        check_process(self.context)
        return result

    def authorize_native_reads(self, client, catalog, frame, *, controller_country_id, request_id):
        """A separate session/actor read grant, never a research or Post grant."""
        self._check_native_query_frame(catalog, frame, frozen=False, authorizing=True)
        token = secrets.token_hex(32)
        result = client.bind_native_read(request_id=request_id, country_id=self.context['country_id'],
            controller_country_id=controller_country_id, catalog=catalog, expected_world=frame['world_identity'],
            expected_date=frame['game_date'], token=token)
        check_process(self.context)
        self._native_read_binding = (self.context['world_identity'], self.context['instance_id'],
                                     self.context['country_id'], token)
        return result

    def _native_query_token(self, authorization):
        if authorization == 'research':
            return self.context['token']
        binding = getattr(self, '_native_read_binding', None)
        if (authorization != 'read_only' or not binding or binding[:3] != (
                self.context['world_identity'], self.context['instance_id'], self.context['country_id'])):
            raise ValueError('Native read grant is missing or belongs to another context')
        return binding[3]

    def _check_native_query_frame(self, catalog, frame, *, frozen=True, authorization='research', authorizing=False):
        check_process(self.context)
        if (catalog.process_id != self.context["pid"] or catalog.instance_id != self.context["instance_id"]
                or catalog.build_id != self.sdk["build_id"]
                or catalog.sdk_fingerprint != self.context["sdk_fingerprint"]
                or frame.get("world_identity") != self.context["world_identity"]
                or frame.get("instance_id") != self.context["instance_id"]
                or frozen and frame.get("paused") is not True or not player_session(frame)
                or not authorizing and authorization=='research' and frame.get("authorized") is not True):
            raise ValueError("Native state query requires the current authorized world and date policy")
        if not authorizing:
            self._native_query_token(authorization)

    @contextmanager
    def discovery_window(self, epoch):
        """Owned paused observation. Cached bytes are not execution authority.

        A new day re-reads every memo's actual dependencies before reuse. Post
        invalidates this cache; calls outside this scope keep all fresh checks.
        Repeated reads inside a query still hit the process, preserving its
        existing stability, generation and membership checks.
        """
        if self._discovery_active:
            raise RuntimeError("Nested native observation windows are not supported")
        # A paused day may still contain Session dispatch. Reuse parsed query
        # results, not an earlier Watch's proof that their bytes were unchanged.
        self._checked_dependencies.clear()
        self._observation_epoch = epoch
        self.refresh(force=True)
        regions = tuple(self.regions)
        try:
            self._discovery_active = True
            yield
            self._discovery_active = False
            self.refresh(force=True)
            if tuple(self.regions) != regions:
                self.invalidate_observations()
                # Mappings can grow during harmless native allocations. No
                # cached observation may survive that change into another query.
        except BaseException:
            self.memory.release()
            self.invalidate_observations()
            raise
        finally:
            self._discovery_active = False
            self._dependency_frames.clear()

    def _observed_query(self, key, evaluate):
        entry = self._query_memo.get(key)
        if entry is not None:
            result, dependencies = entry
            valid = True
            for address, size, expected in dependencies:
                field = address, size
                if field not in self._checked_dependencies:
                    self.query_metrics["dependency_reads"] += 1
                    try:
                        self._checked_dependencies[field] = self.read(address, size)
                    except OSError:
                        valid = False
                        break  # A stale leaf must not permanently hide a new valid query.
                if self._checked_dependencies[field] != expected:
                    valid = False
                    break
            if valid:
                self.query_metrics["query_hits"] += 1
                # Keep shared Country/definition queries resident when a large
                # object domain streams through the same bounded cache.
                del self._query_memo[key]
                self._query_memo[key] = entry
                for frame in self._dependency_frames:
                    for address, size, value in dependencies:
                        field = address, size
                        if field in frame and frame[field] != value:
                            frame["unstable"] = True
                        frame[field] = value
                return deepcopy(result)
            self.query_metrics["query_invalidations"] += 1
            self._memo_bytes = max(0,getattr(self,"_memo_bytes",0)-sum(len(v)+32 for _,_,v in entry[1]))
            del self._query_memo[key]
        self.query_metrics["query_misses"] += 1
        frame = {}
        self._dependency_frames.append(frame)
        try:
            result = evaluate()
        finally:
            self._dependency_frames.pop()
        size = sum(len(value)+32 for field,value in frame.items() if isinstance(field,tuple))
        if not frame.pop("unstable", False) and size <= min(self.MEMO_MAX_ENTRY_BYTES,self.MEMO_MAX_BYTES):
            while self._query_memo and (len(self._query_memo) >= self.MEMO_MAX_ENTRIES
                    or getattr(self,"_memo_bytes",0)+size > self.MEMO_MAX_BYTES):
                oldest = next(iter(self._query_memo))
                _, expired = self._query_memo.pop(oldest)
                self._memo_bytes = max(0,getattr(self,"_memo_bytes",0)-sum(len(v)+32 for _,_,v in expired))
                self.query_metrics["query_evictions"] += 1
            self._query_memo[key] = deepcopy(result), tuple((a,s,v) for (a,s),v in frame.items())
            self._memo_bytes = getattr(self,"_memo_bytes",0)+size
        return result

    def u64(self, address): return struct.unpack("<Q",self.read(address,8))[0]
    def u32(self, address): return struct.unpack("<I",self.read(address,4))[0]
    def i32(self, address): return struct.unpack("<i",self.read(address,4))[0]

    def _code_matches(self, anchor: int, original: bytes) -> bool:
        rva, signature = self.layout.signature(anchor, original)
        return self.read(self.base+rva, len(signature)) == signature

    def human_ai_state(self):
        """Exact-build CheatManager state, read-only and not Country identity."""
        self.refresh()
        getter = bytes.fromhex("488d05a905d403c3")
        execute = bytes.fromhex("5553504889fb408a6f1ce831d9d2ff408868798a5b1ce825d9d2ff8858734883c4085b5dc3")
        if (not self._code_matches(0x19eb310, getter)
                or not self._code_matches(0x1cbd9d0, execute)):
            raise ValueError("Human AI native getter/Execute signature changed")
        manager = self.base+self.layout.address(0x572b8c0)
        first = self.read(manager+0x73,7)
        second = self.read(manager+0x73,7)
        if first != second or first[0] not in (0,1) or first[6] not in (0,1):
            raise ValueError("Human AI settings are unstable or noncanonical")
        return {"enabled":bool(first[0]),"forced":bool(first[6]),
                "source":"exact_build_CheatManager_read_only"}

    def object(self, native_type: str, identity: int) -> int:
        matches = [db for db in self.sdk["object_databases"] if db["class"] == native_type]
        if len(matches) != 1 or type(identity) is not int or not 0 <= identity < 0xffffffff:
            raise ValueError("No unique recovered object database/reference")
        db = matches[0]
        database = self.u64(self.base+db["database_rva"])
        index = identity & 0xffffff
        count = self.u32(database+0x20)
        if count > 1000000 or index >= count:
            raise ValueError("Reference slot unavailable")
        entries = self.u64(database+0x18)
        value = self.u64(entries+16*index+8)
        if not value or value == self.u64(self.base+db["null_rva"]) or self.u32(value+db["id_offset"]) != identity:
            raise ValueError("Reference generation changed")
        return value

    def command_state_witness(self, candidate):
        """Bounded, unattributed bytes from SDK-proven object prefixes only.

        The recovered full-ID offset proves this prefix exists. Do not walk
        pointers, guess object sizes, or interpret a changed byte as an effect.
        A missing/retired object is evidence, not authority to submit anything.
        """
        self.refresh()
        requested = [("CCountry", candidate.actor_country_id)]
        for binding in candidate.bindings:
            if binding.storage_kind == "ref":
                requested.append((binding.reference_type, binding.value))
            elif binding.storage_kind == "reference_array":
                requested.extend((binding.reference_type, value) for value in binding.reference_ids)
        requested = list(dict.fromkeys(requested))
        objects, consumed = [], 0
        for native_type, reference in requested[:16]:
            row = {"native_type":native_type, "reference":reference}
            try:
                databases = [d for d in self.sdk["object_databases"] if d["class"] == native_type]
                if len(databases) != 1:
                    raise ValueError("No unique SDK object database")
                extent = databases[0]["id_offset"] + 4
                if type(extent) is not int or not 4 <= extent <= 256 or consumed+extent > 4096:
                    raise ValueError("SDK prefix exceeds witness budget")
                address = self.object(native_type, reference)
                data = self.read(address, extent)
                if self.object(native_type, reference) != address or self.read(address, extent) != data:
                    raise ValueError("Object prefix changed during observation")
                consumed += extent
                row.update(status="observed", bytes=extent, hex=data.hex(),
                    sha256=hashlib.sha256(data).hexdigest(), source="sdk_full_id_prefix")
            except (ValueError, KeyError, OSError) as error:
                row.update(status="unavailable", reason=str(error)[:240])
            objects.append(row)
        return {"schema":"ogas.unattributed_command_state.v1", "objects":objects,
            "bytes_read":consumed, "truncated":len(requested)>16,
            "effect_attributed":False, "build_id":self.sdk["build_id"],
            "world_identity":self.context["world_identity"]}

    @discovery_query
    def fleet_controller(self, identity: int) -> int:
        """Full Country ref from the exact read-only CFleet getter projection."""
        self.refresh()
        signature = bytes.fromhex("8b8748040000c3")
        if not self._code_matches(0x2916560, signature):
            raise ValueError("Fleet controller getter signature changed")
        fleet = self.object("CFleet", identity)
        controller = self.u32(fleet+0x448)
        self.object("CCountry", controller)
        if self.object("CFleet", identity) != fleet or self.u32(fleet+0x448) != controller:
            raise ValueError("Fleet controller changed during query")
        return controller

    @discovery_query
    def object_country(self, native_type: str, identity: int) -> int:
        """Mirror exact native full-ref queries, not historical creator/owner guesses."""
        if native_type not in OBJECT_COUNTRY_QUERY_TYPES:
            raise ValueError("Object execution Country query not recovered")
        if native_type == "CFleet":
            return self.fleet_controller(identity)
        if native_type == "CColony":
            return self.colony_owner(identity)
        self.refresh()
        query = OBJECT_COUNTRY_QUERIES[native_type]
        signature = bytes.fromhex(query["signature"])
        if not self._code_matches(query["rva"], signature):
            raise ValueError("Object Country query signature changed")
        value = self.object(native_type,identity)
        offset = self.layout.pop_job_colony_offset if native_type == 'CPopJob' else query['offset']
        reference = self.u32(value+offset)
        if query.get("through_queue"):
            country = self.object_country("CConstructionQueue", reference)
            if identity not in self.queue_items(reference):
                raise ValueError("Construction item is not a current member of its queue")
        elif query.get("through_object"):
            linked_type = query["through_object"]
            linked = self.object(linked_type, reference)
            if "virtual_slot" in query:
                vptr = self.u64(linked)
                if self.u64(vptr+query["virtual_slot"]) != self.base+self.layout.address(query["virtual_target"]):
                    raise ValueError("Object Country virtual query implementation changed")
            country = self.object_country(linked_type, reference)
            if self.object(linked_type, reference) != linked:
                raise ValueError("Linked Country object changed during query")
            if "virtual_slot" in query and (self.u64(linked) != vptr
                    or self.u64(vptr+query["virtual_slot"]) != self.base+self.layout.address(query["virtual_target"])):
                raise ValueError("Object Country virtual query changed during query")
        else:
            country = self.fleet_controller(reference) if native_type == "CShip" else reference
        self.object("CCountry",country)
        if self.object(native_type,identity) != value or self.u32(value+offset) != reference:
            raise ValueError("Object Country relationship changed during query")
        return country

    def community_members(self) -> tuple[int, ...]:
        """Project IsMember's full-ref list; voting rules remain native."""
        self.refresh()
        for key in ("community_lookup", "community_members"):
            query = REFERENCE_ROLE_QUERIES[key]
            signature = bytes.fromhex(query["signature"])
            if not self._code_matches(query["rva"], signature):
                raise ValueError("Community role query signature changed")
        world = self.context["world_identity"]
        address = world+REFERENCE_ROLE_QUERIES["community_lookup"]["world_offset"]
        community = self.u64(address)
        query = REFERENCE_ROLE_QUERIES["community_members"]
        count, data = self.i32(community+query["count_offset"]), self.u64(community+query["data_offset"])
        if not 0 <= count <= 4096:
            raise ValueError("Community member list exceeds query budget")
        raw = self.read(data, count*4) if count else b""
        members = tuple(item[0] for item in struct.iter_unpack("<I", raw))
        if len(set(members)) != count:
            raise ValueError("Duplicate Community member references")
        for member in members:
            self.object("CCountry", member)
        if (self.u64(address) != community or self.i32(community+query["count_offset"]) != count
                or self.u64(community+query["data_offset"]) != data
                or count and self.read(data, count*4) != raw):
            raise ValueError("Community membership changed during query")
        return members

    @discovery_query
    def reference_role(self, native_type: str, identity: int, country: int) -> dict:
        """A current invocation role, never a claim of object ownership."""
        if native_type not in REFERENCE_ROLE_QUERY_TYPES:
            raise ValueError("Reference participation query not recovered")
        self.refresh()
        actor = self.object("CCountry", country)
        target = self.object(native_type, identity)
        if native_type in REFERENCE_MEMBER_QUERY_TYPES:
            roles = self.reference_role_candidates(native_type, country)
            if identity not in roles:
                raise ValueError("Reference is not a current supported collection member")
            role = roles[identity]
        elif native_type == "CResolution":
            if country not in self.community_members():
                raise ValueError("Actor is not a current Community member")
            role = {"role": "community_member", "country": country, "reference": identity}
        else:
            query = REFERENCE_ROLE_QUERIES["mission_operator"]
            signature = bytes.fromhex(query["signature"])
            if not self._code_matches(query["rva"], signature):
                raise ValueError("Mission role query signature changed")
            raw = self.read(target+query["operator_offset"], 8)
            operator, issuer = struct.unpack("<II", raw)
            for reference in (operator, issuer):
                if reference != 0xFFFFFFFF:
                    self.object("CCountry", reference)
            if country == operator:
                label = "operator"
            elif country == issuer:
                label = "issuer"
            elif operator == 0xFFFFFFFF:
                label = "unassigned_operator_candidate"
            else:
                raise ValueError("Actor has no current Mission participation role")
            role = {"role": label, "country": country, "reference": identity,
                    "operator": operator, "issuer": issuer}
            if self.read(target+query["operator_offset"], 8) != raw:
                raise ValueError("Mission roles changed during query")
        if self.object("CCountry", country) != actor or self.object(native_type, identity) != target:
            raise ValueError("Reference role identity changed during query")
        return role

    def _reference_list_snapshot(self, native_type, identity, member_type, data_offset, count_offset, limit,
                                 *, empty_slots=False):
        owner = self.object(native_type, identity)
        count, data = self.i32(owner+count_offset), self.u64(owner+data_offset)
        if not 0 <= count <= limit:
            raise ValueError("Native membership list exceeds query budget")
        raw = self.read(data, count*4) if count else b""
        refs = tuple(value[0] for value in struct.iter_unpack("<I", raw))
        if empty_slots:
            refs = tuple(ref for ref in refs if ref != 0xffffffff)
        if len(set(refs)) != len(refs):
            raise ValueError("Duplicate native membership references")
        objects = tuple(self.object(member_type, ref) for ref in refs)
        return refs, (native_type, identity, owner, member_type, objects,
                      data_offset, count_offset, data, count, raw, refs)

    def _check_reference_snapshot(self, snapshot):
        kind, identity, owner, member_type, objects, data_offset, count_offset, data, count, raw, refs = snapshot
        if (self.object(kind, identity) != owner or self.i32(owner+count_offset) != count
                or self.u64(owner+data_offset) != data or count and self.read(data, count*4) != raw
                or tuple(self.object(member_type, ref) for ref in refs) != objects):
            raise ValueError("Native membership changed during query")

    def _definition_addresses(self, native_type):
        if native_type not in REFERENCE_MEMBERSHIP_DEFINITIONS:
            raise ValueError("No recovered membership definition database")
        databases = (REFERENCE_MEMBERSHIP_DEFINITIONS[native_type],)
        values, total = set(), 0
        for db in databases:
            signature = bytes.fromhex(db['signature'])
            if not self._code_matches(db['rva'], signature):
                raise ValueError("Membership definition database signature changed")
            owner = self.u64(self.base+self.layout.address(db['database_rva']))
            count, data = self.i32(owner+db['count_offset']), self.u64(owner+db['data_offset'])
            total += count
            if count < 0 or total > 4096:
                raise ValueError("Membership definition database exceeds query budget")
            raw = self.read(data, count*8) if count else b''
            values.update(value[0] for value in struct.iter_unpack('<Q', raw) if value[0])
            if (self.u64(self.base+self.layout.address(db['database_rva'])) != owner
                    or self.i32(owner+db['count_offset']) != count or self.u64(owner+db['data_offset']) != data
                    or count and self.read(data, count*8) != raw):
                raise ValueError("Membership definition database changed during query")
        return values

    @discovery_query
    def reference_role_candidates(self, native_type, country):
        """Current exact members, not name-equivalent designs or external holdings."""
        if native_type not in REFERENCE_MEMBER_QUERY_TYPES:
            raise ValueError("Reference member projection not recovered")
        self.refresh()
        actor = self.object('CCountry', country)
        for query in REFERENCE_MEMBERSHIP_QUERIES[native_type]:
            signature = bytes.fromhex(query['signature'])
            if not self._code_matches(query['rva'], signature):
                raise ValueError("Reference membership signature changed")
        snapshots, value_snapshots, roles = [], [], {}
        if native_type == 'CShipDesign':
            refs, snapshot = self._reference_list_snapshot('CCountry', country, native_type,
                                                          0x19d0, 0x19dc, 1024)
            snapshots.append(snapshot)
            for ref in refs:
                value = self.object(native_type, ref)
                raw = self.read(value+0x12c, 4)
                owner_type = struct.unpack('<i', raw)[0]
                value_snapshots.append((value+0x12c, raw))
                if owner_type == 0:
                    roles[ref] = {'role': 'country_design_collection_member', 'country': country,
                                  'reference': ref, 'owner_type': owner_type}
        else:
            colonies = self.country_colonies(country)
            if len(colonies) > 128:
                raise ValueError("Building membership colony budget exceeded")
            definitions = self._definition_addresses('CBuildingType')
            seen_districts, seen_zones, spent = set(), set(), 0
            for colony in colonies:
                if self.colony_owner(colony) != country:
                    raise ValueError("Building host Colony owner changed")
                districts, snapshot = self._reference_list_snapshot('CColony', colony, 'CDistrict',
                                                                    0x88, 0x94, 128, empty_slots=True)
                snapshots.append(snapshot)
                spent += 1+len(districts)
                if spent > 4096:
                    raise ValueError("Building membership traversal budget exceeded")
                for district in districts:
                    if district in seen_districts:
                        raise ValueError("District has ambiguous Colony membership")
                    seen_districts.add(district)
                    zones, snapshot = self._reference_list_snapshot('CDistrict', district, 'CZone',
                                                                   0x30, 0x3c, 32, empty_slots=True)
                    snapshots.append(snapshot)
                    spent += len(zones)
                    if spent > 4096:
                        raise ValueError("Building membership traversal budget exceeded")
                    for zone in zones:
                        if zone in seen_zones:
                            raise ValueError("Zone has ambiguous district membership")
                        seen_zones.add(zone)
                        buildings, snapshot = self._reference_list_snapshot('CZone', zone, 'CBuilding', 0x1a8, 0x1b4, 128)
                        snapshots.append(snapshot)
                        spent += len(buildings)
                        if spent > 4096:
                            raise ValueError("Building membership traversal budget exceeded")
                        for ref in buildings:
                            value = self.object('CBuilding', ref)
                            definition_raw = self.read(value+0x20, 8)
                            definition = struct.unpack('<Q', definition_raw)[0]
                            if definition not in definitions:
                                raise ValueError("Building definition is not in its current native database")
                            owner_raw = self.read(definition+0x18a0, 4)
                            owner_type = struct.unpack('<i', owner_raw)[0]
                            value_snapshots.extend(((value+0x20, definition_raw), (definition+0x18a0, owner_raw)))
                            if owner_type != 0:
                                continue
                            if ref in roles:
                                raise ValueError("Building has ambiguous zone membership")
                            roles[ref] = {'role': 'owned_colony_zone_building', 'country': country,
                                'reference': ref, 'colony': colony, 'district': district,
                                'zone': zone, 'owner_type': owner_type}
            if self.country_colonies(country) != colonies:
                raise ValueError("Building host Colony list changed during query")
            if self._definition_addresses('CBuildingType') != definitions:
                raise ValueError("Building definitions changed during query")
        for snapshot in snapshots:
            self._check_reference_snapshot(snapshot)
        if any(self.read(address, len(raw)) != raw for address, raw in value_snapshots):
            raise ValueError("Reference membership fields changed during query")
        for ref, role in roles.items():
            value = self.object(native_type, ref)
            if native_type == 'CBuilding':
                if self.colony_owner(role['colony']) != country or self.i32(self.u64(value+0x20)+0x18a0) != role['owner_type']:
                    raise ValueError("Building membership role changed during query")
            elif self.i32(value+0x12c) != role['owner_type']:
                raise ValueError("Design membership role changed during query")
        if self.object('CCountry', country) != actor:
            raise ValueError("Reference membership actor changed during query")
        return roles

    def reference_parameter_controls(self, command: dict) -> dict:
        """Known native validation bypasses stay disabled, not caller toggles."""
        controls = {}
        fields = command.get("population_fields", command.get("fields", ()))
        for query in REFERENCE_PARAMETER_CONTROLS:
            if command.get("is_valid") != self.layout.address(query["validator_rva"]):
                continue
            signature = bytes.fromhex(query["signature"])
            if not self._code_matches(query["rva"], signature):
                raise ValueError("Native validation-control branch signature changed")
            matches = [f for f in fields if f.get("linux_off") == query["offset"]
                       and f.get("kind") == query["kind"]]
            if len(matches) != 1:
                raise ValueError("Native validation-control field differs from SDK")
            controls[matches[0]["name"]] = {key: query[key] for key in
                                            ("kind", "value", "source", "rva")}
            controls[matches[0]["name"]]['rva'] = self.layout.address(query['rva'])
        return controls

    @discovery_query
    def definition_context_candidates(self, native_type, identity):
        """Definitions of actual typed members, not a global definition pool."""
        if native_type not in DEFINITION_CONTEXT_QUERIES:
            raise ValueError("Definition context relation not recovered")
        self.refresh()
        query = DEFINITION_CONTEXT_QUERIES[native_type]
        for evidence in query['signatures']:
            signature = bytes.fromhex(evidence['signature'])
            if not self._code_matches(evidence['rva'], signature):
                raise ValueError("Definition context query signature changed")
        definitions = self.definitions(native_type)
        addresses = set(definitions.values())
        refs, snapshot = self._reference_list_snapshot(query['context_type'], identity,
            query['member_type'], query['data_offset'], query['count_offset'], query['limit'])
        values, fields = {}, []
        backlink_offset = self.layout.pop_job_colony_offset
        for ref in refs:
            member = self.object(query['member_type'], ref)
            raw = self.read(member+query['definition_offset'], 8)
            definition = struct.unpack('<Q', raw)[0]
            backlink = self.read(member+backlink_offset, 4)
            if struct.unpack('<I', backlink)[0] != identity:
                raise ValueError("Definition member belongs to another context")
            if definition not in addresses:
                raise ValueError("Member definition is not in its current native database")
            if definition in values:
                raise ValueError("Ambiguous definition members in native context")
            values[definition] = ref
            fields.extend(((member+query['definition_offset'], raw), (member+backlink_offset, backlink)))
        if self.definitions(native_type) != definitions:
            raise ValueError("Definition context changed during query")
        self._check_reference_snapshot(snapshot)
        if any(self.read(address, len(raw)) != raw for address, raw in fields):
            raise ValueError("Definition context changed during query")
        return {key: {'kind': 'current_native_member_definition', 'definition_type': native_type,
            'definition_key': key, 'context_type': query['context_type'], 'context_reference': identity,
            'member_type': query['member_type'], 'member_reference': values[address],
            'query_rva': self.layout.address(query['signatures'][0]['rva'])}
            for key, address in definitions.items() if address in values}

    @discovery_query
    def script_state(self, knowledge, references):
        """Current scalar/string/ref facts from exact typed Serializer evidence.

        Containers, effects and ambiguous fields are not interpreted. Missing
        technologies/other unrecovered sets remain UNKNOWN, never empty sets.
        """
        from collections import Counter

        from .script_facts import Fact, ObjectRef, World

        self.refresh()
        values = tuple(dict.fromkeys(references))
        if len(values) > 1024:
            raise ValueError('Script-state projection exceeds object budget')
        output, gaps = World(), []
        verified = set()
        widths = {'u8':(1,False), 'bool':(1,False), 'i32':(4,True), 'u32':(4,False),
                  'i64':(8,True), 'u64':(8,False), 'ref':(4,False)}
        for typ, identity in values:
            ref = ObjectRef(typ,identity)
            target = self.object(typ,identity)
            output.facts[ref] = {}
            projection = knowledge.document.get('object_projections', {}).get(typ)
            if projection is None:
                gaps.append({'type':typ,'reason':'typed_serializer_projection_unrecovered'})
                continue
            signature = projection['serializer_rva'], projection['size'], projection['sha256']
            if signature not in verified:
                if (not 0 < signature[1] <= 65536 or hashlib.sha256(
                        self.read(self.base+signature[0],signature[1])).hexdigest() != signature[2]):
                    raise ValueError('Native fact Serializer signature changed')
                verified.add(signature)
            fields = projection['fields']
            names = Counter(field.get('name') for field in fields)
            snapshots, strings = [], []
            for field in fields:
                name, kind, offset = field.get('name'), field.get('kind'), field.get('linux_off')
                if (not name or names[name] != 1 or field.get('confidence') != 'direct_dataflow'
                        or type(offset) is not int or not 0 <= offset <= 65535):
                    continue
                try:
                    link = None
                    if kind == 'string':
                        if field.get('indirect'):
                            raw = self.read(target+offset,8)
                            pointer = struct.unpack('<Q',raw)[0]
                            key_offset = field.get('pointer_key_offset')
                            if type(key_offset) is not int or not 0 <= key_offset <= 4096:
                                continue
                            address = pointer+key_offset
                            snapshots.append((target+offset,raw))
                        else:
                            address = target+offset
                        value = self.cstring(address)
                        strings.append((address,value))
                    elif kind in widths:
                        width, signed = widths[kind]
                        mask = field.get('bit_mask',0)
                        if type(mask) is not int or not 0 <= mask <= 0xffffffff:
                            continue
                        if kind == 'bool' and mask > 255:
                            width = 4
                        raw = self.read(target+offset,width)
                        value = int.from_bytes(raw,'little',signed=signed)
                        snapshots.append((target+offset,raw))
                        if kind == 'bool':
                            if not mask and value not in (0,1):
                                raise ValueError('Noncanonical serialized bool')
                            value = bool(value & mask) if mask else bool(value)
                        elif kind == 'ref':
                            target_type = field.get('ref')
                            if value == 0xffffffff or not target_type:
                                continue
                            self.object(target_type,value)
                            link = ObjectRef(target_type,value)
                    else:
                        continue
                    source = 'native_serializer:'+typ+':'+str(projection['serializer_rva'])+':'+str(offset)
                    output.facts[ref][name] = Fact(value,source)
                    if link is not None:
                        output.links[ref,name] = link
                except (ValueError,KeyError,OSError) as error:
                    gaps.append({'type':typ,'field':name,'reason':str(error)})
            if (self.object(typ,identity) != target
                    or any(self.read(address,len(raw)) != raw for address,raw in snapshots)
                    or any(self.cstring(address) != value for address,value in strings)):
                raise ValueError('Native script-state facts changed during query')
        return output, gaps

    def check_reference_parameters(self, class_name: str, bindings, *, parameter_witness=None) -> None:
        commands = [c for c in self.sdk["commands"] if c["class"] == class_name]
        if len(commands) != 1:
            raise ValueError("No unique SDK Command for reference-role checks")
        fields = {b.field: b for b in bindings}
        for name, control in self.reference_parameter_controls(commands[0]).items():
            binding = fields.get(name)
            if binding is None or binding.storage_kind != control["kind"] or binding.value != control["value"]:
                raise ValueError("Native validation bypass is outside the supported invocation scope")
        if parameter_witness is not None:
            from .native_candidates import native_candidate_bindings
            recipe,snapshot,witness = parameter_witness
            if recipe.command != commands[0]['token_name']:
                raise ValueError('Parameter witness differs from the exact SDK Command')
            caller = {f.name:witness.values[f.name] for f in recipe.fields if f.source=='caller'}
            verified = native_candidate_bindings(witness,recipe,snapshot,caller_values=caller)
            fields = {b.field:b for b in bindings}
            if len(verified) != len(fields) or len(bindings) != len(fields):
                raise ValueError('Parameter witness does not cover the full invocation')
            for binding in verified:
                current = fields.get(binding.field)
                if (current is None or any(getattr(current,key) != getattr(binding,key)
                        for key in ('storage_kind','value','text_value','reference_ids'))
                        or binding.storage_kind in {'ref','reference_array'} and current.reference_type != binding.reference_type
                        or binding.storage_kind == 'definition_pointer' and current.reference_type
                           and current.reference_type != binding.reference_type):
                    raise ValueError('Parameter witness differs from the invocation bindings')
            return
        buildings = [b for b in bindings if b.storage_kind in {'ref', 'reference_array'}
                     and b.reference_type == 'CBuilding']
        if buildings:
            countries = [b for b in bindings if b.storage_kind == 'ref' and b.reference_type == 'CCountry']
            colonies = [b for b in bindings if b.storage_kind == 'ref' and b.reference_type == 'CColony']
            if len(countries) != 1 or len(colonies) != 1:
                raise ValueError("Building context requires one recovered Country and Colony input")
            roles = self.reference_role_candidates('CBuilding', countries[0].value)
            refs = tuple(ref for b in buildings for ref in
                         (b.reference_ids if b.storage_kind == 'reference_array' else (b.value,)))
            if not refs or any(ref not in roles or roles[ref]['colony'] != colonies[0].value for ref in refs):
                raise ValueError("Building does not belong to the supplied Colony context")
        definitions = []
        metadata = commands[0].get('population_fields', commands[0].get('fields', ()))
        for binding in bindings:
            if binding.storage_kind != 'definition_pointer':
                continue
            matches = [field for field in metadata if field['name'] == binding.field]
            if len(matches) != 1 or not matches[0].get('definition_type'):
                if binding.reference_type in DEFINITION_CONTEXT_TYPES:
                    raise ValueError('Definition has no unique SDK type')
                continue  # Other native Providers retain their existing typed checks.
            typ = matches[0]['definition_type']
            # The existing native codec echoes reference_type only for refs;
            # definition keys are resolved by the exact generated SDK field.
            if binding.reference_type and binding.reference_type != typ:
                raise ValueError('Definition binding differs from its SDK type')
            if typ in DEFINITION_CONTEXT_TYPES:
                definitions.append((binding, typ))
        cache = {}
        for binding, typ in definitions:
            context_type = DEFINITION_CONTEXT_QUERIES[typ]['context_type']
            parents = [b for b in bindings if b.storage_kind == 'ref' and b.reference_type == context_type]
            if len(parents) != 1:
                raise ValueError("Definition requires one recovered native context input")
            key = typ, parents[0].value
            if key not in cache:
                cache[key] = self.definition_context_candidates(*key)
            if binding.text_value not in cache[key]:
                raise ValueError("Definition is not a current member of the supplied native context")

    def colony_owner(self, identity: int) -> int:
        """Project the native Planet/Ship carrier owner without calling it."""
        self.refresh()
        for key in ("getter", "lookup"):
            query = COLONY_CARRIER_QUERY[key]
            signature = bytes.fromhex(query["signature"])
            if not self._code_matches(query["rva"], signature):
                raise ValueError("Colony carrier query signature changed")
        colony = self.object("CColony", identity)
        raw = self.read(colony+0xf70, 8)
        reference, tag = struct.unpack_from("<I", raw)[0], raw[4]
        if tag >= len(COLONY_CARRIER_QUERY["variants"]):
            raise ValueError("Colony carrier variant is not recovered")
        variant = COLONY_CARRIER_QUERY["variants"][tag]
        if self.u64(self.base+self.layout.address(86424056)+8*tag) != self.base+self.layout.address(variant["visitor_rva"]):
            raise ValueError("Colony carrier variant dispatch changed")
        for stem in ("visitor", "owner"):
            signature = bytes.fromhex(variant[stem+"_signature"])
            if not self._code_matches(variant[stem+"_rva"], signature):
                raise ValueError("Colony carrier implementation signature changed")
        carrier = self.object(variant["type"], reference)
        interface = carrier+variant["interface_offset"]
        vptr = self.base+self.layout.address(variant["vptr_rva"])
        if (self.u64(interface) != vptr or self.u64(vptr+0x60) != self.base+self.layout.address(variant["owner_rva"])):
            raise ValueError("Colony carrier owner virtual implementation changed")
        if tag == 0:
            owner = self.u32(interface+0xb0)
            owner_address = interface+0xb0
        else:
            fleet_ref = self.u32(carrier+0x9c0)
            fleet = self.object("CFleet", fleet_ref)
            signature = bytes.fromhex("8b874c040000c3")
            if not self._code_matches(0x2917940, signature):
                raise ValueError("Fleet owner getter signature changed")
            owner_address = fleet+0x44c
            owner = self.u32(owner_address)
            if self.object("CFleet", fleet_ref) != fleet or self.u32(carrier+0x9c0) != fleet_ref:
                raise ValueError("Colony carrier Fleet changed during query")
        self.object("CCountry", owner)
        if identity not in self.country_colonies(owner):
            raise ValueError("Carrier owner does not list this Colony")
        if tag == 1 and (self.object("CFleet", fleet_ref) != fleet
                or self.u32(carrier+0x9c0) != fleet_ref):
            raise ValueError("Colony carrier Fleet changed during query")
        if (self.object("CColony", identity) != colony or self.read(colony+0xf70, 8) != raw
                or self.object(variant["type"], reference) != carrier
                or self.u64(interface) != vptr or self.u64(vptr+0x60) != self.base+self.layout.address(variant["owner_rva"])
                or self.u32(owner_address) != owner):
            raise ValueError("Colony carrier owner changed during query")
        return owner

    def queue_items(self, identity: int) -> tuple[int, ...]:
        """Full refs from the typed queue array, not its paying-Country field."""
        self.refresh()
        signature = bytes.fromhex("8b4f2cb8ffffffff85c97e22488b7f208b760831d2662e0f1f84000000000090393497740a4883c2014839d175f2c389d0c3")
        if not self._code_matches(35093344, signature):
            raise ValueError("Construction queue member query signature changed")
        queue = self.object("CConstructionQueue", identity)
        count, data = self.i32(queue+0x2c), self.u64(queue+0x20)
        if not 0 <= count <= 1024:
            raise ValueError("Construction queue exceeds member query budget")
        raw = self.read(data,count*4) if count else b""
        refs = tuple(item[0] for item in struct.iter_unpack("<I",raw))
        if len(set(refs)) != count:
            raise ValueError("Duplicate construction queue members")
        for reference in refs:
            item = self.object("CConstructionQueueItem",reference)
            if self.u32(item+0x20) != identity:
                raise ValueError("Construction queue member backlink changed")
        if (self.object("CConstructionQueue",identity) != queue or self.i32(queue+0x2c) != count
                or self.u64(queue+0x20) != data or (count and self.read(data,count*4) != raw)):
            raise ValueError("Construction queue changed during query")
        return refs

    @discovery_query
    def references(self,native_type: str, *, limit=32) -> tuple[int,...]:
        if not 1<=limit<=256:raise ValueError("Unbounded object enumeration")
        matches=[d for d in self.sdk["object_databases"] if d["class"]==native_type]
        if len(matches)!=1:raise ValueError("No unique recovered object database")
        db=matches[0];database=self.u64(self.base+db["database_rva"])
        count=self.u32(database+0x20);entries=self.u64(database+0x18)
        if count>65536:raise ValueError("Object enumeration exceeds slot budget")
        null=self.u64(self.base+db["null_rva"]);result=[]
        for slot in range(count):
            value=self.u64(entries+16*slot+8)
            if value in (0,null):continue
            identity=self.u32(value+db["id_offset"])
            if identity&0xffffff!=slot or self.object(native_type,identity)!=value:continue
            result.append(identity)
            if len(result)==limit:break
        if self.u64(self.base+db["database_rva"])!=database or self.u32(database+0x20)!=count or self.u64(database+0x18)!=entries:
            raise ValueError("Object database changed during enumeration")
        return tuple(result)

    def cstring(self, address: int) -> str:
        # Exact ELF getters: GetSize @0x4250220, GetTCharPtr @0x424f8b0.
        if (not self._code_matches(0x4250220, bytes.fromhex("8b4718c3"))
                or not self._code_matches(0x424f8b0, bytes.fromhex("488b4710c3"))):
            raise ValueError("CString getter signature changed")
        length = self.i32(address+0x18)
        if not 0 <= length <= 512:
            raise ValueError("Unbounded live definition key")
        return self.read(self.u64(address+0x10),length).decode("utf-8") if length else ""

    @discovery_query
    def definitions(self, native_type: str, *, database_rva: int | None = None) -> dict[str, int]:
        matches = [db for db in self.sdk["definition_databases"] if db["class"] == native_type]
        if (not 1 <= len(matches) <= 16 or (database_rva is not None
                and sum(db["database_rva"] == database_rva for db in matches) != 1)):
            raise ValueError("No unique recovered definition database/domain")
        values, selected, total = {}, {}, 0
        for db in matches:
            database = self.u64(self.base+db["database_rva"])
            count = self.i32(database+db["count_offset"])
            total += count
            if count < 0 or total > 4096:
                raise ValueError("Definition enumeration exceeds budget")
            data = self.u64(database+db["data_offset"])
            null = self.u64(self.base+db["null_rva"])
            local = {}
            for i in range(count):
                value = self.u64(data+8*i)
                if value in (0,null): continue
                key = self.cstring(value+db["key_offset"])
                if not key: continue
                if key in local or (key in values and values[key] != value):
                    raise ValueError("Ambiguous live definition key")
                local[key] = value
            if (self.u64(self.base+db["database_rva"]) != database
                    or self.i32(database+db["count_offset"]) != count
                    or self.u64(database+db["data_offset"]) != data):
                raise ValueError("Definition database changed during query")
            values.update(local)
            if db["database_rva"] == database_rva:
                selected = local
        # Match the shared Builder: aliases may name the same native object,
        # but the same key cannot resolve to two different live definitions.
        return values if database_rva is None else selected

    def resources(self, country: int) -> dict[str, int]:
        self.refresh()
        owner = self.object("CCountry",country)
        module = self.u64(owner+0x2a50)
        # Exact ELF CCountry::GetResource and the standard module's
        # BuildResourceTable/SetResources establish this path. No virtual call.
        if (self.u64(module) != self.base+self.layout.address(86313576+16) or self.u64(module+0x10) != owner
                or self.u64(self.u64(module)+0x98) != self.base+self.layout.address(0x24f04c0)):
            raise ValueError("Unsupported economy module implementation")
        table = self.u64(module+0x28)
        count, data = self.i32(table+0xc), self.u64(table)
        if not 0 <= count <= 4096:
            raise ValueError("Resource table exceeds query budget")
        raw = self.read(data,count*8)
        values = {}
        for key, definition in self.definitions("CStrategicResource").items():
            index = self.i32(definition+0x18)
            if 0 <= index < count:
                values[key] = struct.unpack_from("<q",raw,index*8)[0]
        if self.object("CCountry",country) != owner:
            raise ValueError("Country identity changed during query")
        return values

    def market_currency(self) -> str:
        # GetCurrency loads the current NDefines CString, then resolves it in
        # the native resource DB. Content Mods can change this key, not the ABI.
        signature = bytes.fromhex("488d056985a003488b38488d35978ea203e9baa93200")
        if not self._code_matches(0x1d4bd30, signature):
            raise ValueError("Native market currency getter signature changed")
        key_rva = self.layout.address(0x5774bd8)
        key = self.cstring(self.base+key_rva)
        if key not in self.definitions("CStrategicResource"):
            raise ValueError("Native market currency is not a current resource")
        return key

    def market_trade_terms(self, resource, lots):
        from .market_intent import (
            AMOUNT_RVA,
            AMOUNT_SIGNATURE,
            amount_terms,
            market_action,
        )

        market_action('buy', resource, lots)
        self.refresh()
        if not self._code_matches(AMOUNT_RVA, AMOUNT_SIGNATURE):
            raise ValueError('Native immediate-trade amount signature changed')
        definitions = self.definitions('CStrategicResource')
        if resource not in definitions:
            raise ValueError('Resource is absent from the current native definition database')
        address = definitions[resource]
        raw = self.read(address+0x158, 8)
        currency = self.market_currency()
        if resource == currency:
            raise ValueError('Market resource equals the current market currency')
        result = amount_terms(resource, lots, struct.unpack('<q', raw)[0], currency)
        if (self.definitions('CStrategicResource').get(resource) != address
                or self.read(address+0x158, 8) != raw):
            raise ValueError('Native market definition changed during query')
        return result

    @discovery_query
    def country_colonies(self, country: int) -> tuple[int, ...]:
        # Reuse the version profile's native producer query and serializer
        # evidence (CCountry::WriteMembers @0x233b8fd), not save slot indices.
        return self._country_references(country, "CColony", 0x2690, 0x269c)

    def construction_positions(self, country):
        """Exact selector positions used by BuildingCandidate, not legality proofs.

        Reuse its typed database and existing signature-checked read-only access.
        Null definition slots stay in the index arithmetic.
        """
        self.refresh()
        db = REFERENCE_MEMBERSHIP_DEFINITIONS['CBuildingType']
        self._definition_addresses('CBuildingType')
        owner = self.u64(self.base+self.layout.address(db['database_rva']))
        count, data = self.i32(owner+db['count_offset']), self.u64(owner+db['data_offset'])
        if not 0 <= count <= 4096:
            raise ValueError('Construction definition budget exceeded')
        raw = self.read(data,count*8) if count else b''
        colonies = self.country_colonies(country)
        if count * len(colonies) > 65536:
            raise ValueError('Construction position budget exceeded')
        result = []
        for t, (address,) in enumerate(struct.iter_unpack('<Q', raw)):
            key = self.cstring(address+0x10) if address else ''
            if not key:
                continue
            result.extend({'index':t*len(colonies)+c, 'building':key, 'colony':colony}
                          for c,colony in enumerate(colonies))
        if (self.country_colonies(country) != colonies or self.u64(self.base+self.layout.address(db['database_rva'])) != owner
                or self.i32(owner+db['count_offset']) != count or self.u64(owner+db['data_offset']) != data
                or (count and self.read(data,count*8) != raw)):
            raise ValueError('Construction selector domain changed')
        return result

    def restricted_systems(self, country: int) -> tuple[int, ...]:
        # AddRestrictedSystem/RemoveRestrictedSystem both use this ref array.
        signature = bytes.fromhex("504989f08bb72c27000085f67e29488b9720270000")
        if not self._code_matches(0x23b09b0, signature):
            raise ValueError("Native restricted-system setter signature changed")
        return self._country_references(country, "CGalacticObject", 0x2720, 0x272c)

    def _country_references(self, country, native_type, data_offset, count_offset):
        self.refresh()
        owner = self.object("CCountry", country)
        count, data = self.i32(owner+count_offset), self.u64(owner+data_offset)
        if not 0 <= count <= 4096:
            raise ValueError("Country reference list exceeds query budget")
        raw = self.read(data, count*4) if count else b""
        identities = tuple(value[0] for value in struct.iter_unpack("<I", raw))
        if len(set(identities)) != count:
            raise ValueError("Duplicate country references")
        for identity in identities:
            self.object(native_type, identity)
        if (self.object("CCountry", country) != owner or self.i32(owner+count_offset) != count
                or self.u64(owner+data_offset) != data or (count and self.read(data, count*4) != raw)):
            raise ValueError("Country reference list changed during query")
        return identities

    def colony_designation(self, identity: int) -> dict:
        self.refresh()
        # SetManualDesignation stores the manual pointer at +0x108, then
        # copies it into effective +0x100. We only read these proven members.
        signature = bytes.fromhex("4156534883ec384889fb4889b708010000")
        if not self._code_matches(0x287ad10, signature):
            raise ValueError("Native designation setter signature changed")
        colony = self.object("CColony", identity)
        raw = self.read(colony+0x100, 16)
        effective, manual = struct.unpack("<QQ", raw)
        definitions = {v: k for k, v in self.definitions("CColonyType").items()}
        database = next(db for db in self.sdk["definition_databases"] if db["class"] == "CColonyType")
        null = self.u64(self.base+database["null_rva"])
        if effective not in definitions or (manual != null and manual not in definitions):
            raise ValueError("Colony designation is not a current native definition")
        if self.object("CColony", identity) != colony or self.read(colony+0x100, 16) != raw:
            raise ValueError("Colony designation changed during query")
        return {"colony": identity, "effective": definitions[effective],
                "manual": None if manual == null else definitions[manual]}

    def fleet_templates(self, country: int) -> tuple[int, ...]:
        # Command::Execute selects the country's embedded manager at +0x2558;
        # native CreateNewEmptyTemplate inserts refs into manager +0x10/+0x1c.
        if (not self._code_matches(0x4323f3a, bytes.fromhex("480558250000"))
                or not self._code_matches(0x2a1b0b0, bytes.fromhex("55535089f54889fb"))):
            raise ValueError("Native fleet-template manager signature changed")
        return self._country_references(country, "CFleetTemplate", 0x2568, 0x2574)

    def fleet_template_state(self, identity: int) -> dict:
        self.refresh()
        # IsEmpty, RemoveTemplate and SetIsEditedByHuman establish these
        # scalar members. No owning design entries are dereferenced.
        signatures = ((0x2a183d0, "48635734b0014885d2"),
                      (0x2a1b6b0, "804a1802"),
                      (0x2a18510, "4088b798000000c3"))
        for rva, signature in signatures:
            expected = bytes.fromhex(signature)
            if not self._code_matches(rva, expected):
                raise ValueError("Native fleet-template scalar signature changed")
        template = self.object("CFleetTemplate", identity)
        if self.u64(template) != self.base+self.layout.address(86457936+16):
            raise ValueError("Fleet-template vtable changed")
        flags = self.read(template+0x18, 1)[0]
        count, human = self.i32(template+0x34), self.read(template+0x98, 1)[0]
        if not 0 <= count <= 4096 or human not in (0, 1):
            raise ValueError("Invalid fleet-template scalar values")
        if (self.object("CFleetTemplate", identity) != template
                or self.read(template+0x18, 1)[0] != flags
                or self.i32(template+0x34) != count or self.read(template+0x98, 1)[0] != human):
            raise ValueError("Fleet-template state changed during query")
        return {"fleet_template_id":identity,"flags":flags,"design_entries":count,
                "is_edited_by_human":bool(human),"marked_for_removal":bool(flags & 2)}

    def country_traditions(self, country: int, *, ascension_perks: bool = False) -> tuple[str, ...]:
        self.refresh()
        # Both paths call ActivateTradition with different embedded arrays.
        if (not self._code_matches(0x22af946, bytes.fromhex("498db7c82f0000"))
                or not self._code_matches(0x23b0143, bytes.fromhex("488db7e02f0000"))):
            raise ValueError("Native tradition array selector signature changed")
        offset = 0x2fe0 if ascension_perks else 0x2fc8
        owner = self.object("CCountry", country)
        count, data = self.i32(owner+offset+0x14), self.u64(owner+offset+8)
        if not 0 <= count <= 4096:
            raise ValueError("Country tradition list exceeds query budget")
        raw = self.read(data, count*8) if count else b""
        definitions = {v:k for k,v in self.definitions("CTraditionType").items()}
        pointers = tuple(value[0] for value in struct.iter_unpack("<Q", raw))
        if len(set(pointers)) != count or any(value not in definitions for value in pointers):
            raise ValueError("Country traditions contain duplicate or unresolved definitions")
        if (self.object("CCountry", country) != owner or self.i32(owner+offset+0x14) != count
                or self.u64(owner+offset+8) != data or (count and self.read(data, count*8) != raw)):
            raise ValueError("Country traditions changed during query")
        return tuple(definitions[value] for value in pointers)

    def country_ai_needs_stations(self, country: int) -> bool:
        self.refresh()
        # Execute gets this Country's AI; SetNeedsStations replaces bit 0x02.
        signatures=((0x26f8a90,"8b874805000083e0fd8d0470898748050000c3"),
                    (0x22ad90a,"488bb9d81a0000"))
        for rva,signature in signatures:
            expected=bytes.fromhex(signature)
            if not self._code_matches(rva, expected):
                raise ValueError("Native AI station setter signature changed")
        owner=self.object("CCountry",country)
        ai=self.u64(owner+0x1ad8)
        if self.u64(ai)!=self.base+self.layout.address(0x5265338+16):
            raise ValueError("Unsupported Country AI implementation")
        raw=self.read(ai+0x548,4)
        if self.object("CCountry",country)!=owner or self.u64(owner+0x1ad8)!=ai or self.read(ai+0x548,4)!=raw:
            raise ValueError("Country AI state changed during query")
        return bool(struct.unpack("<I",raw)[0]&2)

    def scalar_effect(self, candidate, *, parameter_witness=None):
        spec = SCALAR_EFFECTS[candidate.command_name]
        self.refresh()
        for signature in spec["signatures"]:
            expected = bytes.fromhex(signature["hex"])
            if not self._code_matches(signature["rva"], expected):
                raise ValueError("Native scalar effect signature changed")
        fields = {binding.field: binding for binding in candidate.bindings}
        identity = fields[spec["object_field"]].value
        if spec["object_type"] == "CCountry" and identity != candidate.actor_country_id:
            raise ValueError("Scalar effect belongs to another invocation actor")
        if spec["object_type"] == "CColony" and identity not in self.country_colonies(candidate.actor_country_id):
            raise ValueError("Scalar effect colony is not owned by invocation actor")
        if spec["object_type"] == "CBuilding":
            self.check_reference_parameters(candidate.class_name, candidate.bindings,parameter_witness=parameter_witness)
        owner = self.object(spec["object_type"], identity)
        value = self.u64(owner + spec["indirect"]) if "indirect" in spec else owner
        if "vtable" in spec and self.u64(value) != self.base + self.layout.address(spec["vtable"]):
            raise ValueError("Unsupported scalar effect object implementation")
        raw = self.read(value + spec["offset"], spec["width"])
        source = fields[spec["source_field"]] if spec["source_field"] else None
        if source is not None and (source.storage_kind != "bool" or source.value not in (0, 1)):
            raise ValueError("Scalar effect expected a canonical bool input")
        if (self.object(spec["object_type"], identity) != owner
                or self.read(value + spec["offset"], spec["width"]) != raw
                or ("indirect" in spec and self.u64(owner + spec["indirect"]) != value)):
            raise ValueError("Scalar effect object changed during snapshot")
        return {"kind":"scalar_bit", "value":bool(int.from_bytes(raw,"little") & spec["mask"]),
                "desired":None if source is None else bool(source.value),
                "object_type":spec["object_type"], "object_ref":identity}
