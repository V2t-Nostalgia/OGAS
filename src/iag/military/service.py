"""Service-facing military operation API: map, status, create, edit, release, tick."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from iag.stellaris.execution.broker import ExecutionAuthority
from iag.stellaris.state.navigation_coverage import navigation_coverage

from .adapter import SaveWorldAdapter
from .allocation import OperationAllocator
from .broker import (
    ControlHandoffRequest,
    MovementPort,
    NativeBrokerAdapter,
)
from .control import (
    ControlOwner,
    ControlState,
    FleetControl,
    native_ai_may_execute,
    ogas_may_execute,
)
from .errors import (
    AuthorityError,
    MilitaryError,
    UnsupportedCapability,
)
from .formation import deployment_suggestions
from .model import (
    ArmyGroupSpec,
    CommandKind,
    CommandState,
    GroupOperationalState,
    MilitaryWorldView,
    OperationPlan,
    StrategicIntent,
)
from .planner import OperationPlanner
from .state import (
    CommandRecord,
    DurableMilitaryStore,
    GroupRuntime,
    MilitaryState,
    OperationProgress,
    OperationRecord,
)

WorldProvider = Callable[[str, int], Mapping[str, Any] | MilitaryWorldView]
HandoffExecutor = Callable[[ControlHandoffRequest], Any]


def _request_id(*parts: Any) -> str:
    encoded = "|".join(str(part) for part in parts).encode("utf-8")
    return "military:" + hashlib.sha256(encoded).hexdigest()[:40]


def _command_id(*parts: Any) -> str:
    encoded = "|".join(str(part) for part in parts).encode("utf-8")
    return "cmd:" + hashlib.sha256(encoded).hexdigest()[:24]


class MilitaryService:
    def __init__(
        self,
        store: DurableMilitaryStore | str | Path,
        *,
        world_adapter: SaveWorldAdapter | None = None,
        world_provider: WorldProvider | None = None,
        executor: Callable[[Any], Any] | None = None,
        authority: ExecutionAuthority | None = None,
        capabilities: Any | None = None,
        empire_kind: str = "llm",
        allocator: OperationAllocator | None = None,
        movement_port: MovementPort | None = None,
    ) -> None:
        self.store = (
            store
            if isinstance(store, DurableMilitaryStore)
            else DurableMilitaryStore(store)
        )
        self.world_adapter = world_adapter or SaveWorldAdapter()
        self.world_provider = world_provider
        self.executor = executor
        self.authority = authority
        self.capabilities = capabilities
        self.empire_kind = empire_kind
        self.planner = OperationPlanner()
        self.allocator = allocator or OperationAllocator()
        self.movement_port = movement_port

    def _coerce_world(
        self,
        world: Any,
        *,
        session_id: str,
        country_id: int,
    ) -> MilitaryWorldView:
        if isinstance(world, MilitaryWorldView):
            view = world
        elif isinstance(world, Mapping):
            if "graph" in world and "fleets" in world:
                view = MilitaryWorldView.from_dict(world)
            else:
                view = MilitaryWorldView.from_observation(world)
        elif hasattr(world, "fleet_profile") and hasattr(world, "identity"):
            view = self.world_adapter.from_snapshot(world, country_id=country_id)
        else:
            raise MilitaryError(
                "world must be a MilitaryWorldView, observation, or WorldSnapshot"
            )
        if view.session_id != session_id:
            raise MilitaryError("world session does not match the requested session")
        if view.country_id != int(country_id):
            raise MilitaryError("world country does not match the requested country")
        return view

    def _resolve_world(
        self,
        session_id: str,
        country_id: int,
        world: Any | None,
        state: MilitaryState | None = None,
    ) -> MilitaryWorldView:
        if world is None and self.world_provider is not None:
            world = self.world_provider(session_id, country_id)
        if world is None and state is not None and state.observed_world:
            world = state.observed_world
        if world is None:
            raise MilitaryError("no military world observation is available")
        return self._coerce_world(world, session_id=session_id, country_id=country_id)

    @staticmethod
    def _progress(plan: OperationPlan, world: MilitaryWorldView) -> OperationProgress:
        controlled = set(world.controlled_systems) & set(world.graph.nodes)
        completed = {
            task.task_id for task in plan.tasks if task.system_id in controlled
        }
        assault_done = plan.trunk[-1] in controlled
        flank_done = plan.formal_targets <= controlled
        return OperationProgress(
            controlled_systems=controlled,
            completed_tasks=completed,
            assault_done=assault_done,
            flank_done=flank_done,
            operation_done=assault_done and flank_done,
        )

    def _new_record(
        self, plan: OperationPlan, world: MilitaryWorldView
    ) -> OperationRecord:
        groups = {spec.group_id: GroupRuntime.from_spec(spec) for spec in plan.groups}
        controls: dict[int, FleetControl] = {}
        for spec in plan.groups:
            for fleet_id in (spec.flagship_fleet_id, *spec.member_fleet_ids):
                controls[fleet_id] = FleetControl(
                    fleet_id, state=ControlState.ACTIVE_TASK
                )
        return OperationRecord(
            plan=plan,
            controls=controls,
            groups=groups,
            desired={fleet_id: None for fleet_id in controls},
            progress=self._progress(plan, world),
            status=ControlState.ACTIVE_TASK,
        )

    @staticmethod
    def _effective_plan(record: OperationRecord) -> OperationPlan:
        specs: list[ArmyGroupSpec] = []
        for original in record.plan.groups:
            runtime = record.groups.get(
                original.group_id, GroupRuntime.from_spec(original)
            )
            specs.append(
                ArmyGroupSpec(
                    group_id=runtime.group_id,
                    role=runtime.role,
                    flagship_fleet_id=runtime.flagship_fleet_id,
                    member_fleet_ids=runtime.member_fleet_ids,
                    formation_level=runtime.formation_level,
                    anchor_system_id=runtime.anchor_system_id,
                    allow_emergency_reserve=original.allow_emergency_reserve,
                    reserve_flagship=original.reserve_flagship,
                )
            )
        return replace(record.plan, groups=tuple(specs))

    @staticmethod
    def _now_value(
        record: OperationRecord, world: MilitaryWorldView, now: float | None
    ) -> float:
        last = [
            float(item.get("last_time"))
            for item in record.stability.values()
            if item.get("last_time") is not None
        ]
        base = float(now) if now is not None else float(world.revision)
        if base <= 0:
            base = time.monotonic()
        if last:
            base = max(base, max(last) + 1.0)
        return base

    @staticmethod
    def _orphan_commands(record: OperationRecord, fleet_ids: Iterable[int]) -> None:
        selected = {int(value) for value in fleet_ids}
        for command in record.commands:
            if command.fleet_id in selected and command.active:
                command.state = CommandState.ORPHANED
                command.error = "control/task released; the native queue may still contain this command"

    @staticmethod
    def _reservation_payload(record: OperationRecord) -> dict[str, Any]:
        return {
            str(fleet_id): reservation.to_dict()
            for fleet_id, reservation in sorted(record.reservations.items())
        }

    @staticmethod
    def _status_from_controls(record: OperationRecord) -> ControlState:
        states = {control.state for control in record.controls.values()}
        if ControlState.ACTIVE_TASK in states:
            return ControlState.ACTIVE_TASK
        if ControlState.PENDING_FOR_TASK in states:
            return ControlState.PENDING_FOR_TASK
        return ControlState.IDLE

    @staticmethod
    def _fleet_owners(state: MilitaryState) -> dict[int, str]:
        owners: dict[int, str] = {}
        for operation in state.operations.values():
            for runtime in operation.groups.values():
                for fleet_id in (runtime.flagship_fleet_id, *runtime.member_fleet_ids):
                    owners[fleet_id] = operation.plan.operation_id
        return owners

    @staticmethod
    def _command_payload(command: CommandRecord) -> dict[str, Any]:
        return command.to_dict()

    def _group_payload(
        self, record: OperationRecord, runtime: GroupRuntime
    ) -> dict[str, Any]:
        controls = {
            str(fleet_id): {
                **record.controls[fleet_id].to_dict(),
                "ogas_may_execute": ogas_may_execute(
                    record.controls[fleet_id], empire_kind=self.empire_kind
                ),
                "human_ai_may_execute": native_ai_may_execute(
                    record.controls[fleet_id], empire_kind=self.empire_kind
                ),
            }
            for fleet_id in (runtime.flagship_fleet_id, *runtime.member_fleet_ids)
            if fleet_id in record.controls
        }
        return {
            **runtime.to_dict(),
            "reserve_flagship": record.plan.group(runtime.group_id).reserve_flagship,
            "controls": controls,
        }

    def _operation_payload(
        self,
        record: OperationRecord,
        world: MilitaryWorldView | None,
        *,
        executor: Callable[[Any], Any] | None = None,
        authority: ExecutionAuthority | None = None,
        movement_port: MovementPort | None = None,
    ) -> dict[str, Any]:
        active_executor = self.executor if executor is None else executor
        active_authority = self.authority if authority is None else authority
        active_movement = self.movement_port if movement_port is None else movement_port
        accepted = [
            command.to_dict()
            for command in record.commands
            if command.state
            in {
                CommandState.ACCEPTED,
                CommandState.ACCEPTED_PENDING,
                CommandState.UNKNOWN,
            }
        ]
        accepted_not_arrived = []
        for command in record.commands:
            if command.state not in {
                CommandState.ACCEPTED,
                CommandState.ACCEPTED_PENDING,
                CommandState.UNKNOWN,
            }:
                continue
            fleet = world.fleets.get(command.fleet_id) if world is not None else None
            if (
                fleet is not None
                and command.destination_system_id == fleet.system_id
                and not fleet.in_transit
            ):
                continue
            accepted_not_arrived.append(command.to_dict())
        suggestions = None
        if world is not None:
            suggestions = deployment_suggestions(
                self._effective_plan(record),
                world,
                desired=record.desired,
                commands=[command.to_dict() for command in record.commands],
            )
        warnings = list(record.warnings)
        if not active_executor and active_movement is None:
            warnings.append(
                "native executor is not configured; desired and reserved assignments are planning-only"
            )
        if not active_authority:
            warnings.append(
                "ExecutionAuthority is not configured; no native command will be prepared"
            )
        if active_movement is None:
            warnings.append(
                "current_move_offer_provider_unavailable; movement is planning-only"
            )
        if record.plan.player_directed and any(
            group.reserve_flagship is not True for group in record.plan.groups
        ):
            warnings.append(
                "player-directed movement includes the selected flagship unless a reserve was explicitly requested"
            )
        if record.progress.operation_done and record.status is ControlState.ACTIVE_TASK:
            warnings.append(
                "operation objective is observed complete; control remains ACTIVE_TASK until explicit release"
            )
        if accepted_not_arrived:
            warnings.append("accepted commands are not evidence of arrival or control")
        if not record.plan.direction_supported:
            warnings.append(
                f"unsupported direction {record.plan.direction.value!r} is metadata from a legacy plan; "
                "execution is paused until an explicit advance plan is submitted"
            )
        return {
            "schema": "iag.military_operation_status.v1",
            "session_id": record.plan.session_id,
            "country_id": record.plan.country_id,
            "operation_id": record.plan.operation_id,
            "name": record.plan.name,
            "revision": record.revision,
            "status": record.status.value,
            "direction": {
                "value": record.plan.direction.value,
                "supported": record.plan.direction_supported,
                "state": (
                    "active"
                    if record.plan.direction_supported
                    else "unsupported_paused"
                ),
            },
            "plan": record.plan.to_dict(),
            "groups": {
                group_id: self._group_payload(record, runtime)
                for group_id, runtime in sorted(record.groups.items())
            },
            "army_groups": [
                {
                    **self._group_payload(record, runtime),
                    "operation_id": record.plan.operation_id,
                }
                for _, runtime in sorted(record.groups.items())
            ],
            "desired": {
                str(fleet_id): task_id
                for fleet_id, task_id in sorted(record.desired.items())
            },
            "reserved": self._reservation_payload(record),
            "accepted": accepted,
            "accepted_not_arrived": accepted_not_arrived,
            "arrived": {
                str(fleet_id): value
                for fleet_id, value in sorted(record.arrived.items())
            },
            "commands": [
                self._command_payload(command) for command in record.commands[-128:]
            ],
            "progress": record.progress.to_dict(),
            "allocation": record.allocation,
            "deployment_suggestions": suggestions,
            "handoff": record.handoff,
            "execution": {
                "executor_configured": active_executor is not None,
                "movement_port_configured": active_movement is not None,
                "authority_configured": active_authority is not None,
                "capabilities_supplied": self.capabilities is not None,
            },
            "warnings": warnings,
            "limitations": [
                "no game calibration, live combat outcome, or native effect verification is claimed",
                "accepted is not arrived; arrival is not control; control is not victory",
                "attack-line and flank systems must have explicit observed hyperlane edges",
                "Level0 native follow behavior is not modeled",
            ],
            "native_follow": {
                "supported": False,
                "reason": "No verified native follow command is registered; FOLLOW_ON is an independent whole-fleet group, not Level0 follow behavior",
            },
        }

    def _all_group_payloads(
        self,
        state: MilitaryState,
        world: MilitaryWorldView | None,
    ) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        for group_id, value in sorted(state.group_templates.items()):
            groups.append(
                {
                    **dict(value),
                    "group_id": group_id,
                    "operation_id": None,
                    "status": "DRAFT",
                    "name": f"ArmyGroup {group_id}",
                }
            )
        for record in state.operations.values():
            for group_id, runtime in sorted(record.groups.items()):
                groups.append(
                    {
                        **runtime.to_dict(),
                        "operation_id": record.plan.operation_id,
                        "status": record.status.value,
                        "name": f"{record.plan.name} / {group_id}",
                        "progress": record.progress.to_dict(),
                    }
                )
        return groups

    def map(
        self,
        session_id: str,
        country_id: int,
        *,
        world: Any | None = None,
    ) -> dict[str, Any]:
        with self.store.transaction(session_id, country_id) as state:
            view = self._resolve_world(session_id, country_id, world, state)
            state.observed_world = view.to_dict()
            operations = []
            for record in state.operations.values():
                operations.append(
                    {
                        "operation_id": record.plan.operation_id,
                        "name": record.plan.name,
                        "status": record.status.value,
                        "direction": record.plan.direction.value,
                        "direction_supported": record.plan.direction_supported,
                        "direction_state": (
                            "active"
                            if record.plan.direction_supported
                            else "unsupported_paused"
                        ),
                        "trunk": list(record.plan.trunk),
                        "tasks": [task.to_dict() for task in record.plan.tasks],
                        "flank_system_ids": sorted(
                            task.system_id
                            for task in record.plan.tasks
                            if task.role.value == "FLANK"
                        ),
                        "left_flank_system_ids": list(
                            record.plan.left_flank_system_ids
                        ),
                        "right_flank_system_ids": list(
                            record.plan.right_flank_system_ids
                        ),
                        "required_power": next(
                            (
                                task.required_power
                                for task in record.plan.tasks
                                if task.role.value == "ASSAULT"
                            ),
                            1.0,
                        ),
                        "formal_targets": sorted(record.plan.formal_targets),
                        "groups": [
                            {
                                **runtime.to_dict(),
                                "operation_id": record.plan.operation_id,
                                "name": f"{record.plan.name} / {key}",
                            }
                            for key, runtime in sorted(record.groups.items())
                        ],
                        "progress": record.progress.to_dict(),
                    }
                )
            return {
                "schema": "iag.military_map.v1",
                "navigation_coverage": navigation_coverage(),
                "session_id": session_id,
                "country_id": int(country_id),
                "snapshot_id": view.snapshot_id,
                "game_date": view.game_date,
                "visibility": view.visibility,
                "edge_source": view.graph.edge_source,
                "edges": [
                    {"source": source, "target": target}
                    for source in sorted(view.graph.edges)
                    for target in view.graph.edges[source]
                ],
                "systems": [
                    {
                        "system_id": system_id,
                        "name": view.graph.system_names.get(system_id),
                        "controlled": system_id in view.controlled_systems,
                        "enemy_power": view.enemy_power.get(system_id),
                        "enemy_power_unknown": system_id in view.unknown_enemy_systems,
                    }
                    for system_id in sorted(view.graph.nodes)
                ],
                "fleets": {
                    str(fleet_id): fleet.to_dict()
                    for fleet_id, fleet in sorted(view.fleets.items())
                },
                "controlled_systems": sorted(view.controlled_systems),
                "unknown_enemy_systems": sorted(view.unknown_enemy_systems),
                "operations": operations,
                "groups": self._all_group_payloads(state, view),
                "army_groups": self._all_group_payloads(state, view),
                "native_follow": {
                    "supported": False,
                    "reason": "No verified native follow command is registered; FOLLOW_ON is an independent whole-fleet group, not Level0 follow behavior",
                },
                "warnings": list(view.warnings),
            }

    def status(
        self,
        session_id: str,
        country_id: int,
        operation_id: str | None = None,
        *,
        world: Any | None = None,
        executor: Callable[[Any], Any] | None = None,
        authority: ExecutionAuthority | None = None,
        movement_port: MovementPort | None = None,
    ) -> dict[str, Any]:
        state = self.store.load(session_id, country_id)
        view = None
        if world is not None or state.observed_world is not None:
            try:
                view = self._resolve_world(session_id, country_id, world, state)
            except MilitaryError:
                view = None
        fleets = (
            None
            if view is None
            else [fleet.to_dict() for _, fleet in sorted(view.fleets.items())]
        )
        if operation_id is not None:
            return {
                **self._operation_payload(
                    state.operation(operation_id),
                    view,
                    executor=executor,
                    authority=authority,
                    movement_port=movement_port,
                ),
                "fleets": fleets,
            }
        return {
            "schema": "iag.military_status_summary.v1",
            "session_id": session_id,
            "country_id": int(country_id),
            "fleets": fleets,
            "groups": self._all_group_payloads(state, view),
            "army_groups": self._all_group_payloads(state, view),
            "operations": [
                self._operation_payload(
                    record,
                    view,
                    executor=executor,
                    authority=authority,
                    movement_port=movement_port,
                )
                for record in state.operations.values()
            ],
            "observed_snapshot_id": (state.observed_world or {}).get("snapshot_id"),
        }

    def create_group(
        self,
        session_id: str,
        country_id: int,
        group: Mapping[str, Any],
        *,
        operation_id: str | None = None,
        world: Any | None = None,
    ) -> dict[str, Any]:
        """Create a durable ArmyGroup draft or attach a group to an operation.

        The desktop group editor can persist a pre-operation draft without a
        strategic endpoint. When an operation already exists, pass operation_id
        to attach the group there. The operation create payload can still carry
        embedded groups directly.
        """

        spec = ArmyGroupSpec.from_mapping(group)
        with self.store.transaction(session_id, country_id) as state:
            view = self._resolve_world(session_id, country_id, world, state)
            owners = self._fleet_owners(state)
            collisions = sorted(
                fleet_id
                for fleet_id in (spec.flagship_fleet_id, *spec.member_fleet_ids)
                if fleet_id in owners
            )
            if collisions:
                raise MilitaryError(
                    "whole fleets already belong to another operation: "
                    + ", ".join(str(value) for value in collisions)
                )
            (spec,) = self.planner._validate_groups((spec,), view)
            if operation_id is None:
                if spec.group_id in state.group_templates:
                    raise MilitaryError(f"group draft {spec.group_id!r} already exists")
                for record in state.operations.values():
                    if spec.group_id in record.groups:
                        raise MilitaryError(
                            f"group {spec.group_id!r} already belongs to an operation"
                        )
                state.group_templates[spec.group_id] = spec.to_dict()
                state.observed_world = view.to_dict()
                return {
                    "schema": "iag.military_group.v1",
                    "session_id": session_id,
                    "country_id": int(country_id),
                    "operation_id": None,
                    "status": "DRAFT",
                    "group": spec.to_dict(),
                    "groups": self._all_group_payloads(state, view),
                    "warnings": [
                        "group draft is not executing; include it when creating or editing an operation"
                    ],
                    "native_follow": {
                        "supported": False,
                        "reason": "No verified native follow command is registered; FOLLOW_ON is an independent whole-fleet group, not Level0 follow behavior",
                    },
                }
            record = state.operation(operation_id)
            if spec.group_id in record.groups:
                raise MilitaryError(
                    f"group {spec.group_id!r} already exists in this operation"
                )
            all_groups = (*record.plan.groups, spec)
            all_groups = self.planner._validate_groups(all_groups, view)
            record.plan = replace(
                record.plan, groups=all_groups, revision=record.plan.revision + 1
            )
            record.groups[spec.group_id] = GroupRuntime.from_spec(spec)
            for fleet_id in (spec.flagship_fleet_id, *spec.member_fleet_ids):
                control = record.controls.setdefault(
                    fleet_id,
                    FleetControl(
                        fleet_id,
                        state=ControlState.ACTIVE_TASK
                        if record.status is ControlState.ACTIVE_TASK
                        else ControlState.IDLE,
                    ),
                )
                if (
                    record.status is ControlState.ACTIVE_TASK
                    and not control.manual_override
                ):
                    control.state = ControlState.ACTIVE_TASK
                record.desired.setdefault(fleet_id, None)
            record.revision += 1
            state.group_templates.pop(spec.group_id, None)
            state.observed_world = view.to_dict()
            payload = self._operation_payload(record, view)
            payload["group"] = spec.to_dict()
            return payload

    def create(
        self,
        session_id: str,
        country_id: int,
        intent: StrategicIntent | Mapping[str, Any],
        world: Any,
        *,
        authority: ExecutionAuthority | None = None,
        executor: Callable[[Any], Any] | None = None,
        movement_port: MovementPort | None = None,
    ) -> dict[str, Any]:
        raw = None if isinstance(intent, StrategicIntent) else dict(intent)
        if (
            raw is not None
            and raw.get("group_id")
            and not any(
                key in raw
                for key in ("start_system_id", "endpoint_system_id", "attack_line")
            )
        ):
            return self.create_group(
                session_id,
                country_id,
                raw,
                operation_id=raw.get("operation_id") or None,
                world=world,
            )
        with self.store.transaction(session_id, country_id) as state:
            view = self._resolve_world(session_id, country_id, world, state)
            if raw is not None:
                if not raw.get("operation_id"):
                    raw["operation_id"] = f"op-{uuid.uuid4().hex[:16]}"
                groups = raw.get("groups")
                if not groups and raw.get("group_id"):
                    template = state.group_templates.get(str(raw["group_id"]))
                    if template is not None:
                        raw["groups"] = [template]
                normalized = StrategicIntent.from_mapping(raw)
            else:
                normalized = intent
            if normalized.operation_id in state.operations:
                raise MilitaryError(
                    f"operation {normalized.operation_id!r} already exists"
                )
            plan = self.planner.plan(normalized, view)
            owners = self._fleet_owners(state)
            collisions = sorted(
                fleet_id
                for runtime in (
                    (spec.flagship_fleet_id, *spec.member_fleet_ids)
                    for spec in plan.groups
                )
                for fleet_id in runtime
                if fleet_id in owners
            )
            if collisions:
                raise MilitaryError(
                    "whole fleets already belong to another operation: "
                    + ", ".join(str(value) for value in collisions)
                )
            record = self._new_record(plan, view)
            state.operations[plan.operation_id] = record
            for spec in plan.groups:
                state.group_templates.pop(spec.group_id, None)
            state.observed_world = view.to_dict()
            return self._operation_payload(
                record,
                view,
                executor=executor,
                authority=authority,
                movement_port=movement_port,
            )

    def edit(
        self,
        session_id: str,
        country_id: int,
        operation_id: str,
        *,
        attack_line: Sequence[int] | None = None,
        endpoint: int | None = None,
        flank_system_ids: Sequence[int] | None = None,
        left_flank_system_ids: Sequence[int] | None = None,
        right_flank_system_ids: Sequence[int] | None = None,
        weights: Mapping[int, float] | None = None,
        group_updates: Sequence[Mapping[str, Any]] | None = None,
        resume: bool = False,
        replace_endpoint: bool = False,
        name: str | None = None,
        required_power: float | None = None,
        flank_required_power: float | None = None,
        direction: str | None = None,
        world: Any | None = None,
        authority: ExecutionAuthority | None = None,
        executor: Callable[[Any], Any] | None = None,
    ) -> dict[str, Any]:
        with self.store.transaction(session_id, country_id) as state:
            view = self._resolve_world(session_id, country_id, world, state)
            record = state.operation(operation_id)
            new_plan = self.planner.edit(
                record.plan,
                view,
                attack_line=attack_line,
                endpoint=endpoint,
                flank_system_ids=flank_system_ids,
                left_flank_system_ids=left_flank_system_ids,
                right_flank_system_ids=right_flank_system_ids,
                weights=weights,
                group_updates=group_updates,
                replace_endpoint=replace_endpoint,
                direction=direction,
                name=name,
                required_power=required_power,
                flank_required_power=flank_required_power,
            )
            owners = self._fleet_owners(state)
            collisions = sorted(
                fleet_id
                for spec in new_plan.groups
                for fleet_id in (spec.flagship_fleet_id, *spec.member_fleet_ids)
                if owners.get(fleet_id) not in (None, operation_id)
            )
            if collisions:
                raise MilitaryError(
                    "whole fleets already belong to another operation: "
                    + ", ".join(str(value) for value in collisions)
                )
            {task.task_id for task in record.plan.tasks}
            new_tasks = {task.task_id for task in new_plan.tasks}
            for command in record.commands:
                if (
                    command.active
                    and command.task_id
                    and command.task_id not in new_tasks
                ):
                    raise MilitaryError(
                        f"cannot remove task {command.task_id!r} while command {command.command_id} is unresolved"
                    )
            record.plan = new_plan
            record.revision += 1
            existing = dict(record.groups)
            record.groups = {}
            active = record.status is ControlState.ACTIVE_TASK or resume
            updated_group_ids = {
                str(update.get("group_id"))
                for update in (group_updates or ())
                if isinstance(update, Mapping)
            }
            for spec in new_plan.groups:
                runtime = existing.get(spec.group_id)
                if runtime is None:
                    runtime = GroupRuntime.from_spec(spec)
                else:
                    runtime.role = spec.role
                    runtime.flagship_fleet_id = spec.flagship_fleet_id
                    runtime.member_fleet_ids = spec.member_fleet_ids
                    runtime.formation_level = spec.formation_level
                    runtime.anchor_system_id = spec.anchor_system_id
                    runtime.anchor_target_system_id = None
                    if spec.group_id in updated_group_ids:
                        runtime.operational_state = GroupOperationalState.READY
                        runtime.successor_fleet_id = None
                        runtime.flagship_alive = True
                        runtime.warnings.append(
                            "explicit group edit reset the operational formation state"
                        )
                record.groups[spec.group_id] = runtime
            valid_fleets = {
                fleet_id
                for runtime in record.groups.values()
                for fleet_id in (runtime.flagship_fleet_id, *runtime.member_fleet_ids)
            }
            for fleet_id in list(record.controls):
                if fleet_id not in valid_fleets:
                    record.controls[fleet_id].release_control(owner=ControlOwner.HUMAN)
                    record.controls.pop(fleet_id, None)
                    record.desired.pop(fleet_id, None)
                    record.reservations.pop(fleet_id, None)
            for fleet_id in sorted(valid_fleets):
                control = record.controls.setdefault(
                    fleet_id,
                    FleetControl(
                        fleet_id,
                        state=ControlState.ACTIVE_TASK if active else ControlState.IDLE,
                    ),
                )
                if active and not control.manual_override:
                    control.state = ControlState.ACTIVE_TASK
                    control.owner = ControlOwner.OGAS
            for fleet_id in list(record.desired):
                if record.desired[fleet_id] not in new_tasks:
                    record.desired[fleet_id] = None
                    record.reservations.pop(fleet_id, None)
            if resume:
                record.status = ControlState.ACTIVE_TASK
                record.handoff = None
            return self._operation_payload(
                record,
                view,
                executor=executor,
                authority=authority,
            )

    def release(
        self,
        session_id: str,
        country_id: int,
        operation_id: str | None = None,
        *,
        scope: str = "task",
        group_id: str | None = None,
        fleet_ids: Sequence[int] | None = None,
        assign_to: str | None = None,
        reason: str = "",
        handoff_executor: HandoffExecutor | None = None,
        handoff_action_type: str | None = None,
    ) -> dict[str, Any]:
        if scope not in {"task", "control"}:
            raise MilitaryError("release scope must be task or control")
        with self.store.transaction(session_id, country_id) as state:
            if operation_id is None:
                matches = [
                    record
                    for record in state.operations.values()
                    if group_id is not None and group_id in record.groups
                ]
                if len(matches) == 1:
                    record = matches[0]
                    operation_id = record.plan.operation_id
                elif not matches and len(state.operations) == 1:
                    record = next(iter(state.operations.values()))
                    operation_id = record.plan.operation_id
                else:
                    raise MilitaryError(
                        "release requires operation_id when the group/operation is ambiguous"
                    )
            else:
                record = state.operation(operation_id)
            if fleet_ids is not None:
                selected = tuple(int(value) for value in fleet_ids)
                missing = [
                    fleet_id for fleet_id in selected if fleet_id not in record.controls
                ]
                if missing:
                    raise MilitaryError(f"release references unowned fleets: {missing}")
            elif group_id is not None:
                runtime = record.group(group_id)
                selected = (runtime.flagship_fleet_id, *runtime.member_fleet_ids)
            else:
                selected = tuple(sorted(record.controls))
            release_meta: dict[str, Any] = {
                "scope": scope,
                "fleet_ids": list(selected),
                "reason": reason,
            }
            if scope == "task":
                for fleet_id in selected:
                    record.controls[fleet_id].release_task()
                    record.desired[fleet_id] = None
                    record.clear_reservation(fleet_id)
                self._orphan_commands(record, selected)
                record.status = self._status_from_controls(record)
                if record.status is ControlState.ACTIVE_TASK:
                    pass
                elif record.status is ControlState.IDLE:
                    # A task release with no remaining owner is still pending a
                    # task assignment rather than an implicit control release.
                    record.status = ControlState.PENDING_FOR_TASK
                record.handoff = None
                release_meta.update(
                    {
                        "released": True,
                        "control_state": record.status.value,
                        "accepted_commands_orphaned": True,
                    }
                )
            elif assign_to == "human_ai":
                request = ControlHandoffRequest(
                    operation_id=operation_id,
                    session_id=session_id,
                    country_id=int(country_id),
                    fleet_ids=selected,
                    assign_to="human_ai",
                    snapshot_id=str(
                        (state.observed_world or {}).get("snapshot_id") or ""
                    ),
                    revision=int((state.observed_world or {}).get("revision", 0)),
                    game_date=(state.observed_world or {}).get("game_date"),
                    authority=self.authority,
                    action_type=handoff_action_type,
                )
                try:
                    outcome = NativeBrokerAdapter().release_to_human_ai(
                        request,
                        executor=handoff_executor,
                    )
                except AuthorityError as error:
                    outcome = None
                    record.handoff = {
                        "assign_to": "human_ai",
                        "state": "authority_denied",
                        "verified_by_save": False,
                        "transferred": False,
                        "raw_status": None,
                        "error": str(error),
                        "affected_fleets": list(selected),
                    }
                    record.warnings.append(
                        "human_ai handoff was denied before send; OGAS control was not marked released"
                    )
                    release_meta.update(
                        {
                            "released": False,
                            "transferred": False,
                            "pending_unsupported": False,
                            "authority_denied": True,
                            "control_state": record.status.value,
                            "handoff": record.handoff,
                        }
                    )
                if outcome is not None and outcome.accepted:
                    for fleet_id in selected:
                        record.controls[fleet_id].release_control(
                            owner=ControlOwner.HUMAN_AI
                        )
                        record.desired[fleet_id] = None
                        record.clear_reservation(fleet_id)
                    self._orphan_commands(record, selected)
                    record.status = self._status_from_controls(record)
                    verified = outcome.raw_status == "confirmed_by_save"
                    record.handoff = {
                        "assign_to": "human_ai",
                        "state": "accepted",
                        "verified_by_save": verified,
                        "transferred": verified,
                        "accepted_not_verified": not verified,
                        "raw_status": outcome.raw_status,
                        "error": outcome.error,
                        "affected_fleets": list(selected),
                    }
                    release_meta.update(
                        {
                            "released": True,
                            "transferred": verified,
                            "pending_unsupported": False,
                            "control_state": ControlState.IDLE.value,
                            "handoff": record.handoff,
                        }
                    )
                elif outcome is not None:
                    unsupported = outcome.status == "unsupported"
                    record.handoff = {
                        "assign_to": "human_ai",
                        "state": "pending_unsupported"
                        if unsupported
                        else outcome.status,
                        "verified_by_save": False,
                        "transferred": False,
                        "raw_status": outcome.raw_status,
                        "error": outcome.error,
                        "affected_fleets": list(selected),
                    }
                    record.warnings.append(
                        "human_ai handoff is pending unsupported; OGAS control was not marked released"
                        if unsupported
                        else f"human_ai handoff was not accepted: {outcome.status}"
                    )
                    release_meta.update(
                        {
                            "released": False,
                            "transferred": False,
                            "pending_unsupported": unsupported,
                            "control_state": record.status.value,
                            "handoff": record.handoff,
                        }
                    )
            else:
                for fleet_id in selected:
                    record.controls[fleet_id].release_control(owner=ControlOwner.HUMAN)
                    record.desired[fleet_id] = None
                    record.clear_reservation(fleet_id)
                self._orphan_commands(record, selected)
                record.status = self._status_from_controls(record)
                record.handoff = None
                release_meta.update(
                    {
                        "released": True,
                        "transferred": False,
                        "pending_unsupported": False,
                        "control_state": ControlState.IDLE.value,
                    }
                )
            record.revision += 1
            payload = self._operation_payload(record, None)
            payload["release"] = release_meta
            return payload

    def _select_successor(
        self,
        runtime: GroupRuntime,
        world: MilitaryWorldView,
    ) -> int | None:
        candidates = []
        for fleet_id in runtime.member_fleet_ids:
            fleet = world.fleets.get(fleet_id)
            if fleet is None or not fleet.alive or fleet.manual or not fleet.can_move:
                continue
            candidates.append(fleet)
        if not candidates:
            return None
        candidates.sort(
            key=lambda fleet: (fleet.in_transit, -fleet.power, fleet.fleet_id)
        )
        return candidates[0].fleet_id

    def _reconcile(self, record: OperationRecord, world: MilitaryWorldView) -> None:
        record.progress = self._progress(record.plan, world)
        for fleet_id, control in record.controls.items():
            fleet = world.fleets.get(fleet_id)
            if fleet is not None and fleet.manual and not control.manual_override:
                control.observe_manual_order()
                record.desired[fleet_id] = None
                record.clear_reservation(fleet_id)
                record.warnings.append(
                    f"fleet {fleet_id} has a human/manual order; automatic control is paused for that fleet"
                )
        for command in record.commands:
            if not command.active:
                continue
            fleet = world.fleets.get(command.fleet_id)
            if fleet is None:
                command.state = CommandState.FAILED
                command.error = "fleet is no longer observed"
                if (
                    record.reservations.get(command.fleet_id, None)
                    and record.reservations[command.fleet_id].command_id
                    == command.command_id
                ):
                    record.clear_reservation(command.fleet_id)
                continue
            if fleet.manual:
                command.state = CommandState.ORPHANED
                command.error = "human/manual control took the fleet; native command was not cancelled"
                record.clear_reservation(command.fleet_id)
                continue
            if (
                command.kind is CommandKind.MOVE
                and command.destination_system_id == fleet.system_id
                and not fleet.in_transit
            ):
                command.state = CommandState.ARRIVED
                command.arrived_at = command.arrived_at or time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                )
                record.arrived[command.fleet_id] = {
                    "system_id": fleet.system_id,
                    "arrived_at": command.arrived_at,
                    "command_id": command.command_id,
                    "control_observed": fleet.system_id in world.controlled_systems,
                }
                if command.anchor_move and command.group_id in record.groups:
                    runtime = record.groups[command.group_id]
                    runtime.anchor_system_id = int(
                        runtime.anchor_system_id
                        if command.destination_system_id is None
                        else command.destination_system_id
                    )
                    runtime.anchor_target_system_id = None
                    if runtime.operational_state is GroupOperationalState.MANEUVERING:
                        runtime.operational_state = GroupOperationalState.READY
                if (
                    record.reservations.get(command.fleet_id, None)
                    and record.reservations[command.fleet_id].command_id
                    == command.command_id
                ):
                    record.clear_reservation(command.fleet_id)
        for command in record.commands:
            if (
                command.anchor_move
                and command.state
                in {
                    CommandState.FAILED,
                    CommandState.REJECTED,
                    CommandState.CANCELLED,
                    CommandState.ORPHANED,
                }
                and command.group_id in record.groups
            ):
                runtime = record.groups[command.group_id]
                if runtime.operational_state is GroupOperationalState.MANEUVERING:
                    runtime.operational_state = GroupOperationalState.READY
                    runtime.anchor_target_system_id = None
                    runtime.warnings.append(
                        "anchor move ended without arrival; frozen at the previous anchor"
                    )
        for runtime in record.groups.values():
            flagship = world.fleets.get(runtime.flagship_fleet_id)
            if flagship is None:
                if "missing flagship observation" not in " ".join(runtime.warnings):
                    runtime.warnings.append(
                        "missing flagship observation; anchor is frozen"
                    )
                continue
            if flagship.manual:
                if "manual flagship" not in " ".join(runtime.warnings):
                    runtime.warnings.append(
                        "manual flagship; OGAS will not override its anchor"
                    )
                continue
            if not flagship.alive and runtime.operational_state not in {
                GroupOperationalState.SUCCESSION,
                GroupOperationalState.INCAPACITATED,
            }:
                runtime.flagship_alive = False
                successor = self._select_successor(runtime, world)
                runtime.successor_fleet_id = successor
                runtime.operational_state = (
                    GroupOperationalState.SUCCESSION
                    if successor is not None
                    else GroupOperationalState.INCAPACITATED
                )
                old_control = record.controls.get(runtime.flagship_fleet_id)
                if old_control is not None and not flagship.alive:
                    old_control.release_control(owner=ControlOwner.OGAS)
                runtime.warnings.append(
                    "flagship loss; anchor frozen"
                    + (
                        f"; successor {successor} awaiting arrival"
                        if successor is not None
                        else "; no successor"
                    )
                )
                record.warnings.append(
                    f"group {runtime.group_id}: flagship lost; "
                    + (
                        f"successor {successor} frozen at anchor {runtime.anchor_system_id}"
                        if successor is not None
                        else "group incapacitated"
                    )
                )
                continue
            if runtime.operational_state is GroupOperationalState.SUCCESSION:
                successor = runtime.successor_fleet_id
                observation = (
                    world.fleets.get(successor) if successor is not None else None
                )
                if observation is None or not observation.alive:
                    runtime.operational_state = GroupOperationalState.INCAPACITATED
                    runtime.warnings.append(
                        "successor is missing or dead; explicit recovery required"
                    )
                    continue
                if (
                    observation.manual
                    or observation.system_id != runtime.anchor_system_id
                    or observation.in_transit
                ):
                    if observation.manual:
                        runtime.warnings.append(
                            "successor is under manual control; explicit return is required"
                        )
                    continue
                runtime.member_fleet_ids = tuple(
                    value for value in runtime.member_fleet_ids if value != successor
                )
                runtime.flagship_fleet_id = int(successor)
                runtime.successor_fleet_id = None
                runtime.flagship_alive = True
                runtime.operational_state = GroupOperationalState.READY
                record.controls.setdefault(
                    runtime.flagship_fleet_id,
                    FleetControl(
                        runtime.flagship_fleet_id, state=ControlState.ACTIVE_TASK
                    ),
                )
                if (
                    runtime.flagship_fleet_id in record.controls
                    and record.status is ControlState.ACTIVE_TASK
                ):
                    record.controls[
                        runtime.flagship_fleet_id
                    ].state = ControlState.ACTIVE_TASK
                record.warnings.append(
                    f"group {runtime.group_id}: successor {successor} arrived at frozen anchor; formation restored"
                )

    def _dispatch(
        self,
        record: OperationRecord,
        world: MilitaryWorldView,
        *,
        authority: ExecutionAuthority | None,
        executor: Callable[[Any], Any] | None,
        now: float,
        capabilities: Any | None = None,
        movement_port: MovementPort | None = None,
    ) -> None:
        effective = self._effective_plan(record)
        active_executor = self.executor if executor is None else executor
        active_authority = self.authority if authority is None else authority
        active_movement = self.movement_port if movement_port is None else movement_port
        if active_authority is None:
            return
        adapter = NativeBrokerAdapter(
            active_executor,
            capabilities=self.capabilities if capabilities is None else capabilities,
            movement_port=active_movement,
        )
        for runtime in record.groups.values():
            if runtime.operational_state in {
                GroupOperationalState.INCAPACITATED,
                GroupOperationalState.SUCCESSION,
            }:
                continue
            fleet_ids = [runtime.flagship_fleet_id, *runtime.member_fleet_ids]
            for fleet_id in fleet_ids:
                control = record.controls.get(fleet_id)
                if (
                    control is None
                    or control.state is not ControlState.ACTIVE_TASK
                    or control.manual_override
                ):
                    continue
                if record.command_for(fleet_id) is not None:
                    continue
                task_id = record.desired.get(fleet_id)
                if not task_id:
                    continue
                try:
                    task = effective.task(task_id)
                except MilitaryError:
                    continue
                fleet = world.fleets.get(fleet_id)
                if fleet is None or not fleet.alive or fleet.manual or fleet.in_transit:
                    continue
                if fleet.system_id is None or fleet.system_id not in world.graph.nodes:
                    record.warnings.append(f"fleet {fleet_id}: position is unknown")
                    continue
                if fleet.system_id == task.system_id:
                    record.arrived[fleet_id] = {
                        "system_id": fleet.system_id,
                        "arrived_at": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                        ),
                        "command_id": None,
                        "control_observed": fleet.system_id in world.controlled_systems,
                    }
                    continue
                route = world.route(fleet.system_id, task.system_id)
                if route is None:
                    record.warnings.append(
                        f"fleet {fleet_id}: no explicit observed route to task system {task.system_id}"
                    )
                    continue
                kind = (
                    CommandKind.ATTACK
                    if task.target_fleet_id is not None
                    else CommandKind.MOVE
                )
                if kind is CommandKind.ATTACK and active_executor is None:
                    record.warnings.append(
                        f"fleet {fleet_id}: attack_executor_unavailable"
                    )
                    continue
                request_id = _request_id(
                    record.plan.operation_id,
                    runtime.group_id,
                    fleet_id,
                    task_id,
                    record.revision,
                    len(record.commands),
                )
                command_id = _command_id(request_id)
                try:
                    if kind is CommandKind.ATTACK:
                        prepared = adapter.prepare_attack(
                            world,
                            fleet_id=fleet_id,
                            target_fleet_id=int(task.target_fleet_id),
                            request_id=request_id,
                            intent_id=f"{record.plan.operation_id}:{task_id}:{fleet_id}",
                            authority=active_authority,
                        )
                    else:
                        prepared = adapter.prepare_move(
                            world,
                            fleet_id=fleet_id,
                            destination_system_id=task.system_id,
                            request_id=request_id,
                            intent_id=f"{record.plan.operation_id}:{task_id}:{fleet_id}",
                            authority=active_authority,
                        )
                    outcome = adapter.execute(prepared)
                except (AuthorityError, UnsupportedCapability, MilitaryError) as error:
                    record.warnings.append(
                        f"fleet {fleet_id}: command not dispatched: {error}"
                    )
                    record.clear_reservation(fleet_id)
                    continue
                command = CommandRecord(
                    command_id=command_id,
                    fleet_id=fleet_id,
                    task_id=task_id,
                    group_id=runtime.group_id,
                    kind=kind,
                    destination_system_id=task.system_id,
                    target_fleet_id=task.target_fleet_id,
                    route=route,
                    state=(
                        CommandState.ACCEPTED
                        if outcome.status == "accepted"
                        else CommandState.ACCEPTED_PENDING
                        if outcome.status == "accepted_pending"
                        else CommandState.REJECTED
                        if outcome.status == "rejected"
                        else CommandState.UNKNOWN
                        if outcome.status in {"unknown", "unsupported"}
                        else CommandState.FAILED
                    ),
                    request_id=request_id,
                    accepted_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    if outcome.accepted
                    else None,
                    result_status=outcome.raw_status or outcome.status,
                    evidence=dict(outcome.evidence),
                    error=outcome.error,
                )
                if outcome.accepted or outcome.unknown:
                    record.reserve(
                        fleet_id,
                        task_id,
                        runtime.group_id,
                        command_id=command_id,
                    )
                    if control.task_id is None:
                        control.assign_task(task_id)
                else:
                    record.clear_reservation(fleet_id)
                record.commands.append(command)
        suggestions = deployment_suggestions(
            effective,
            world,
            desired=record.desired,
            commands=[command.to_dict() for command in record.commands],
        )
        for runtime in record.groups.values():
            if runtime.operational_state is not GroupOperationalState.READY:
                continue
            group_suggestion = suggestions.get("groups", {}).get(runtime.group_id, {})
            anchor_move = group_suggestion.get("anchor_move")
            if not anchor_move:
                continue
            flagship_id = int(anchor_move["fleet_id"])
            control = record.controls.get(flagship_id)
            if control is None or control.manual_override:
                continue
            if record.command_for(flagship_id) is not None:
                continue
            if record.desired.get(flagship_id) is not None:
                continue
            fleet = world.fleets.get(flagship_id)
            if fleet is None or not fleet.alive or fleet.manual or fleet.in_transit:
                continue
            destination = int(anchor_move["anchor_system_id"])
            route = tuple(int(value) for value in anchor_move.get("route", ()))
            if not route:
                continue
            request_id = _request_id(
                record.plan.operation_id,
                runtime.group_id,
                flagship_id,
                "anchor",
                destination,
                record.revision,
                len(record.commands),
            )
            command_id = _command_id(request_id)
            try:
                prepared = adapter.prepare_move(
                    world,
                    fleet_id=flagship_id,
                    destination_system_id=destination,
                    request_id=request_id,
                    intent_id=f"{record.plan.operation_id}:anchor:{runtime.group_id}",
                    authority=active_authority,
                )
                outcome = adapter.execute(prepared)
            except (AuthorityError, UnsupportedCapability, MilitaryError) as error:
                record.warnings.append(
                    f"group {runtime.group_id}: anchor move not dispatched: {error}"
                )
                record.clear_reservation(flagship_id)
                continue
            command = CommandRecord(
                command_id=command_id,
                fleet_id=flagship_id,
                task_id=f"anchor:{runtime.group_id}",
                group_id=runtime.group_id,
                kind=CommandKind.MOVE,
                destination_system_id=destination,
                target_fleet_id=None,
                route=route,
                state=(
                    CommandState.ACCEPTED
                    if outcome.status == "accepted"
                    else CommandState.ACCEPTED_PENDING
                    if outcome.status == "accepted_pending"
                    else CommandState.REJECTED
                    if outcome.status == "rejected"
                    else CommandState.UNKNOWN
                    if outcome.status in {"unknown", "unsupported"}
                    else CommandState.FAILED
                ),
                request_id=request_id,
                accepted_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                if outcome.accepted
                else None,
                result_status=outcome.raw_status or outcome.status,
                evidence=dict(outcome.evidence),
                error=outcome.error,
                anchor_move=True,
            )
            if outcome.accepted or outcome.unknown:
                record.reserve(
                    flagship_id,
                    f"anchor:{runtime.group_id}",
                    runtime.group_id,
                    command_id=command_id,
                )
                runtime.anchor_target_system_id = destination
                runtime.operational_state = GroupOperationalState.MANEUVERING
            else:
                record.clear_reservation(flagship_id)
            record.commands.append(command)

    def tick(
        self,
        session_id: str,
        country_id: int,
        *,
        world: Any | None = None,
        authority: ExecutionAuthority | None = None,
        executor: Callable[[Any], Any] | None = None,
        now: float | None = None,
        operation_id: str | None = None,
        capabilities: Any | None = None,
        movement_port: MovementPort | None = None,
    ) -> dict[str, Any]:
        with self.store.transaction(session_id, country_id) as state:
            view = self._resolve_world(session_id, country_id, world, state)
            state.observed_world = view.to_dict()
            selected = (
                [state.operation(operation_id)]
                if operation_id is not None
                else list(state.operations.values())
            )
            for record in selected:
                self._reconcile(record, view)
                if not record.plan.direction_supported:
                    warning = (
                        f"operation direction {record.plan.direction.value!r} is unsupported; "
                        "execution is paused and no native command was prepared"
                    )
                    if warning not in record.warnings:
                        record.warnings.append(warning)
                elif record.status is ControlState.ACTIVE_TASK:
                    effective = self._effective_plan(record)
                    timeline = self._now_value(record, view, now)
                    for runtime in record.groups.values():
                        if runtime.operational_state in {
                            GroupOperationalState.SUCCESSION,
                            GroupOperationalState.INCAPACITATED,
                        }:
                            continue
                        group_spec = effective.group(runtime.group_id)
                        result = self.allocator.allocate_group(
                            effective,
                            group_spec,
                            view,
                            previous_desired=record.desired,
                            commands=[command.to_dict() for command in record.commands],
                            reservations={
                                fleet_id: reservation.to_dict()
                                for fleet_id, reservation in record.reservations.items()
                            },
                            now=timeline,
                            emergency=any(
                                task.emergency
                                for task in effective.tasks
                                if task.group_id == runtime.group_id
                            ),
                            stability=record.stability.get(runtime.group_id),
                        )
                        for fleet_id in (
                            runtime.flagship_fleet_id,
                            *runtime.member_fleet_ids,
                        ):
                            record.desired[fleet_id] = result.desired.get(fleet_id)
                        record.stability[runtime.group_id] = result.stability
                        record.allocation[runtime.group_id] = {
                            "reason": result.reason,
                            "loss": result.loss,
                            "evidence": result.evidence,
                            "threshold": result.threshold,
                            "effective_tasks": result.effective_tasks,
                            "committed_power": result.committed_power,
                            "present_power": result.present_power,
                            "assigned_power": result.assigned_power,
                            "assignable_fleets": list(result.assignable_fleets),
                            "locked_fleets": list(result.locked_fleets),
                        }
                        for fleet_id in (
                            runtime.flagship_fleet_id,
                            *runtime.member_fleet_ids,
                        ):
                            task_id = record.desired.get(fleet_id)
                            if task_id is None and record.command_for(fleet_id) is None:
                                record.clear_reservation(fleet_id)
                            # A desired assignment becomes reserved only when a
                            # broker command is accepted or its outcome is
                            # uncertain. A gate denial must leave no reservation.
                    self._dispatch(
                        record,
                        view,
                        authority=authority,
                        executor=executor,
                        now=timeline,
                        capabilities=capabilities,
                        movement_port=movement_port,
                    )
                record.revision += 1
                record.updated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            return {
                "schema": "iag.military_tick.v1",
                "session_id": session_id,
                "country_id": int(country_id),
                "operations": [
                    self._operation_payload(
                        record,
                        view,
                        executor=executor,
                        authority=authority,
                        movement_port=movement_port,
                    )
                    for record in selected
                ],
            }
