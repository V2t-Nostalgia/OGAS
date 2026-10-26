"""Formation, reserve, and deployment suggestions using R4 safe-route logic."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .model import (
    ArmyGroupSpec,
    CommandState,
    MilitaryWorldView,
    OperationPlan,
)
from .research.r1_domain import DomainError, HyperlaneGraph
from .research.r4_formation import (
    compatible_directions,
)
from .research.r4_formation import (
    safe_route as research_safe_route,
)


@dataclass(frozen=True)
class FormationSnapshot:
    controlled: frozenset[str]
    enemies: Mapping[str, float]


def safe_route(
    world: MilitaryWorldView,
    start: int,
    end: int,
) -> tuple[int, ...] | None:
    """Shortest route through observed, controlled, enemy-free systems only."""

    safe = {
        system
        for system in world.controlled_systems
        if system in world.graph.nodes
        and system not in world.graph.blocked
        and world.enemy_power.get(system, 0.0) == 0.0
    }
    if start not in safe or end not in safe:
        return None
    # The research graph uses string identifiers and set adjacency; production
    # observations use integer identifiers and preserve directed evidence.
    snapshot = FormationSnapshot(
        frozenset(str(node) for node in safe),
        {str(node): power for node, power in world.enemy_power.items()},
    )
    try:
        research_graph = HyperlaneGraph(
            {
                str(node): [
                    str(neighbor)
                    for neighbor in world.graph.edges[node]
                    if neighbor in safe
                ]
                for node in sorted(safe)
            }
        )
    except DomainError:
        # An asymmetric observation cannot enter the symmetric research graph.
        # Preserve its explicit direction instead of inventing a reverse edge.
        return world.graph.shortest_path(start, end, allowed=safe)
    route = research_safe_route(research_graph, str(start), str(end), snapshot)
    return tuple(int(node) for node in route) if route else None


def _distance(world: MilitaryWorldView, left: int, right: int) -> float:
    return world.graph.distance(left, right)


def _active_command_for(
    group: ArmyGroupSpec, fleet_id: int, commands: Sequence[Mapping]
) -> Mapping | None:
    for command in commands:
        if int(command.get("fleet_id", -1)) != fleet_id:
            continue
        state = str(command.get("state") or "")
        if state in {
            CommandState.ACCEPTED.value,
            CommandState.ACCEPTED_PENDING.value,
            CommandState.UNKNOWN.value,
        }:
            return command
    return None


def deployment_suggestions(
    plan: OperationPlan,
    world: MilitaryWorldView,
    *,
    desired: Mapping[int, str | None],
    commands: Sequence[Mapping],
) -> dict[str, Any]:
    groups: dict[str, Any] = {}
    warnings: list[str] = []
    for group in plan.groups:
        tasks = [
            task
            for task in plan.tasks
            if task.group_id == group.group_id
            and task.system_id not in world.controlled_systems
        ]
        target_systems = tuple(sorted(task.system_id for task in tasks))
        anchors = [
            system
            for system in sorted(world.controlled_systems)
            if system in world.graph.nodes
            and all(
                _distance(world, system, target) <= group.formation_level
                for target in target_systems
            )
        ]
        candidates: list[tuple[float, float, int, tuple[int, ...] | None]] = []
        flagship = world.fleets.get(group.flagship_fleet_id)
        route_start = (
            flagship.system_id
            if flagship is not None and flagship.system_id is not None
            else group.anchor_system_id
        )
        for anchor in anchors if target_systems else []:
            route = (
                safe_route(world, route_start, anchor)
                if route_start is not None
                else None
            )
            if route is None:
                continue
            distances = [_distance(world, anchor, target) for target in target_systems]
            candidates.append(
                (
                    max(distances, default=0.0),
                    float(sum(distances)),
                    len(route),
                    anchor,
                )
            )
        candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        chosen = candidates[0] if candidates else None
        anchor_move = None
        if (
            chosen is not None
            and chosen[3] != group.anchor_system_id
            and flagship is not None
            and flagship.alive
            and not flagship.manual
            and not flagship.in_transit
            and flagship.system_id is not None
        ):
            route = safe_route(world, flagship.system_id, int(chosen[3]))
            if route is not None:
                anchor_move = {
                    "kind": "anchor_move",
                    "fleet_id": group.flagship_fleet_id,
                    "from_system_id": flagship.system_id,
                    "anchor_system_id": int(chosen[3]),
                    "route": list(route),
                    "safe_route": True,
                }
        idle: dict[str, Any] = {}
        for fleet_id in group.member_fleet_ids:
            fleet = world.fleets.get(fleet_id)
            if fleet is None or not fleet.alive:
                idle[str(fleet_id)] = {"status": "missing_or_dead"}
                continue
            if fleet.manual:
                idle[str(fleet_id)] = {"status": "human_manual_hold"}
                continue
            target_task = desired.get(fleet_id)
            if target_task is not None:
                task = plan.task(target_task)
                idle[str(fleet_id)] = {
                    "status": "assigned",
                    "task_id": target_task,
                    "system_id": task.system_id,
                    "accepted": _active_command_for(group, fleet_id, commands)
                    is not None,
                }
                continue
            if fleet.in_transit:
                idle[str(fleet_id)] = {"status": "in_transit_reserved"}
                continue
            if fleet.system_id is None:
                idle[str(fleet_id)] = {"status": "position_unknown"}
                continue
            if (
                world.graph.distance(fleet.system_id, group.anchor_system_id)
                <= group.formation_level
            ):
                idle[str(fleet_id)] = {
                    "status": "hold_in_safe_radius",
                    "system_id": fleet.system_id,
                    "distance": world.graph.distance(
                        fleet.system_id, group.anchor_system_id
                    ),
                }
                continue
            destinations = [
                system
                for system in sorted(world.controlled_systems)
                if system in world.graph.nodes
                and world.graph.distance(system, group.anchor_system_id)
                <= group.formation_level
                and safe_route(world, fleet.system_id, system) is not None
            ]
            if not destinations:
                idle[str(fleet_id)] = {
                    "status": "no_safe_regroup_route",
                    "system_id": fleet.system_id,
                }
                warnings.append(
                    f"group {group.group_id} fleet {fleet_id} has no safe regrouping route"
                )
                continue
            destination = min(
                destinations,
                key=lambda system: (
                    world.graph.distance(fleet.system_id, system),
                    system,
                ),
            )
            route = safe_route(world, fleet.system_id, destination)
            idle[str(fleet_id)] = {
                "status": "regroup",
                "system_id": destination,
                "route": list(route or ()),
                "safe_route": route is not None,
            }
        target_tuple = tuple(target_systems)
        try:
            compatible, excluded, anchor = compatible_directions(
                world.graph,
                sorted(world.controlled_systems),
                target_tuple,
                group.formation_level,
            )
            direction_view = {
                "compatible": list(compatible),
                "excluded": list(excluded),
                "anchor": anchor,
            }
        except (ValueError, TypeError, KeyError):
            direction_view = {"compatible": [], "excluded": [], "anchor": None}
        groups[group.group_id] = {
            "role": group.role.value,
            "flagship_fleet_id": group.flagship_fleet_id,
            "member_fleet_ids": list(group.member_fleet_ids),
            "formation_level": group.formation_level,
            "anchor_system_id": group.anchor_system_id,
            "anchor_candidates": [
                {"system_id": item[3], "route_length": item[2]}
                for item in candidates[:8]
            ],
            "anchor_move": anchor_move,
            "compatible_directions": direction_view,
            "idle_members": idle,
        }
    if world.unknown_enemy_systems:
        warnings.append(
            "safe-route suggestions treat unknown hostile power as unknown, not as a verified zero"
        )
    return {
        "schema": "iag.military_deployment_suggestions.v1",
        "groups": groups,
        "warnings": warnings,
    }
