"""Strategic intent to explicit, observed-edge operation plans."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from .errors import MilitaryError
from .model import (
    SUPPORTED_CAMPAIGN_DIRECTIONS,
    ArmyGroupSpec,
    CampaignDirection,
    GroupRole,
    MilitaryWorldView,
    ObservedGraph,
    OperationPlan,
    OperationTaskSpec,
    StrategicIntent,
    TaskRole,
    campaign_direction,
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def graph_hash(graph: ObservedGraph) -> str:
    encoded = json.dumps(graph.to_dict(), sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


class OperationPlanner:
    """Create and edit plans without inventing systems or hyperlanes."""

    @staticmethod
    def _fleet_eligibility(world: MilitaryWorldView) -> dict[int, dict[str, Any]]:
        return {
            fleet_id: fleet.combat_group_eligibility.to_dict()
            for fleet_id, fleet in world.fleets.items()
        }

    @staticmethod
    def _require_group_fleet(fleet_id: int, world: MilitaryWorldView) -> None:
        fleet = world.fleet(fleet_id)
        eligibility = fleet.combat_group_eligibility
        if not eligibility.planning_allowed:
            raise MilitaryError(
                f"fleet {fleet_id} cannot join a combat group ({eligibility.status}): "
                + ", ".join(eligibility.reasons)
            )

    def _route_through(
        self,
        graph: ObservedGraph,
        start: int,
        waypoints: Sequence[int],
        endpoint: int,
    ) -> tuple[int, ...]:
        points = [int(start), *(int(v) for v in waypoints), int(endpoint)]
        route: tuple[int, ...] = (points[0],)
        for destination in points[1:]:
            segment = graph.shortest_path(route[-1], destination)
            if segment is None:
                raise MilitaryError(
                    f"no observed hyperlane route from {route[-1]} to {destination}"
                )
            route = (*route, *segment[1:])
        if len(set(route)) != len(route):
            raise MilitaryError("attack line loops; remove a repeated system")
        return route

    def _auto_groups(
        self,
        intent: StrategicIntent,
        world: MilitaryWorldView,
        *,
        start: int,
    ) -> tuple[ArmyGroupSpec, ...]:
        candidates = [
            fleet
            for fleet in world.fleets.values()
            if fleet.combat_group_eligibility.planning_allowed
        ]
        if not candidates:
            raise MilitaryError(
                "no fleets qualify for combat-group planning: "
                + "; ".join(
                    f"fleet {fleet.fleet_id}: {', '.join(fleet.combat_group_eligibility.reasons)}"
                    for fleet in sorted(
                        world.fleets.values(), key=lambda fleet: fleet.fleet_id
                    )
                )
            )
        if intent.flagship_fleet_id is not None:
            self._require_group_fleet(intent.flagship_fleet_id, world)
            flagship = world.fleet(intent.flagship_fleet_id)
        else:
            flagship = min(
                candidates,
                key=lambda fleet: (
                    fleet.can_move is not True,
                    fleet.in_transit,
                    -fleet.power,
                    fleet.fleet_id,
                ),
            )
        members = tuple(
            sorted(
                fleet.fleet_id
                for fleet in candidates
                if fleet.fleet_id != flagship.fleet_id
            )
        )
        anchor = int(start)
        if anchor not in world.controlled_systems:
            reachable_controlled = sorted(
                (
                    (world.graph.distance(anchor, system), system)
                    for system in world.controlled_systems
                    if system in world.graph.nodes
                ),
                key=lambda item: (item[0], item[1]),
            )
            if reachable_controlled and reachable_controlled[0][0] < float("inf"):
                anchor = reachable_controlled[0][1]
        return (
            ArmyGroupSpec(
                group_id="assault",
                role=GroupRole.ASSAULT,
                flagship_fleet_id=flagship.fleet_id,
                member_fleet_ids=members,
                formation_level=2,
                anchor_system_id=anchor,
                allow_emergency_reserve=intent.allow_flagship_emergency,
            ),
        )

    def _validate_groups(
        self,
        groups: Sequence[ArmyGroupSpec],
        world: MilitaryWorldView,
    ) -> tuple[ArmyGroupSpec, ...]:
        """Resolve null automatic anchors and validate all explicit observed IDs."""
        if not groups:
            raise MilitaryError("at least one army group is required")
        seen_fleets: set[int] = set()
        seen_groups: set[str] = set()
        resolved: list[ArmyGroupSpec] = []
        for group in groups:
            if group.group_id in seen_groups:
                raise MilitaryError("duplicate group identifier")
            seen_groups.add(group.group_id)
            if group.anchor_system_id is None:
                if not world.graph.nodes:
                    raise MilitaryError(
                        "group anchor cannot be derived from an empty observed map"
                    )
                group = replace(
                    group,
                    anchor_system_id=(
                        min(world.controlled_systems)
                        if world.controlled_systems
                        else min(world.graph.nodes)
                    ),
                )
            if group.anchor_system_id not in world.graph.nodes:
                raise MilitaryError("group anchor is not in the observed map")
            for fleet_id in (group.flagship_fleet_id, *group.member_fleet_ids):
                if fleet_id not in world.fleets:
                    raise MilitaryError(
                        f"group references an unobserved fleet {fleet_id}"
                    )
                if fleet_id in seen_fleets:
                    raise MilitaryError(
                        f"fleet {fleet_id} belongs to more than one group role"
                    )
                self._require_group_fleet(fleet_id, world)
                seen_fleets.add(fleet_id)
            resolved.append(group)
        return tuple(resolved)

    def _tasks(
        self,
        intent: StrategicIntent,
        groups: Sequence[ArmyGroupSpec],
        trunk: tuple[int, ...],
    ) -> tuple[OperationTaskSpec, ...]:
        assault_group = next(
            (group for group in groups if group.role is GroupRole.ASSAULT),
            groups[0],
        )
        follow_group = next(
            (group for group in groups if group.role is GroupRole.FOLLOW_ON),
            None,
        )
        weight_for = dict(intent.weights)
        target_for = dict(intent.attack_targets)
        endpoint = trunk[-1]
        tasks: list[OperationTaskSpec] = [
            OperationTaskSpec(
                task_id=f"assault:{endpoint}",
                system_id=endpoint,
                role=TaskRole.ASSAULT,
                required_power=intent.required_power,
                weight=weight_for.get(endpoint, 2.0),
                group_id=assault_group.group_id,
                emergency=intent.emergency,
                emergency_revision=intent.emergency_revision,
                target_fleet_id=target_for.get(endpoint),
            )
        ]
        flank_group = follow_group or assault_group
        flank_power = intent.flank_required_power or intent.required_power
        for system_id in sorted(set(intent.flank_system_ids) - {endpoint}):
            tasks.append(
                OperationTaskSpec(
                    task_id=f"flank:{system_id}",
                    system_id=system_id,
                    role=TaskRole.FLANK,
                    required_power=flank_power,
                    weight=weight_for.get(system_id, 1.0),
                    group_id=flank_group.group_id,
                    emergency=intent.emergency,
                    emergency_revision=intent.emergency_revision,
                    target_fleet_id=target_for.get(system_id),
                )
            )
        return tuple(tasks)

    def plan(self, intent: StrategicIntent, world: MilitaryWorldView) -> OperationPlan:
        if intent.direction not in SUPPORTED_CAMPAIGN_DIRECTIONS:
            raise MilitaryError(
                f"direction {intent.direction.value!r} is not implemented; "
                "use 'advance' with ordered attack_line waypoints"
            )
        if intent.start_system_id not in world.graph.nodes:
            raise MilitaryError(
                "strategic start system is absent from the observed map"
            )
        if intent.endpoint_system_id not in world.graph.nodes:
            raise MilitaryError("strategic endpoint is absent from the observed map")
        waypoints = tuple(
            value
            for value in intent.attack_line
            if value not in (intent.start_system_id, intent.endpoint_system_id)
        )
        trunk = self._route_through(
            world.graph,
            intent.start_system_id,
            waypoints,
            intent.endpoint_system_id,
        )
        formal = frozenset({intent.endpoint_system_id, *intent.flank_system_ids})
        candidates = world.graph.candidates(trunk)
        outside = formal - candidates
        if outside:
            raise MilitaryError(
                "formal flank targets must be within one explicit edge of the attack line: "
                + ", ".join(str(value) for value in sorted(outside))
            )
        groups = (
            self._validate_groups(intent.groups, world)
            if intent.groups
            else self._auto_groups(intent, world, start=intent.start_system_id)
        )
        # Auto groups need the explicit emergency permission from the intent.
        if not intent.groups:
            groups = tuple(
                replace(
                    group,
                    allow_emergency_reserve=intent.allow_flagship_emergency,
                )
                for group in groups
            )
        tasks = self._tasks(intent, groups, trunk)
        return OperationPlan(
            operation_id=intent.operation_id,
            session_id=world.session_id,
            country_id=world.country_id,
            name=intent.name,
            original_trunk=trunk,
            trunk=trunk,
            formal_targets=formal,
            tasks=tasks,
            groups=groups,
            direction=intent.direction,
            left_flank_system_ids=intent.left_flank_system_ids,
            right_flank_system_ids=intent.right_flank_system_ids,
            revision=1,
            created_at=_now(),
            source_graph_hash=graph_hash(world.graph),
            fleet_eligibility=self._fleet_eligibility(world),
            player_directed=intent.player_directed,
        )

    def edit(
        self,
        plan: OperationPlan,
        world: MilitaryWorldView,
        *,
        attack_line: Sequence[int] | None = None,
        endpoint: int | None = None,
        flank_system_ids: Sequence[int] | None = None,
        left_flank_system_ids: Sequence[int] | None = None,
        right_flank_system_ids: Sequence[int] | None = None,
        weights: Mapping[int, float] | None = None,
        group_updates: Sequence[Mapping[str, Any]] | None = None,
        replace_endpoint: bool = False,
        direction: CampaignDirection | str | None = None,
        name: str | None = None,
        required_power: float | None = None,
        flank_required_power: float | None = None,
    ) -> OperationPlan:
        effective_direction = campaign_direction(
            plan.direction if direction is None else direction
        )
        if effective_direction not in SUPPORTED_CAMPAIGN_DIRECTIONS:
            raise MilitaryError(
                f"direction {effective_direction.value!r} is not implemented; "
                "use 'advance' with ordered attack_line waypoints"
            )
        old_endpoint = plan.trunk[-1]
        new_endpoint = old_endpoint if endpoint is None else int(endpoint)
        if new_endpoint != old_endpoint and not replace_endpoint:
            raise MilitaryError(
                "changing the strategic endpoint requires replace_endpoint=True"
            )
        waypoints = (
            tuple(plan.trunk[1:-1])
            if attack_line is None
            else tuple(
                value
                for value in attack_line
                if value not in (plan.original_trunk[0], new_endpoint)
            )
        )
        trunk = self._route_through(
            world.graph,
            plan.original_trunk[0],
            waypoints,
            new_endpoint,
        )
        flank_metadata_edited = any(
            value is not None
            for value in (
                flank_system_ids,
                left_flank_system_ids,
                right_flank_system_ids,
            )
        )
        if not flank_metadata_edited:
            flanks = set(plan.formal_targets)
            flanks.discard(old_endpoint)
            flanks.add(new_endpoint)
            left_flanks = set(plan.left_flank_system_ids)
            right_flanks = set(plan.right_flank_system_ids)
        else:
            left_flanks = {int(value) for value in (left_flank_system_ids or ())}
            right_flanks = {int(value) for value in (right_flank_system_ids or ())}
            if left_flanks & right_flanks:
                raise MilitaryError("left and right flanks must not overlap")
            flanks = {int(value) for value in (flank_system_ids or ())}
            flanks.update(left_flanks)
            flanks.update(right_flanks)
            flanks.add(new_endpoint)
        outside = frozenset(flanks) - world.graph.candidates(trunk)
        if outside:
            raise MilitaryError(
                "edited flank target is outside the attack line's explicit candidates: "
                + ", ".join(str(value) for value in sorted(outside))
            )
        groups = list(plan.groups)
        if group_updates:
            by_id = {group.group_id: group for group in groups}
            for update in group_updates:
                if not isinstance(update, Mapping):
                    raise MilitaryError("group_updates must contain objects")
                group_id = str(update.get("group_id") or "")
                if group_id not in by_id:
                    raise MilitaryError(f"unknown group {group_id!r}")
                current = by_id[group_id]
                by_id[group_id] = replace(
                    current,
                    flagship_fleet_id=(
                        current.flagship_fleet_id
                        if update.get("flagship_fleet_id") is None
                        else int(update["flagship_fleet_id"])
                    ),
                    member_fleet_ids=(
                        current.member_fleet_ids
                        if update.get("member_fleet_ids") is None
                        else tuple(int(v) for v in update["member_fleet_ids"])
                    ),
                    formation_level=(
                        current.formation_level
                        if update.get("formation_level") is None
                        else int(update["formation_level"])
                    ),
                    anchor_system_id=update.get(
                        "anchor_system_id", current.anchor_system_id
                    ),
                    allow_emergency_reserve=(
                        current.allow_emergency_reserve
                        if update.get("allow_emergency_reserve") is None
                        else bool(update["allow_emergency_reserve"])
                    ),
                    reserve_flagship=update.get(
                        "reserve_flagship", current.reserve_flagship
                    ),
                )
                # Re-run the dataclass invariants for the modified group.
                by_id[group_id].__post_init__()
            groups = [by_id[group.group_id] for group in plan.groups]
        validated_groups = self._validate_groups(tuple(groups), world)
        weight_map = dict(plan_task_weight_map(plan))
        if weights is not None:
            weight_map.update(
                {int(key): float(value) for key, value in weights.items()}
            )
        intent = StrategicIntent(
            operation_id=plan.operation_id,
            name=name or plan.name,
            start_system_id=plan.original_trunk[0],
            endpoint_system_id=new_endpoint,
            attack_line=tuple(trunk[1:-1]),
            flank_system_ids=tuple(sorted(flanks - {new_endpoint})),
            left_flank_system_ids=tuple(sorted(left_flanks)),
            right_flank_system_ids=tuple(sorted(right_flanks)),
            direction=effective_direction,
            required_power=(
                required_power
                if required_power is not None
                else next(
                    (
                        task.required_power
                        for task in plan.tasks
                        if task.role is TaskRole.ASSAULT
                    ),
                    1.0,
                )
            ),
            flank_required_power=(
                flank_required_power
                if flank_required_power is not None
                else next(
                    (
                        task.required_power
                        for task in plan.tasks
                        if task.role is TaskRole.FLANK
                    ),
                    None,
                )
            ),
            weights=tuple(sorted(weight_map.items())),
            groups=validated_groups,
            allow_flagship_emergency=any(
                group.allow_emergency_reserve for group in validated_groups
            ),
            player_directed=plan.player_directed,
            emergency=any(task.emergency for task in plan.tasks),
            emergency_revision=max(
                (task.emergency_revision for task in plan.tasks), default=0
            ),
            attack_targets=tuple(
                (task.system_id, task.target_fleet_id)
                for task in plan.tasks
                if task.target_fleet_id is not None
            ),
        )
        tasks = self._tasks(intent, validated_groups, trunk)
        return replace(
            plan,
            name=name or plan.name,
            original_trunk=plan.original_trunk,
            trunk=trunk,
            formal_targets=frozenset(flanks),
            tasks=tasks,
            groups=validated_groups,
            direction=effective_direction,
            left_flank_system_ids=tuple(sorted(left_flanks)),
            right_flank_system_ids=tuple(sorted(right_flanks)),
            revision=plan.revision + 1,
            source_graph_hash=graph_hash(world.graph),
            fleet_eligibility=self._fleet_eligibility(world),
        )


def plan_task_weight_map(plan: OperationPlan) -> dict[int, float]:
    return {task.system_id: task.weight for task in plan.tasks}
