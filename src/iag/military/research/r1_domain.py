# Vendored research source: .integration/military-research/military_operations/prototype/domain.py
# Source SHA256: 2726196ba8b2653ba3cccf4b056e63b59d88bec882007971b7cd438a3a05161e
# Adapted only for package-relative imports; see provenance.json.
"""Deterministic offline domain. Observations are supplied by a verified adapter.

Nothing here submits native commands or proves game execution. Fleet IDs denote
whole real fleets; no splitting/merging or cross-operation borrowing is offered.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from enum import Enum
import json
import math
import os
from pathlib import Path
import tempfile


class DomainError(ValueError):
    pass


def _id(value):
    if not isinstance(value, str) or not value.strip():
        raise DomainError("Identifiers must be nonempty strings")
    return value


def _ids(values):
    if not isinstance(values, (list, tuple)):
        raise DomainError("Expected identifier array")
    result = tuple(_id(v) for v in values)
    if len(result) != len(set(result)):
        raise DomainError("Duplicate identifiers")
    return result


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise DomainError("Expected finite nonnegative number")
    try:
        number = float(value)
    except OverflowError as error:
        raise DomainError("Number exceeds finite float range") from error
    if not math.isfinite(number) or number < 0:
        raise DomainError("Expected finite nonnegative number")
    return number


class HyperlaneGraph:
    """Synthetic fixture graph, not a replacement for OGAS world parsing.

    Production integration must use WorldStateIndex/CampaignRoutePlanner routes
    (campaign_routes.py), including terminal inhibitors and diplomatic access.
    This small graph models explicit blocked nodes only; it does not assert game
    traversability. Frozen OperationPlan intent is the new domain responsibility.
    """
    def __init__(self, edges: dict[str, list[str]], blocked=()):
        if not isinstance(edges, dict) or not edges:
            raise DomainError("Graph must be a nonempty adjacency map")
        self.edges = {_id(k): frozenset(_ids(v)) for k, v in edges.items()}
        self.blocked = frozenset(_ids(tuple(blocked)))
        if not self.blocked <= self.edges.keys():
            raise DomainError("Unknown blocked system")
        for node, neighbors in self.edges.items():
            if node in neighbors or any(n not in self.edges or node not in self.edges[n] for n in neighbors):
                raise DomainError("Hyperlanes must be symmetric, known, and non-self")

    def shortest_path(self, start: str, end: str) -> tuple[str, ...]:
        if start not in self.edges or end not in self.edges or {start, end} & self.blocked:
            raise DomainError("Unknown or nontraversable endpoint")
        queue = deque([(start,)])
        seen = {start}
        while queue:
            path = queue.popleft()
            if path[-1] == end:
                return path
            for node in sorted(self.edges[path[-1]] - self.blocked - seen):
                seen.add(node)
                queue.append(path + (node,))
        raise DomainError("No traversable route")

    def route_via(self, points) -> tuple[str, ...]:
        points = _ids(tuple(points))
        if not points:
            raise DomainError("Route requires an endpoint")
        route = self.shortest_path(points[0], points[0])
        for end in points[1:]:
            route += self.shortest_path(route[-1], end)[1:]
        if len(set(route)) != len(route):
            raise DomainError("Waypoint route loops; edit waypoints")
        return route

    def validate_route(self, route):
        route = _ids(tuple(route))
        if not route or any(n not in self.edges or n in self.blocked for n in route):
            raise DomainError("Route contains unknown/nontraversable system")
        if any(b not in self.edges[a] for a, b in zip(route, route[1:])):
            raise DomainError("Route has a missing hyperlane")
        return route

    def candidates(self, route) -> frozenset[str]:
        route = self.validate_route(route)
        return frozenset(route).union(*(self.edges[n] for n in route)) - self.blocked

    def distance(self, start, end):
        return len(self.shortest_path(start, end)) - 1


@dataclass(frozen=True)
class OperationPlan:
    operation_id: str
    original_trunk: tuple[str, ...]
    trunk: tuple[str, ...]
    formal_targets: frozenset[str]
    weights: tuple[tuple[str, float], ...] = ()

    @classmethod
    def create(cls, operation_id, graph, start, end):
        route = graph.shortest_path(start, end)
        return cls(_id(operation_id), route, route, frozenset(route))

    def edit(self, graph, *, waypoints=None, formal_targets=None, weights=None):
        route = self.trunk if waypoints is None else graph.route_via((self.trunk[0], *waypoints, self.trunk[-1]))
        targets = self.formal_targets if formal_targets is None else frozenset(_ids(tuple(formal_targets)))
        pairs = self.weights if weights is None else tuple(sorted((_id(k), _number(v)) for k, v in weights.items()))
        result = replace(self, trunk=route, formal_targets=targets, weights=pairs)
        result.validate(graph)
        return result

    def validate(self, graph):
        _id(self.operation_id)
        graph.validate_route(self.original_trunk)
        graph.validate_route(self.trunk)
        if (self.original_trunk[0], self.original_trunk[-1]) != (self.trunk[0], self.trunk[-1]):
            raise DomainError("Editing may not silently replace strategic endpoints")
        if self.trunk[-1] not in self.formal_targets or not self.formal_targets <= graph.candidates(self.trunk):
            raise DomainError("Formal targets must include endpoint and be within trunk one-hop candidates")
        if len(dict(self.weights)) != len(self.weights):
            raise DomainError("Duplicate weight targets")
        for key, value in self.weights:
            if key not in self.formal_targets:
                raise DomainError("Weight must refer to a formal target")
            _number(value)

    def to_dict(self):
        return {"operation_id": self.operation_id, "original_trunk": list(self.original_trunk),
                "trunk": list(self.trunk), "formal_targets": sorted(self.formal_targets),
                "weights": dict(self.weights)}

    @classmethod
    def from_dict(cls, value, graph):
        expected = {"operation_id", "original_trunk", "trunk", "formal_targets", "weights"}
        if not isinstance(value, dict) or set(value) != expected or not isinstance(value["weights"], dict):
            raise DomainError("Invalid operation schema")
        result = cls(_id(value["operation_id"]), _ids(value["original_trunk"]), _ids(value["trunk"]),
                     frozenset(_ids(value["formal_targets"])),
                     tuple(sorted((_id(k), _number(v)) for k, v in value["weights"].items())))
        result.validate(graph)
        return result


class PlanStore:
    """Atomic graph + intent storage, never rewrites a plan from fleet positions."""
    def __init__(self, path):
        self.path = Path(path)

    def save(self, graph, plan):
        plan.validate(graph)
        data = {"schema_version": 1, "graph": {k: sorted(v) for k, v in sorted(graph.edges.items())},
                "blocked": sorted(graph.blocked), "plan": plan.to_dict()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False, encoding="utf-8") as out:
                temporary = out.name
                json.dump(data, out, sort_keys=True, indent=2, allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def load(self):
        def unique_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise DomainError("Duplicate JSON key")
                result[key] = value
            return result
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
        except (json.JSONDecodeError, UnicodeError) as error:
            raise DomainError("Malformed plan JSON") from error
        if not isinstance(data, dict) or set(data) != {"schema_version", "graph", "blocked", "plan"} or type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise DomainError("Unsupported plan schema")
        if not isinstance(data["blocked"], list):
            raise DomainError("Invalid blocked systems")
        graph = HyperlaneGraph(data["graph"], data["blocked"])
        return graph, OperationPlan.from_dict(data["plan"], graph)


class ControlState(str, Enum):
    ACTIVE_TASK = "ACTIVE_TASK"
    PENDING_FOR_TASK = "PENDING_FOR_TASK"
    IDLE = "IDLE"


@dataclass
class FleetControl:
    fleet_id: str
    state: ControlState = ControlState.IDLE
    task_id: str | None = None
    manual_override: bool = False

    def assign_task(self, task_id):
        task_id = _id(task_id)
        if self.task_id not in (None, task_id):
            raise DomainError("Fleet already has an exclusive task")
        self.task_id, self.state = task_id, ControlState.ACTIVE_TASK

    def release_task(self):
        self.task_id, self.state = None, ControlState.PENDING_FOR_TASK

    def release_control(self):
        self.task_id, self.state = None, ControlState.IDLE

    def observe_manual_order(self):
        self.manual_override = True

    def return_automation(self):
        self.manual_override = False

    def allows(self, source, *, llm_empire=False):
        return source_permission(source, self.state,
                                 empire_kind="llm" if llm_empire else "player",
                                 manual_override=self.manual_override) is True


def source_permission(source, state, *, empire_kind, manual_override=False):
    """Single per-fleet authority policy; None means unresolved provenance.

    Inputs must already have authenticated origin and fleet ownership evidence.
    This function only classifies; it is not interception or enforcement. Military
    LLM authority is supreme for LLM empires; human takeover is defined only for
    player empires. 'human_ai' is the domain spelling of 'native_ai'.
    """
    if state not in {item.value for item in ControlState}:
        raise DomainError("Invalid control state")
    if empire_kind not in {"player", "llm"} or type(manual_override) is not bool:
        raise DomainError("Invalid authority context")
    if source == "human":
        return empire_kind == "player"
    if source == "military_llm":
        return empire_kind == "llm"
    if source not in {"ogas", "native_ai", "human_ai"}:
        return None
    if manual_override:
        return False
    if source == "ogas":
        return state == ControlState.ACTIVE_TASK
    return empire_kind == "llm" and state == ControlState.IDLE


class OwnershipRegistry:
    def __init__(self):
        self.group_operations = {}
        self.fleet_groups = {}

    def assign_group(self, group_id, operation_id):
        _id(group_id); _id(operation_id)
        if self.group_operations.get(group_id, operation_id) != operation_id:
            raise DomainError("Group owned by another operation")
        self.group_operations[group_id] = operation_id

    def enroll(self, fleet_id, group_id):
        _id(fleet_id)
        if group_id not in self.group_operations:
            raise DomainError("Group must have operation ownership")
        if self.fleet_groups.get(fleet_id, group_id) != group_id:
            raise DomainError("Whole fleet already belongs to another group")
        self.fleet_groups[fleet_id] = group_id

    def transfer_member(self, fleet_id, source_group, destination_group):
        if self.fleet_groups.get(fleet_id) != source_group or destination_group not in self.group_operations:
            raise DomainError("Invalid membership transfer")
        if self.group_operations[source_group] != self.group_operations[destination_group]:
            raise DomainError("Local optimizer cannot borrow across operations")
        self.fleet_groups[fleet_id] = destination_group


class GroupState(str, Enum):
    READY = "READY"
    MANEUVERING = "MANEUVERING"
    INCAPACITATED = "INCAPACITATED"
    SUCCESSION = "SUCCESSION"


@dataclass
class ArmyGroup:
    group_id: str
    flagship_fleet_id: str
    member_fleet_ids: set[str]
    role: str
    formation_level: int
    assigned_operation: str
    anchor_position: str
    current_task: str | None = None
    operational_state: GroupState = GroupState.READY
    successor_fleet_id: str | None = None
    maneuver_task: str | None = None
    flagship_alive: bool = True

    def __post_init__(self):
        for value in (self.group_id, self.flagship_fleet_id, self.assigned_operation, self.anchor_position):
            _id(value)
        if self.flagship_fleet_id in self.member_fleet_ids or self.role not in {"ASSAULT", "FOLLOW_ON"} or type(self.formation_level) is not int or self.formation_level not in (0, 1, 2):
            raise DomainError("Invalid group composition/role/formation")
        _ids(tuple(self.member_fleet_ids))

    def observe_flagship(self, fleet_id, system_id, *, alive=True):
        if fleet_id != self.flagship_fleet_id:
            raise DomainError("Observation is not current flagship")
        if type(alive) is not bool:
            raise DomainError("Alive observation requires boolean")
        if not alive:
            self.flagship_alive = False
            # Repeated snapshots of the old flagship's death must not erase an
            # already-selected successor. Only that successor's loss cancels it.
            if self.operational_state != GroupState.SUCCESSION:
                self.operational_state = GroupState.INCAPACITATED
                self.successor_fleet_id = None
        elif self.operational_state not in (GroupState.INCAPACITATED, GroupState.SUCCESSION):
            self.anchor_position = _id(system_id)

    def begin_succession(self, successor):
        if successor not in self.member_fleet_ids:
            raise DomainError("Successor must be an enrolled real member")
        self.successor_fleet_id = successor
        self.operational_state = GroupState.SUCCESSION

    def observe_successor_arrival(self, fleet_id, system_id, *, alive):
        if self.operational_state != GroupState.SUCCESSION or fleet_id != self.successor_fleet_id:
            raise DomainError("No matching succession")
        if type(alive) is not bool:
            raise DomainError("Alive observation requires boolean")
        if not alive:
            self.member_fleet_ids.discard(fleet_id)
            self.successor_fleet_id = None
            self.operational_state = GroupState.INCAPACITATED
            return False
        if system_id != self.anchor_position:
            return False
        self.member_fleet_ids.remove(fleet_id)
        if self.flagship_alive:
            self.member_fleet_ids.add(self.flagship_fleet_id)
        self.flagship_fleet_id = fleet_id
        self.flagship_alive = True
        self.successor_fleet_id = None
        self.operational_state = GroupState.READY
        return True

    def deployable(self, *, emergency_last_reserve=False):
        if self.operational_state in (GroupState.INCAPACITATED, GroupState.SUCCESSION):
            return frozenset()
        return frozenset(self.member_fleet_ids | ({self.flagship_fleet_id} if emergency_last_reserve else set()))

    def begin_maneuver(self, task_id):
        if self.operational_state != GroupState.READY:
            raise DomainError("Only a ready group may maneuver")
        self.maneuver_task = _id(task_id)
        self.operational_state = GroupState.MANEUVERING

    def within_formation(self, graph, positions):
        if self.formation_level == 0:
            raise DomainError("Level 0 requires native follow observation; graph distance is insufficient")
        return all(f in positions and graph.distance(self.anchor_position, positions[f]) <= self.formation_level for f in self.member_fleet_ids)

    def finish_maneuver(self, graph, positions):
        if self.operational_state != GroupState.MANEUVERING or not self.within_formation(graph, positions):
            raise DomainError("Maneuver not complete; formation not restored")
        self.operational_state, self.maneuver_task = GroupState.READY, None


@dataclass
class OperationProgress:
    plan: OperationPlan
    controlled_systems: set[str] = field(default_factory=set)
    cleanup_tasks: set[str] = field(default_factory=set)
    completed_cleanup: set[str] = field(default_factory=set)

    def observe_control(self, system_id, *, controlled):
        """Adapter must establish actual control, not infer it from arrival."""
        _id(system_id)
        if type(controlled) is not bool:
            raise DomainError("Control observation requires boolean")
        if controlled:
            self.controlled_systems.add(system_id)
        else:
            self.controlled_systems.discard(system_id)

    @property
    def assault_done(self):
        return self.plan.trunk[-1] in self.controlled_systems

    @property
    def cleanup_done(self):
        return self.plan.formal_targets <= self.controlled_systems and self.cleanup_tasks <= self.completed_cleanup

    @property
    def operation_done(self):
        return self.assault_done and self.cleanup_done

    def frontier(self, graph):
        return frozenset(t for t in self.plan.formal_targets - self.controlled_systems
                         if graph.edges[t] & self.controlled_systems)


class RepairState(str, Enum):
    WITHDRAWING = "WITHDRAWING"
    REPAIRING = "REPAIRING"
    RETURNING = "RETURNING"
    FOLLOW_ON_POOL = "FOLLOW_ON_POOL"


@dataclass
class Rotation:
    damaged_fleet_id: str
    target_system: str
    required_power: float
    repair_system: str
    follow_on_anchor: str
    repair_state: RepairState = RepairState.WITHDRAWING
    replacement_ids: tuple[str, ...] = ()

    def __post_init__(self):
        for item in (self.damaged_fleet_id, self.target_system, self.repair_system, self.follow_on_anchor):
            _id(item)
        self.required_power = _number(self.required_power)
        if not isinstance(self.repair_state, RepairState):
            raise DomainError("Invalid repair state")
        self.nominate_replacements(self.replacement_ids)

    def nominate_replacements(self, fleet_ids):
        fleet_ids = _ids(tuple(fleet_ids))
        if self.damaged_fleet_id in fleet_ids:
            raise DomainError("Withdrawing fleet cannot replace itself")
        self.replacement_ids = fleet_ids

    def replacement_shortfall(self, observations):
        """Only explicitly observed alive/ready/non-transiting arrivals count.

        Missing transit evidence is unresolved, not proof of arrival. A stale
        system ID while moving must never fulfill the tactical position.
        """
        power = 0.0
        for fleet_id in self.replacement_ids:
            item = observations.get(fleet_id)
            if (item and item.get("alive") is True and item.get("ready") is True
                    and item.get("in_transit") is False
                    and item.get("system") == self.target_system):
                power += _number(item["power"])
        return max(0.0, self.required_power - power)

    def replacement_fulfilled(self, observations):
        return bool(self.replacement_ids) and self.replacement_shortfall(observations) == 0

    def observe_damaged(self, system_id, *, repair_complete=False, alive=True):
        if type(alive) is not bool or type(repair_complete) is not bool:
            raise DomainError("Repair observations require booleans")
        if not alive:
            raise DomainError("Lost damaged fleet requires loss handling, not repair completion")
        if self.repair_state == RepairState.WITHDRAWING and system_id == self.repair_system:
            self.repair_state = RepairState.REPAIRING
        elif self.repair_state == RepairState.REPAIRING and system_id == self.repair_system and repair_complete is True:
            self.repair_state = RepairState.RETURNING
        elif self.repair_state == RepairState.RETURNING and system_id == self.follow_on_anchor:
            self.repair_state = RepairState.FOLLOW_ON_POOL
        return self.repair_state


class IntentKind(str, Enum):
    MOVE = "MOVE"
    HOLD = "HOLD"
    FOLLOW = "FOLLOW"
    REPAIR = "REPAIR"


@dataclass(frozen=True)
class CommandIntent:
    """Typed proposal for the existing OGAS Broker, not a second executor."""
    fleet_id: str
    operation_id: str
    task_id: str
    kind: IntentKind
    target_id: str

    def __post_init__(self):
        for value in (self.fleet_id, self.operation_id, self.task_id, self.target_id):
            _id(value)
        if not isinstance(self.kind, IntentKind):
            raise DomainError("Unknown intent kind")
