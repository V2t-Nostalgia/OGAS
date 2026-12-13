"""Immutable military observations, strategic intent, and operation plans.

The map is built only from explicit, observed hyperlane neighbors. Fleet
position, control, and hostile power are independent observations: arrival does
not establish control, and an unknown hostile object is not silently promoted
to a known zero.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .errors import MilitaryError


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise MilitaryError(f"{name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise MilitaryError(f"{name} must be an integer") from error


def _float(value: Any, name: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool):
        raise MilitaryError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise MilitaryError(f"{name} must be a finite number") from error
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise MilitaryError(f"{name} must be finite and >= {minimum}")
    return number


def _ids(values: Iterable[Any], name: str) -> tuple[int, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raise MilitaryError(f"{name} must be an array of system identifiers")
    result = tuple(_int(value, name) for value in values)
    if len(set(result)) != len(result):
        raise MilitaryError(f"{name} must not contain duplicates")
    return result


class GroupRole(str, Enum):
    ASSAULT = "ASSAULT"
    FOLLOW_ON = "FOLLOW_ON"


class CampaignDirection(str, Enum):
    ADVANCE = "advance"
    WITHDRAW = "withdraw"
    HOLD = "hold"


SUPPORTED_CAMPAIGN_DIRECTIONS = frozenset({CampaignDirection.ADVANCE})


def campaign_direction(value: Any = CampaignDirection.ADVANCE) -> CampaignDirection:
    if isinstance(value, CampaignDirection):
        return value
    if not isinstance(value, str):
        raise MilitaryError("direction must be advance, withdraw, or hold")
    try:
        return CampaignDirection(value.strip().lower())
    except ValueError as error:
        raise MilitaryError("direction must be advance, withdraw, or hold") from error


class GroupOperationalState(str, Enum):
    READY = "READY"
    MANEUVERING = "MANEUVERING"
    INCAPACITATED = "INCAPACITATED"
    SUCCESSION = "SUCCESSION"


class TaskRole(str, Enum):
    ASSAULT = "ASSAULT"
    FLANK = "FLANK"
    REAR = "REAR"
    DEFEND = "DEFEND"


class CommandKind(str, Enum):
    MOVE = "MOVE"
    ATTACK = "ATTACK"
    HOLD = "HOLD"


class CommandState(str, Enum):
    DESIRED = "DESIRED"
    RESERVED = "RESERVED"
    ACCEPTED = "ACCEPTED"
    ACCEPTED_PENDING = "ACCEPTED_PENDING"
    ARRIVED = "ARRIVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"
    ORPHANED = "ORPHANED"


@dataclass(frozen=True)
class ObservedGraph:
    """Directed adjacency copied from observed hyperlanes.

    A reversed edge is not added when the game observation only contains one
    direction. This makes missing or filtered evidence visible as a missing
    route instead of a fabricated shortcut.
    """

    edges: Mapping[int, tuple[int, ...]]
    system_names: Mapping[int, str] = field(default_factory=dict)
    blocked: frozenset[int] = frozenset()
    edge_source: str = "observed_hyperlane_neighbors"

    def __post_init__(self) -> None:
        if not isinstance(self.edges, Mapping):
            raise MilitaryError("graph edges must be a mapping")
        normalized: dict[int, tuple[int, ...]] = {}
        for raw_source, raw_targets in self.edges.items():
            source = _int(raw_source, "graph source")
            if isinstance(raw_targets, (str, bytes)):
                raise MilitaryError("graph targets must be an array")
            targets = tuple(_int(value, "graph target") for value in raw_targets)
            if source in targets or len(set(targets)) != len(targets):
                raise MilitaryError("graph edges must be distinct and non-self")
            normalized[source] = targets
        for targets in list(normalized.values()):
            for target in targets:
                normalized.setdefault(target, ())
        blocked = frozenset(_int(value, "blocked system") for value in self.blocked)
        if not blocked <= set(normalized):
            raise MilitaryError("blocked system is absent from graph")
        object.__setattr__(self, "edges", normalized)
        object.__setattr__(self, "blocked", blocked)

    @classmethod
    def from_system_rows(
        cls,
        rows: Sequence[Mapping[str, Any]],
        *,
        blocked: Iterable[int] = (),
        source: str = "observed_hyperlane_neighbors",
    ) -> ObservedGraph:
        edges: dict[int, list[int]] = {}
        names: dict[int, str] = {}
        for row in rows:
            if not isinstance(row, Mapping):
                raise MilitaryError("system observation must be an object")
            system_id = _int(row.get("system_id"), "system_id")
            if system_id in edges:
                raise MilitaryError(f"duplicate system {system_id}")
            neighbors = row.get("hyperlane_neighbors") or ()
            if isinstance(neighbors, (str, bytes)):
                raise MilitaryError("hyperlane_neighbors must be an array")
            edges[system_id] = []
            for value in neighbors:
                neighbor = _int(value, "hyperlane_neighbor")
                if neighbor != system_id and neighbor not in edges[system_id]:
                    edges[system_id].append(neighbor)
            label = (
                row.get("display_name")
                or row.get("display_name_hint")
                or row.get("name_key")
            )
            if label:
                names[system_id] = str(label)
        for targets in list(edges.values()):
            for target in targets:
                edges.setdefault(target, [])
        return cls(
            {key: tuple(sorted(value)) for key, value in edges.items()},
            names,
            frozenset(int(value) for value in blocked),
            source,
        )

    @property
    def nodes(self) -> frozenset[int]:
        return frozenset(self.edges)

    def neighbors(self, system_id: int) -> tuple[int, ...]:
        return tuple(self.edges.get(int(system_id), ()))

    def has_edge(self, source: int, target: int) -> bool:
        return int(target) in self.edges.get(int(source), ())

    def shortest_path(
        self,
        start: int,
        end: int,
        *,
        allowed: Iterable[int] | None = None,
    ) -> tuple[int, ...] | None:
        start, end = int(start), int(end)
        if start not in self.edges or end not in self.edges:
            return None
        if start in self.blocked or end in self.blocked:
            return None
        allowed_set = None if allowed is None else {int(value) for value in allowed}
        if allowed_set is not None and (
            start not in allowed_set or end not in allowed_set
        ):
            return None
        queue: list[tuple[int, ...]] = [(start,)]
        seen = {start}
        while queue:
            current = queue.pop(0)
            if current[-1] == end:
                return current
            for neighbor in sorted(self.edges[current[-1]]):
                if neighbor in seen or neighbor in self.blocked:
                    continue
                if allowed_set is not None and neighbor not in allowed_set:
                    continue
                seen.add(neighbor)
                queue.append((*current, neighbor))
        return None

    def distance(self, start: int, end: int) -> float:
        route = self.shortest_path(start, end)
        return float(len(route) - 1) if route else float("inf")

    def validate_route(self, route: Sequence[int]) -> tuple[int, ...]:
        values = tuple(int(value) for value in route)
        if not values:
            raise MilitaryError("route must not be empty")
        if any(node not in self.edges or node in self.blocked for node in values):
            raise MilitaryError("route contains an unknown or blocked system")
        if any(
            not self.has_edge(left, right) for left, right in itertools.pairwise(values)
        ):
            raise MilitaryError(
                "route contains a hyperlane not present in the observation"
            )
        return values

    def candidates(self, route: Sequence[int]) -> frozenset[int]:
        validated = self.validate_route(route)
        result = set(validated)
        for node in validated:
            result.update(self.edges[node])
        return frozenset(result - self.blocked)

    def to_dict(self) -> dict[str, Any]:
        return {
            "edges": [
                {"source": source, "target": target}
                for source in sorted(self.edges)
                for target in self.edges[source]
            ],
            "system_names": {
                str(key): value for key, value in sorted(self.system_names.items())
            },
            "blocked": sorted(self.blocked),
            "edge_source": self.edge_source,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> ObservedGraph:
        raw_edges = value.get("edges", ())
        edges: dict[int, list[int]] = {}
        if isinstance(raw_edges, Mapping):
            for source, targets in raw_edges.items():
                edges[int(source)] = [int(target) for target in targets]
        else:
            for row in raw_edges:
                source = int(row["source"])
                target = int(row["target"])
                edges.setdefault(source, []).append(target)
                edges.setdefault(target, [])
        names = {
            int(key): str(label)
            for key, label in (value.get("system_names") or {}).items()
        }
        return cls(
            {key: tuple(values) for key, values in edges.items()},
            names,
            frozenset(int(v) for v in value.get("blocked", ())),
            str(value.get("edge_source") or "observed_hyperlane_neighbors"),
        )


@dataclass(frozen=True)
class CombatGroupEligibility:
    status: str
    planning_allowed: bool
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "planning_allowed": self.planning_allowed,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class FleetState:
    fleet_id: int
    system_id: int | None
    power: float
    available: bool
    in_transit: bool = False
    manual: bool = False
    alive: bool = True
    needs_repair: bool = False
    can_move: bool | None = None
    can_attack: bool | None = None
    target_system_id: int | None = None
    movement_state: str = ""
    name: str | None = None
    remaining_route: tuple[int, ...] = ()
    source: str = "fleet_profile"
    ship_class: str | None = None
    mobile: bool | None = None
    valid_for_combat: bool | None = None
    stationary_installation: bool = False
    availability_reasons: tuple[str, ...] = ()

    @property
    def combat_group_eligibility(self) -> CombatGroupEligibility:
        """Qualify planning membership, independently of current Native legality.

        An observed combat fleet with missing movement proof may be planned,
        but remains UNKNOWN and cannot supply a callable move. Missing category
        evidence cannot establish combat membership. Power is never type proof.
        """
        rejected: list[str] = []
        if not self.alive:
            rejected.append("fleet_not_alive")
        if self.manual:
            rejected.append("manual_control")
        if self.system_id is None:
            rejected.append("fleet_location_unobserved")
        if self.stationary_installation:
            rejected.append("stationary_installation")
        if self.ship_class is not None and self.ship_class != "shipclass_military":
            rejected.append(f"not_a_combat_fleet:{self.ship_class}")
        if self.mobile is False:
            rejected.append("fleet_is_not_mobile")
        if self.valid_for_combat is False:
            rejected.append("valid_for_combat_is_false")
        if self.can_move is False:
            rejected.extend(("move_not_callable", *self.availability_reasons))
        if rejected:
            return CombatGroupEligibility(
                "INELIGIBLE", False, tuple(dict.fromkeys(rejected))
            )
        missing: list[str] = []
        if self.ship_class is None:
            missing.append("ship_class_not_observed")
        if self.can_move is None:
            missing.extend(("move_callability_unknown", *self.availability_reasons))
        if missing:
            return CombatGroupEligibility(
                "UNKNOWN",
                self.ship_class == "shipclass_military",
                tuple(dict.fromkeys(missing)),
            )
        return CombatGroupEligibility("ELIGIBLE", True)

    @classmethod
    def from_profile(
        cls,
        value: Mapping[str, Any],
        *,
        manual: bool = False,
        blocked_manual: Iterable[int] = (),
    ) -> FleetState:
        fleet_id = _int(value.get("fleet_id"), "fleet_id")
        movement = value.get("movement") or {}
        current = movement.get("current_system_id")
        target = movement.get("target_system_id")
        current_id = None if current is None else _int(current, "current_system_id")
        target_id = None if target is None else _int(target, "target_system_id")
        state = str(movement.get("state") or "")
        availability = str(value.get("availability") or "UNKNOWN")
        callable_now = value.get("callable_capabilities") or {}
        move = callable_now.get("move", value.get("move_callable_now"))
        attack = callable_now.get("attack", value.get("attack_callable_now"))
        can_move = None if move is None else bool(move)
        can_attack = None if attack is None else bool(attack)
        in_transit = bool(
            target_id is not None and current_id is not None and target_id != current_id
        )
        if state in {"move", "move_system", "move_wind_up"} and target_id is not None:
            in_transit = True
        is_manual = bool(manual or fleet_id in {int(v) for v in blocked_manual})
        power = value.get("military_power")
        power_value = (
            0.0 if power is None else _float(power, "military_power", minimum=0.0)
        )
        ship_count = value.get("ship_count")
        alive = availability != "MIA" and (ship_count is None or int(ship_count) > 0)
        remaining: tuple[int, ...] = ()
        if current_id is not None and target_id is not None and target_id != current_id:
            remaining = (current_id, target_id)
        return cls(
            fleet_id=fleet_id,
            system_id=current_id,
            power=power_value,
            available=bool(
                availability == "AVAILABLE"
                and can_move is True
                and not in_transit
                and not is_manual
                and alive
            ),
            in_transit=in_transit,
            manual=is_manual,
            alive=alive,
            needs_repair=bool(value.get("needs_repair")),
            can_move=can_move,
            can_attack=can_attack,
            target_system_id=target_id,
            movement_state=state,
            name=value.get("display_name")
            or value.get("display_name_hint")
            or value.get("name_key"),
            remaining_route=remaining,
            source="fleet_profile",
            ship_class=value.get("ship_class"),
            mobile=value.get("mobile"),
            valid_for_combat=value.get("valid_for_combat"),
            stationary_installation=bool(value.get("stationary_installation")),
            availability_reasons=tuple(value.get("availability_reasons") or ()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "fleet_id": self.fleet_id,
            "system_id": self.system_id,
            "power": self.power,
            "available": self.available,
            "in_transit": self.in_transit,
            "manual": self.manual,
            "alive": self.alive,
            "needs_repair": self.needs_repair,
            "can_move": self.can_move,
            "can_attack": self.can_attack,
            "target_system_id": self.target_system_id,
            "movement_state": self.movement_state,
            "name": self.name,
            "remaining_route": list(self.remaining_route),
            "source": self.source,
            "ship_class": self.ship_class,
            "mobile": self.mobile,
            "valid_for_combat": self.valid_for_combat,
            "stationary_installation": self.stationary_installation,
            "availability_reasons": list(self.availability_reasons),
            "combat_group_eligibility": self.combat_group_eligibility.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> FleetState:
        return cls(
            fleet_id=_int(value.get("fleet_id"), "fleet_id"),
            system_id=None
            if value.get("system_id") is None
            else _int(value["system_id"], "system_id"),
            power=_float(value.get("power", 0), "power", minimum=0.0),
            available=bool(value.get("available", False)),
            in_transit=bool(value.get("in_transit", False)),
            manual=bool(value.get("manual", False)),
            alive=bool(value.get("alive", True)),
            needs_repair=bool(value.get("needs_repair", False)),
            can_move=value.get("can_move"),
            can_attack=value.get("can_attack"),
            target_system_id=None
            if value.get("target_system_id") is None
            else _int(value["target_system_id"], "target_system_id"),
            movement_state=str(value.get("movement_state") or ""),
            name=value.get("name"),
            remaining_route=tuple(int(v) for v in value.get("remaining_route", ())),
            source=str(value.get("source") or "fleet_profile"),
            ship_class=value.get("ship_class"),
            mobile=value.get("mobile"),
            valid_for_combat=value.get("valid_for_combat"),
            stationary_installation=bool(value.get("stationary_installation")),
            availability_reasons=tuple(value.get("availability_reasons") or ()),
        )


@dataclass(frozen=True)
class ArmyGroupSpec:
    """Input may omit an anchor; the planner resolves it before state or execution."""

    group_id: str
    role: GroupRole
    flagship_fleet_id: int
    member_fleet_ids: tuple[int, ...]
    formation_level: int
    anchor_system_id: int | None = None
    allow_emergency_reserve: bool = False
    reserve_flagship: bool | None = None

    def __post_init__(self) -> None:
        if self.reserve_flagship is not None and not isinstance(
            self.reserve_flagship, bool
        ):
            raise MilitaryError("reserve_flagship must be a boolean or null")
        if not isinstance(self.group_id, str) or not self.group_id.strip():
            raise MilitaryError("group_id must be a nonempty string")
        if not isinstance(self.role, GroupRole):
            raise MilitaryError("role must be ASSAULT or FOLLOW_ON")
        if self.formation_level not in (1, 2):
            raise MilitaryError(
                "formation_level 1 or 2 is required; Level0 needs native follow evidence"
            )
        members = tuple(_int(v, "member fleet") for v in self.member_fleet_ids)
        if len(set(members)) != len(members):
            raise MilitaryError("member_fleet_ids must be distinct")
        if self.flagship_fleet_id in members:
            raise MilitaryError("the flagship cannot also be an ordinary group member")
        object.__setattr__(self, "member_fleet_ids", members)
        object.__setattr__(
            self, "flagship_fleet_id", _int(self.flagship_fleet_id, "flagship_fleet_id")
        )
        if self.anchor_system_id is not None:
            object.__setattr__(
                self,
                "anchor_system_id",
                _int(self.anchor_system_id, "anchor_system_id"),
            )
        object.__setattr__(
            self, "allow_emergency_reserve", bool(self.allow_emergency_reserve)
        )

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ArmyGroupSpec:
        return cls(
            group_id=str(value.get("group_id") or ""),
            role=GroupRole(str(value.get("role") or "ASSAULT").upper()),
            flagship_fleet_id=_int(value.get("flagship_fleet_id"), "flagship_fleet_id"),
            member_fleet_ids=_ids(
                value.get("member_fleet_ids", ()), "member_fleet_ids"
            ),
            formation_level=_int(value.get("formation_level", 2), "formation_level"),
            anchor_system_id=value.get("anchor_system_id"),
            allow_emergency_reserve=bool(value.get("allow_emergency_reserve", False)),
            reserve_flagship=value.get("reserve_flagship"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "role": self.role.value,
            "flagship_fleet_id": self.flagship_fleet_id,
            "member_fleet_ids": list(self.member_fleet_ids),
            "formation_level": self.formation_level,
            "anchor_system_id": self.anchor_system_id,
            "allow_emergency_reserve": self.allow_emergency_reserve,
            "reserve_flagship": self.reserve_flagship,
        }


@dataclass(frozen=True)
class StrategicIntent:
    operation_id: str
    name: str
    start_system_id: int
    endpoint_system_id: int
    attack_line: tuple[int, ...] = ()
    flank_system_ids: tuple[int, ...] = ()
    left_flank_system_ids: tuple[int, ...] = ()
    right_flank_system_ids: tuple[int, ...] = ()
    direction: CampaignDirection = CampaignDirection.ADVANCE
    required_power: float = 1.0
    flank_required_power: float | None = None
    weights: tuple[tuple[int, float], ...] = ()
    groups: tuple[ArmyGroupSpec, ...] = ()
    flagship_fleet_id: int | None = None
    allow_flagship_emergency: bool = False
    emergency: bool = False
    emergency_revision: int = 0
    attack_targets: tuple[tuple[int, int], ...] = ()
    player_directed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.player_directed, bool):
            raise MilitaryError("player_directed must be a boolean")
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise MilitaryError("operation_id must be a nonempty string")
        if not isinstance(self.name, str) or not self.name.strip():
            raise MilitaryError("name must be a nonempty string")
        object.__setattr__(
            self, "start_system_id", _int(self.start_system_id, "start_system_id")
        )
        object.__setattr__(
            self,
            "endpoint_system_id",
            _int(self.endpoint_system_id, "endpoint_system_id"),
        )
        object.__setattr__(self, "attack_line", _ids(self.attack_line, "attack_line"))
        left = _ids(self.left_flank_system_ids, "left_flank_system_ids")
        right = _ids(self.right_flank_system_ids, "right_flank_system_ids")
        if set(left) & set(right):
            raise MilitaryError("left and right flanks must not overlap")
        if self.endpoint_system_id in left or self.endpoint_system_id in right:
            raise MilitaryError("the strategic endpoint cannot be a flank side")
        flanks = (
            set(_ids(self.flank_system_ids, "flank_system_ids"))
            | set(left)
            | set(right)
        )
        object.__setattr__(self, "flank_system_ids", tuple(sorted(flanks)))
        object.__setattr__(self, "left_flank_system_ids", left)
        object.__setattr__(self, "right_flank_system_ids", right)
        object.__setattr__(self, "direction", campaign_direction(self.direction))
        object.__setattr__(
            self,
            "required_power",
            _float(self.required_power, "required_power", minimum=0.000001),
        )
        if self.flank_required_power is not None:
            object.__setattr__(
                self,
                "flank_required_power",
                _float(
                    self.flank_required_power, "flank_required_power", minimum=0.000001
                ),
            )
        pairs: list[tuple[int, float]] = []
        for key, value in self.weights:
            pairs.append(
                (_int(key, "weight system"), _float(value, "task weight", minimum=0.0))
            )
        if len({key for key, _ in pairs}) != len(pairs):
            raise MilitaryError("weights contain duplicate system identifiers")
        object.__setattr__(self, "weights", tuple(sorted(pairs)))
        if not isinstance(self.groups, tuple):
            object.__setattr__(self, "groups", tuple(self.groups))
        if any(not isinstance(group, ArmyGroupSpec) for group in self.groups):
            raise MilitaryError("groups must contain ArmyGroupSpec objects")
        if self.flagship_fleet_id is not None:
            object.__setattr__(
                self,
                "flagship_fleet_id",
                _int(self.flagship_fleet_id, "flagship_fleet_id"),
            )
        object.__setattr__(
            self, "allow_flagship_emergency", bool(self.allow_flagship_emergency)
        )
        object.__setattr__(self, "emergency", bool(self.emergency))
        object.__setattr__(
            self,
            "emergency_revision",
            _int(self.emergency_revision, "emergency_revision"),
        )
        targets = tuple(
            (_int(k, "attack target system"), _int(v, "attack target fleet"))
            for k, v in self.attack_targets
        )
        if len({key for key, _ in targets}) != len(targets):
            raise MilitaryError("attack_targets contain duplicate systems")
        object.__setattr__(self, "attack_targets", tuple(sorted(targets)))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> StrategicIntent:
        if not isinstance(value, Mapping):
            raise MilitaryError("strategic intent must be an object")
        groups = value.get("groups") or ()
        group_values = tuple(
            group
            if isinstance(group, ArmyGroupSpec)
            else ArmyGroupSpec.from_mapping(group)
            for group in groups
        )
        weights = value.get("weights") or {}
        weight_pairs = (
            tuple((int(key), float(item)) for key, item in weights.items())
            if isinstance(weights, Mapping)
            else tuple((int(pair[0]), float(pair[1])) for pair in weights)
        )
        targets = value.get("attack_targets") or {}
        target_pairs = (
            tuple((int(key), int(item)) for key, item in targets.items())
            if isinstance(targets, Mapping)
            else tuple((int(pair[0]), int(pair[1])) for pair in targets)
        )
        return cls(
            operation_id=str(value.get("operation_id") or ""),
            name=str(value.get("name") or ""),
            start_system_id=value.get("start_system_id"),
            endpoint_system_id=value.get("endpoint_system_id"),
            attack_line=tuple(value.get("attack_line") or ()),
            flank_system_ids=tuple(value.get("flank_system_ids") or ()),
            left_flank_system_ids=tuple(value.get("left_flank_system_ids") or ()),
            right_flank_system_ids=tuple(value.get("right_flank_system_ids") or ()),
            direction=value.get("direction", CampaignDirection.ADVANCE),
            required_power=value.get("required_power", 1.0),
            flank_required_power=value.get("flank_required_power"),
            weights=weight_pairs,
            groups=group_values,
            flagship_fleet_id=value.get("flagship_fleet_id"),
            allow_flagship_emergency=value.get("allow_flagship_emergency", False),
            emergency=value.get("emergency", False),
            emergency_revision=value.get("emergency_revision", 0),
            attack_targets=target_pairs,
            player_directed=value.get("player_directed", False),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "name": self.name,
            "start_system_id": self.start_system_id,
            "endpoint_system_id": self.endpoint_system_id,
            "attack_line": list(self.attack_line),
            "flank_system_ids": list(self.flank_system_ids),
            "left_flank_system_ids": list(self.left_flank_system_ids),
            "right_flank_system_ids": list(self.right_flank_system_ids),
            "direction": self.direction.value,
            "required_power": self.required_power,
            "flank_required_power": self.flank_required_power,
            "weights": {str(key): value for key, value in self.weights},
            "groups": [group.to_dict() for group in self.groups],
            "flagship_fleet_id": self.flagship_fleet_id,
            "allow_flagship_emergency": self.allow_flagship_emergency,
            "emergency": self.emergency,
            "emergency_revision": self.emergency_revision,
            "attack_targets": {str(key): value for key, value in self.attack_targets},
            "player_directed": self.player_directed,
        }


@dataclass(frozen=True)
class OperationTaskSpec:
    task_id: str
    system_id: int
    role: TaskRole
    required_power: float
    weight: float
    group_id: str
    emergency: bool = False
    emergency_revision: int = 0
    target_fleet_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise MilitaryError("task_id must be a nonempty string")
        if not isinstance(self.role, TaskRole):
            raise MilitaryError("invalid task role")
        if not isinstance(self.group_id, str) or not self.group_id:
            raise MilitaryError("task group_id must be a nonempty string")
        object.__setattr__(self, "system_id", _int(self.system_id, "task system_id"))
        object.__setattr__(
            self,
            "required_power",
            _float(self.required_power, "required_power", minimum=0.000001),
        )
        object.__setattr__(
            self, "weight", _float(self.weight, "task weight", minimum=0.0)
        )
        object.__setattr__(self, "emergency", bool(self.emergency))
        object.__setattr__(
            self,
            "emergency_revision",
            _int(self.emergency_revision, "emergency_revision"),
        )
        if self.target_fleet_id is not None:
            object.__setattr__(
                self, "target_fleet_id", _int(self.target_fleet_id, "target_fleet_id")
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "system_id": self.system_id,
            "role": self.role.value,
            "required_power": self.required_power,
            "weight": self.weight,
            "group_id": self.group_id,
            "emergency": self.emergency,
            "emergency_revision": self.emergency_revision,
            "target_fleet_id": self.target_fleet_id,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> OperationTaskSpec:
        return cls(
            task_id=str(value.get("task_id") or ""),
            system_id=value.get("system_id"),
            role=TaskRole(str(value.get("role") or "ASSAULT").upper()),
            required_power=value.get("required_power", 1.0),
            weight=value.get("weight", 1.0),
            group_id=str(value.get("group_id") or ""),
            emergency=value.get("emergency", False),
            emergency_revision=value.get("emergency_revision", 0),
            target_fleet_id=value.get("target_fleet_id"),
        )


@dataclass(frozen=True)
class OperationPlan:
    operation_id: str
    session_id: str
    country_id: int
    name: str
    original_trunk: tuple[int, ...]
    trunk: tuple[int, ...]
    formal_targets: frozenset[int]
    tasks: tuple[OperationTaskSpec, ...]
    groups: tuple[ArmyGroupSpec, ...]
    direction: CampaignDirection = CampaignDirection.ADVANCE
    left_flank_system_ids: tuple[int, ...] = ()
    right_flank_system_ids: tuple[int, ...] = ()
    revision: int = 1
    created_at: str = ""
    source_graph_hash: str = ""
    fleet_eligibility: Mapping[int, Mapping[str, Any]] = field(default_factory=dict)
    player_directed: bool = False

    def __post_init__(self) -> None:
        if not self.operation_id or not self.session_id:
            raise MilitaryError("operation and session identifiers are required")
        object.__setattr__(self, "country_id", _int(self.country_id, "country_id"))
        object.__setattr__(
            self, "original_trunk", tuple(int(v) for v in self.original_trunk)
        )
        object.__setattr__(self, "trunk", tuple(int(v) for v in self.trunk))
        object.__setattr__(
            self, "formal_targets", frozenset(int(v) for v in self.formal_targets)
        )
        object.__setattr__(self, "tasks", tuple(self.tasks))
        object.__setattr__(self, "groups", tuple(self.groups))
        object.__setattr__(self, "direction", campaign_direction(self.direction))
        left = tuple(int(v) for v in self.left_flank_system_ids)
        right = tuple(int(v) for v in self.right_flank_system_ids)
        if len(set(left)) != len(left) or len(set(right)) != len(right):
            raise MilitaryError("flank side metadata must not contain duplicates")
        if set(left) & set(right):
            raise MilitaryError("left and right flanks must not overlap")
        if self.trunk and self.trunk[-1] in set(left) | set(right):
            raise MilitaryError("the strategic endpoint cannot be a flank side")
        if not set(left) | set(right) <= self.formal_targets:
            raise MilitaryError("flank side metadata must be part of formal targets")
        object.__setattr__(self, "left_flank_system_ids", left)
        object.__setattr__(self, "right_flank_system_ids", right)
        object.__setattr__(self, "revision", _int(self.revision, "revision"))
        if len({group.group_id for group in self.groups}) != len(self.groups):
            raise MilitaryError("duplicate group identifier")
        if len({task.task_id for task in self.tasks}) != len(self.tasks):
            raise MilitaryError("duplicate task identifier")
        group_ids = {group.group_id for group in self.groups}
        if any(task.group_id not in group_ids for task in self.tasks):
            raise MilitaryError("task references an unknown group")

    def task(self, task_id: str) -> OperationTaskSpec:
        for task in self.tasks:
            if task.task_id == task_id:
                return task
        raise MilitaryError(f"unknown task {task_id!r}")

    def group(self, group_id: str) -> ArmyGroupSpec:
        for group in self.groups:
            if group.group_id == group_id:
                return group
        raise MilitaryError(f"unknown group {group_id!r}")

    @property
    def direction_supported(self) -> bool:
        return self.direction in SUPPORTED_CAMPAIGN_DIRECTIONS

    @property
    def flank_system_ids(self) -> tuple[int, ...]:
        endpoint = {self.trunk[-1]} if self.trunk else set()
        return tuple(sorted(self.formal_targets - endpoint))

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "session_id": self.session_id,
            "country_id": self.country_id,
            "name": self.name,
            "original_trunk": list(self.original_trunk),
            "trunk": list(self.trunk),
            "formal_targets": sorted(self.formal_targets),
            "tasks": [task.to_dict() for task in self.tasks],
            "groups": [group.to_dict() for group in self.groups],
            "direction": self.direction.value,
            "direction_supported": self.direction_supported,
            "flank_system_ids": list(self.flank_system_ids),
            "left_flank_system_ids": list(self.left_flank_system_ids),
            "right_flank_system_ids": list(self.right_flank_system_ids),
            "revision": self.revision,
            "created_at": self.created_at,
            "source_graph_hash": self.source_graph_hash,
            "player_directed": self.player_directed,
            "fleet_eligibility": {
                str(key): dict(value)
                for key, value in sorted(self.fleet_eligibility.items())
            },
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> OperationPlan:
        return cls(
            operation_id=str(value.get("operation_id") or ""),
            session_id=str(value.get("session_id") or ""),
            country_id=value.get("country_id", 0),
            name=str(value.get("name") or ""),
            original_trunk=tuple(value.get("original_trunk") or ()),
            trunk=tuple(value.get("trunk") or ()),
            formal_targets=frozenset(value.get("formal_targets") or ()),
            tasks=tuple(
                OperationTaskSpec.from_dict(item) for item in value.get("tasks", ())
            ),
            groups=tuple(
                ArmyGroupSpec.from_mapping(item) for item in value.get("groups", ())
            ),
            direction=value.get("direction", CampaignDirection.ADVANCE),
            left_flank_system_ids=tuple(value.get("left_flank_system_ids") or ()),
            right_flank_system_ids=tuple(value.get("right_flank_system_ids") or ()),
            revision=value.get("revision", 1),
            created_at=str(value.get("created_at") or ""),
            source_graph_hash=str(value.get("source_graph_hash") or ""),
            player_directed=bool(value.get("player_directed", False)),
            fleet_eligibility={
                int(key): dict(item)
                for key, item in (value.get("fleet_eligibility") or {}).items()
            },
        )


@dataclass(frozen=True)
class MilitaryWorldView:
    session_id: str
    country_id: int
    game_date: str | None
    revision: int
    snapshot_id: str
    graph: ObservedGraph
    fleets: Mapping[int, FleetState]
    controlled_systems: frozenset[int]
    enemy_power: Mapping[int, float] = field(default_factory=dict)
    unknown_enemy_systems: frozenset[int] = frozenset()
    manual_fleet_ids: frozenset[int] = frozenset()
    visibility: str = "unknown"
    source: str = "observation"
    timeline: int = 0
    campaign_route_context: Mapping[str, Any] | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise MilitaryError("session_id must be a nonempty string")
        object.__setattr__(self, "country_id", _int(self.country_id, "country_id"))
        object.__setattr__(self, "revision", _int(self.revision, "revision"))
        object.__setattr__(self, "timeline", _int(self.timeline, "timeline"))
        if not isinstance(self.graph, ObservedGraph):
            raise MilitaryError("graph must be an ObservedGraph")
        fleets = {
            int(key): (
                item if isinstance(item, FleetState) else FleetState.from_dict(item)
            )
            for key, item in self.fleets.items()
        }
        object.__setattr__(self, "fleets", fleets)
        object.__setattr__(
            self,
            "controlled_systems",
            frozenset(int(v) for v in self.controlled_systems),
        )
        object.__setattr__(
            self, "enemy_power", {int(k): float(v) for k, v in self.enemy_power.items()}
        )
        object.__setattr__(
            self,
            "unknown_enemy_systems",
            frozenset(int(v) for v in self.unknown_enemy_systems),
        )
        object.__setattr__(
            self, "manual_fleet_ids", frozenset(int(v) for v in self.manual_fleet_ids)
        )
        object.__setattr__(self, "warnings", tuple(str(item) for item in self.warnings))

    @property
    def snapshot_sha256(self) -> str:
        return self.snapshot_id

    def fleet(self, fleet_id: int) -> FleetState:
        try:
            return self.fleets[int(fleet_id)]
        except KeyError as error:
            raise MilitaryError(f"fleet {fleet_id} is not observed") from error

    def route(
        self,
        start: int,
        end: int,
        *,
        allowed: Iterable[int] | None = None,
    ) -> tuple[int, ...] | None:
        return self.graph.shortest_path(int(start), int(end), allowed=allowed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "country_id": self.country_id,
            "game_date": self.game_date,
            "revision": self.revision,
            "timeline": self.timeline,
            "snapshot_id": self.snapshot_id,
            "graph": self.graph.to_dict(),
            "fleets": {
                str(key): value.to_dict() for key, value in sorted(self.fleets.items())
            },
            "controlled_systems": sorted(self.controlled_systems),
            "enemy_power": {
                str(key): value for key, value in sorted(self.enemy_power.items())
            },
            "unknown_enemy_systems": sorted(self.unknown_enemy_systems),
            "manual_fleet_ids": sorted(self.manual_fleet_ids),
            "visibility": self.visibility,
            "source": self.source,
            "campaign_route_context": dict(self.campaign_route_context or {}),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> MilitaryWorldView:
        return cls(
            session_id=str(value.get("session_id") or ""),
            country_id=value.get("country_id", 0),
            game_date=value.get("game_date"),
            revision=value.get("revision", 0),
            snapshot_id=str(value.get("snapshot_id") or "unknown"),
            graph=ObservedGraph.from_dict(value.get("graph") or {}),
            fleets={
                int(key): FleetState.from_dict(item)
                for key, item in (value.get("fleets") or {}).items()
            },
            controlled_systems=frozenset(value.get("controlled_systems") or ()),
            enemy_power={
                int(key): float(item)
                for key, item in (value.get("enemy_power") or {}).items()
            },
            unknown_enemy_systems=frozenset(value.get("unknown_enemy_systems") or ()),
            manual_fleet_ids=frozenset(value.get("manual_fleet_ids") or ()),
            visibility=str(value.get("visibility") or "unknown"),
            source=str(value.get("source") or "observation"),
            timeline=value.get("timeline", 0),
            campaign_route_context=value.get("campaign_route_context") or None,
            warnings=tuple(value.get("warnings") or ()),
        )

    @classmethod
    def from_observation(
        cls,
        observation: Mapping[str, Any],
        *,
        country_id: int | None = None,
    ) -> MilitaryWorldView:
        """Build a world view from platform ObservationSource.visible data.

        domains.military is accepted both as the fleet profile itself (the
        current platform shape) and as a nested fleet_profile for compatibility
        with earlier callers. visibility may be a scope label string or an
        evidence object.
        """

        if not isinstance(observation, Mapping):
            raise MilitaryError("observation must be an object")
        domains = observation.get("domains") or {}
        military = (
            domains.get("military", observation)
            if isinstance(domains, Mapping)
            else observation
        )
        if not isinstance(military, Mapping):
            raise MilitaryError("domains.military must be an object")
        profile = military.get("fleet_profile", military)
        if not isinstance(profile, Mapping):
            raise MilitaryError("military fleet profile must be an object")
        evidence: Mapping[str, Any] = {}
        raw_visibility = observation.get("visibility")
        if isinstance(raw_visibility, Mapping):
            evidence = raw_visibility
            visibility_label = str(
                raw_visibility.get("scope") or raw_visibility.get("label") or "detailed"
            )
        else:
            visibility_label = str(raw_visibility or "unknown")
        extra = observation.get("visibility_evidence")
        if isinstance(extra, Mapping):
            evidence = {**evidence, **extra}
        selected_country = _int(
            country_id
            if country_id is not None
            else observation.get("country_id", profile.get("owner_country_id", 0)),
            "country_id",
        )
        if (
            profile.get("owner_country_id") is not None
            and int(profile["owner_country_id"]) != selected_country
        ):
            raise MilitaryError("fleet profile belongs to a different country")
        session_id = str(
            observation.get("session_id") or observation.get("snapshot_id") or ""
        )
        snapshot_id = str(
            observation.get("snapshot_id") or observation.get("session_id") or "unknown"
        )
        if not session_id:
            raise MilitaryError("observation has no session_id or snapshot_id")
        systems = profile.get("systems") or ()
        if not isinstance(systems, Sequence) or isinstance(systems, (str, bytes)):
            raise MilitaryError("fleet profile systems must be an array")
        blocked = (
            evidence.get("blocked_system_ids") or evidence.get("blocked_systems") or ()
        )
        graph = ObservedGraph.from_system_rows(
            [item for item in systems if isinstance(item, Mapping)],
            blocked=blocked,
            source="platform_fleet_profile_hyperlane_neighbors",
        )
        manual_values = (
            evidence.get("manual_fleet_ids")
            or observation.get("manual_fleet_ids")
            or ()
        )
        manual = {int(value) for value in manual_values}
        fleets: dict[int, FleetState] = {}
        for item in profile.get("fleets") or ():
            if not isinstance(item, Mapping):
                continue
            fleet = FleetState.from_profile(
                item, manual=int(item.get("fleet_id", -1)) in manual
            )
            fleets[fleet.fleet_id] = fleet
            if fleet.system_id is not None and fleet.system_id not in graph.edges:
                edges = dict(graph.edges)
                edges[fleet.system_id] = ()
                graph = ObservedGraph(
                    edges, graph.system_names, graph.blocked, graph.edge_source
                )
        if evidence.get("controlled_system_ids") is not None:
            controlled = frozenset(int(v) for v in evidence["controlled_system_ids"])
        else:
            controlled = frozenset(
                int(system["system_id"])
                for system in systems
                if isinstance(system, Mapping)
                and bool(
                    system.get("owned_by_owner")
                    or system.get("owned_colony_ids")
                    or system.get("owned_starbase_indices")
                )
            )
        enemy_power: dict[int, float] = {}
        unknown_enemy: set[int] = set()
        raw_enemy = evidence.get("enemy_power_by_system")
        if isinstance(raw_enemy, Mapping):
            enemy_power = {int(key): float(value) for key, value in raw_enemy.items()}
        else:
            for target in (
                *profile.get("hostile_targets", ()),
                *profile.get("blocked_hostile_targets", ()),
            ):
                if not isinstance(target, Mapping):
                    continue
                system_id = target.get("system_id")
                if system_id is None:
                    continue
                key = int(system_id)
                power = target.get("military_power")
                if power is None:
                    unknown_enemy.add(key)
                else:
                    enemy_power[key] = enemy_power.get(key, 0.0) + max(
                        0.0, float(power)
                    )
        route_context = military.get("campaign_routes") or military.get("route_context")
        if not isinstance(route_context, Mapping):
            route_context = None
        errors = observation.get("errors") or {}
        warnings = (
            tuple(f"{key}: {value}" for key, value in errors.items())
            if isinstance(errors, Mapping)
            else ()
        )
        if unknown_enemy:
            warnings = (
                *warnings,
                "hostile military power is unknown in some observed systems",
            )
        return cls(
            session_id=session_id,
            country_id=selected_country,
            game_date=observation.get("game_date") or profile.get("game_date"),
            revision=int(observation.get("revision", 0)),
            snapshot_id=snapshot_id,
            graph=graph,
            fleets=fleets,
            controlled_systems=controlled,
            enemy_power=enemy_power,
            unknown_enemy_systems=frozenset(unknown_enemy),
            manual_fleet_ids=frozenset(manual),
            visibility=visibility_label,
            source=str(observation.get("source") or "platform_observation"),
            timeline=int(observation.get("timeline", 0)),
            campaign_route_context=route_context,
            warnings=warnings,
        )
