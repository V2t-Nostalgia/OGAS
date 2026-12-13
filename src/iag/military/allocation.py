"""Whole-fleet allocation using the R1/R2 research algorithms.

This module is a production adapter around the vendored R1 allocator and R2
evidence ledger. It assigns whole observed fleets only. Flagships are excluded
from ordinary allocation and remain the last reserve.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .model import (
    ArmyGroupSpec,
    CommandState,
    MilitaryWorldView,
    OperationPlan,
)
from .research.r1_allocation import (
    Fleet as ResearchFleet,
)
from .research.r1_allocation import (
    Task as ResearchTask,
)
from .research.r1_allocation import (
    changes,
    distance,
    greedy,
    improve,
    loss,
    validate_plan,
)
from .research.r2_stability import (
    EvidenceConfig,
    integrate,
    projected_switch_cost,
)
from .research.r5_joint import plan_tie_key


@dataclass(frozen=True)
class AllocationResult:
    desired: dict[int, str | None]
    effective_tasks: dict[str, float]
    committed_power: dict[str, float]
    present_power: dict[str, float]
    assigned_power: dict[str, float]
    reason: str
    loss: float
    evidence: float
    threshold: float
    assignable_fleets: tuple[int, ...]
    locked_fleets: tuple[int, ...]
    candidate_changed: tuple[int, ...]
    stability: dict


def _graph_mapping(world: MilitaryWorldView) -> dict[str, tuple[str, ...]]:
    return {
        str(source): tuple(str(target) for target in targets)
        for source, targets in world.graph.edges.items()
    }


def _task_lookup(tasks: Sequence[ResearchTask]) -> dict[str, ResearchTask]:
    return {task.task_id: task for task in tasks}


def _empty_ledger() -> dict:
    return {
        "last_time": None,
        "last_context": None,
        "candidates": {},
        "evidence": {},
        "previous_gains": {},
    }


def _key_string(plan: Mapping[int, str | None]) -> str:
    return json.dumps(
        sorted((str(fleet_id), task_id or "") for fleet_id, task_id in plan.items()),
        separators=(",", ":"),
    )


def _plan_from_key(value: str) -> dict[int, str | None]:
    return {int(fleet_id): (task_id or None) for fleet_id, task_id in json.loads(value)}


def _context(
    plan: OperationPlan,
    group: ArmyGroupSpec,
    world: MilitaryWorldView,
) -> str:
    payload = {
        "plan": [
            (
                task.task_id,
                task.system_id,
                task.required_power,
                task.weight,
                task.emergency,
                task.emergency_revision,
            )
            for task in plan.tasks
            if task.group_id == group.group_id
        ],
        "graph": [
            (node, list(neighbors))
            for node, neighbors in sorted(world.graph.edges.items())
        ],
        "group": group.to_dict(),
        "allowed": sorted(world.graph.nodes),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


class OperationAllocator:
    def __init__(self, config: EvidenceConfig | None = None) -> None:
        self.config = config or EvidenceConfig(
            name="military-production",
            mode="cusum",
            reference_rate=0.02,
            memory_time=128.0,
            horizon=32.0,
            switching_charge=0.23,
            travel_price=0.25,
            candidate_limit=32,
            max_observation_gap=4.0,
        )

    @staticmethod
    def _locked_task(
        fleet_id: int,
        commands: Iterable[Mapping],
        reservations: Mapping[int, Mapping],
    ) -> str | None:
        for command in commands:
            if int(command.get("fleet_id", -1)) != fleet_id:
                continue
            state = str(command.get("state") or "")
            if state in {
                CommandState.ACCEPTED.value,
                CommandState.ACCEPTED_PENDING.value,
                CommandState.UNKNOWN.value,
            }:
                return command.get("task_id")
        reservation = reservations.get(fleet_id)
        if reservation and reservation.get("task_id"):
            return str(reservation["task_id"])
        return None

    def allocate_group(
        self,
        plan: OperationPlan,
        group: ArmyGroupSpec,
        world: MilitaryWorldView,
        *,
        previous_desired: Mapping[int, str | None],
        commands: Sequence[Mapping],
        reservations: Mapping[int, Mapping],
        now: float,
        emergency: bool = False,
        stability: Mapping | None = None,
    ) -> AllocationResult:
        group_tasks = [
            task
            for task in plan.tasks
            if task.group_id == group.group_id
            and not (
                task.target_fleet_id is None
                and task.system_id in world.controlled_systems
            )
        ]
        task_ids = {task.task_id for task in group_tasks}
        locked: dict[int, str] = {}
        for fleet_id in (group.flagship_fleet_id, *group.member_fleet_ids):
            task_id = self._locked_task(fleet_id, commands, reservations)
            if task_id and task_id in task_ids:
                locked[fleet_id] = task_id
        committed: dict[str, float] = {task.task_id: 0.0 for task in group_tasks}
        for fleet_id, task_id in locked.items():
            fleet = world.fleets.get(fleet_id)
            if fleet is not None and task_id in committed:
                committed[task_id] += fleet.power
        effective_tasks: list[ResearchTask] = []
        effective_required: dict[str, float] = {}
        for task in group_tasks:
            remaining = max(0.0, task.required_power - committed[task.task_id])
            if remaining <= 0:
                continue
            effective_required[task.task_id] = remaining
            effective_tasks.append(
                ResearchTask(
                    task_id=task.task_id,
                    location=str(task.system_id),
                    required_power=remaining,
                    weight=task.weight,
                    emergency=task.emergency,
                    emergency_revision=task.emergency_revision,
                )
            )
        assignable: list[ResearchFleet] = []
        emergency_tasks = {task.task_id for task in effective_tasks if task.emergency}
        group_fleet_ids = [group.flagship_fleet_id, *group.member_fleet_ids]
        for fleet_id in group_fleet_ids:
            fleet = world.fleets.get(fleet_id)
            if fleet is None or not fleet.alive or fleet.manual:
                continue
            if not fleet.combat_group_eligibility.planning_allowed:
                continue
            if fleet_id in locked:
                continue
            if fleet.system_id is None or fleet.system_id not in world.graph.nodes:
                continue
            if fleet.in_transit:
                continue
            is_flagship = fleet_id == group.flagship_fleet_id
            if is_flagship and group.reserve_flagship is True:
                continue
            player_movement = bool(
                plan.player_directed and group.reserve_flagship is not True
            )
            if is_flagship and not player_movement:
                if not (
                    group.allow_emergency_reserve and emergency and emergency_tasks
                ):
                    continue
                allowed = tuple(sorted(emergency_tasks))
            else:
                allowed = tuple(sorted(effective_required))
            # Scheduling is tentative. UNKNOWN move evidence is resolved for
            # the exact chosen target by the readonly movement port at dispatch.
            # It must never become an inferred attack capability.
            allowed = tuple(
                task_id
                for task_id in allowed
                if plan.task(task_id).target_fleet_id is None
                or (
                    not (is_flagship and player_movement)
                    and fleet.available
                    and fleet.can_attack is True
                )
            )
            if not allowed:
                continue
            assignable.append(
                ResearchFleet(
                    fleet_id=str(fleet_id),
                    power=fleet.power,
                    location=str(fleet.system_id),
                    flagship=is_flagship and not player_movement,
                    available=True,
                    in_transit=False,
                    allowed_tasks=allowed,
                )
            )
        graph = _graph_mapping(world)
        incumbent: dict[str, str | None] = {}
        for fleet in assignable:
            previous = previous_desired.get(int(fleet.fleet_id))
            incumbent[fleet.fleet_id] = (
                previous if previous in effective_required else None
            )
        try:
            validate_plan(
                incumbent,
                tuple(assignable),
                tuple(effective_tasks),
                graph,
                allow_emergency_reserve=group.allow_emergency_reserve,
            )
        except ValueError:
            incumbent = {fleet.fleet_id: None for fleet in assignable}
        if not assignable or not effective_tasks:
            desired = {fleet_id: None for fleet_id in group_fleet_ids}
            desired.update(locked)
            empty = {task.task_id: 0.0 for task in group_tasks}
            return AllocationResult(
                desired=desired,
                effective_tasks=effective_required,
                committed_power=committed,
                present_power=dict(empty),
                assigned_power=dict(empty),
                reason="no_assignable_fleets_or_tasks",
                loss=0.0,
                evidence=0.0,
                threshold=0.0,
                assignable_fleets=(),
                locked_fleets=tuple(sorted(locked)),
                candidate_changed=(),
                stability=dict(stability or _empty_ledger()),
            )
        candidate = greedy(
            tuple(assignable),
            tuple(effective_tasks),
            graph,
            allow_emergency_reserve=group.allow_emergency_reserve,
        )
        candidate = improve(
            candidate,
            tuple(assignable),
            tuple(effective_tasks),
            graph,
            allow_emergency_reserve=group.allow_emergency_reserve,
        )
        from_current = improve(
            dict(incumbent),
            tuple(assignable),
            tuple(effective_tasks),
            graph,
            allow_emergency_reserve=group.allow_emergency_reserve,
        )
        candidate_loss = loss(
            dict(candidate),
            tuple(assignable),
            tuple(effective_tasks),
            graph,
            travel_cost=0.0,
        )
        current_loss = loss(
            dict(from_current),
            tuple(assignable),
            tuple(effective_tasks),
            graph,
            travel_cost=0.0,
        )
        if (current_loss < candidate_loss - 1e-12) or (
            abs(current_loss - candidate_loss) <= 1e-12
            and plan_tie_key(from_current) < plan_tie_key(candidate)
        ):
            candidate, candidate_loss = from_current, current_loss
        ledger = dict(stability or _empty_ledger())
        context = _context(plan, group, world)
        if ledger.get("last_context") != context:
            ledger = _empty_ledger()
            ledger["last_context"] = context
        elapsed = 0.0
        last_time = ledger.get("last_time")
        if last_time is not None:
            elapsed = max(0.0, float(now) - float(last_time))
            if elapsed > self.config.max_observation_gap:
                ledger = _empty_ledger()
                ledger["last_context"] = context
                elapsed = 0.0
        candidates = dict(ledger.get("candidates") or {})
        evidence = dict(ledger.get("evidence") or {})
        previous_gains = dict(ledger.get("previous_gains") or {})
        candidate_key = _key_string(candidate)
        candidates[candidate_key] = {str(k): v for k, v in candidate.items()}
        if len(candidates) > self.config.candidate_limit:
            # Keep the incumbent and the new candidate; discard oldest extras.
            keep = {_key_string(incumbent), candidate_key}
            candidates = {
                key: value for key, value in candidates.items() if key in keep
            }
        best = None
        best_surplus = float("-inf")
        edge_times = {fleet.fleet_id: 1.0 for fleet in assignable}
        for key, stored in list(candidates.items()):
            candidate_plan = {int(fid): (task or None) for fid, task in stored.items()}
            try:
                validate_plan(
                    candidate_plan,
                    tuple(assignable),
                    tuple(effective_tasks),
                    graph,
                    allow_emergency_reserve=group.allow_emergency_reserve,
                )
            except ValueError:
                candidates.pop(key, None)
                evidence.pop(key, None)
                previous_gains.pop(key, None)
                continue
            if key in previous_gains:
                evidence[key] = integrate(
                    float(evidence.get(key, 0.0)),
                    float(previous_gains[key]),
                    elapsed,
                    self.config,
                )
            gain = current_loss - loss(
                candidate_plan,
                tuple(assignable),
                tuple(effective_tasks),
                graph,
                travel_cost=0.0,
            )
            previous_gains[key] = gain
            threshold = projected_switch_cost(
                incumbent,
                candidate_plan,
                tuple(assignable),
                tuple(effective_tasks),
                graph,
                self.config,
                edge_times,
            )
            if gain > 1e-12:
                surplus = float(evidence.get(key, 0.0)) - threshold
                if surplus > best_surplus:
                    best = (
                        candidate_plan,
                        float(evidence.get(key, 0.0)),
                        threshold,
                        gain,
                    )
                    best_surplus = surplus
        first_observation = last_time is None
        accept = emergency or first_observation
        if not accept and best is not None and best_surplus > 1e-12:
            accept = True
        final = candidate if accept else dict(incumbent)
        if accept:
            ledger = _empty_ledger()
            ledger["last_context"] = context
            ledger["last_time"] = float(now)
            ledger["last_plan"] = _key_string(final)
            ledger["candidates"] = {}
            ledger["evidence"] = {}
            ledger["previous_gains"] = {}
        else:
            ledger["candidates"] = candidates
            ledger["evidence"] = evidence
            ledger["previous_gains"] = previous_gains
            ledger["last_time"] = float(now)
        desired = {fleet_id: None for fleet_id in group_fleet_ids}
        desired.update({int(fid): (task or None) for fid, task in final.items()})
        desired.update(locked)
        present = {task.task_id: 0.0 for task in group_tasks}
        assigned = {task.task_id: 0.0 for task in group_tasks}
        location = {task.task_id: task.system_id for task in group_tasks}
        all_groups = (group.flagship_fleet_id, *group.member_fleet_ids)
        for fleet_id in all_groups:
            task_id = desired.get(fleet_id)
            fleet = world.fleets.get(fleet_id)
            if task_id is None or fleet is None:
                continue
            assigned[task_id] = assigned.get(task_id, 0.0) + fleet.power
            if (
                not fleet.in_transit
                and fleet.system_id == location.get(task_id)
                and fleet.alive
            ):
                present[task_id] = present.get(task_id, 0.0) + fleet.power
        return AllocationResult(
            desired=desired,
            effective_tasks=effective_required,
            committed_power=committed,
            present_power=present,
            assigned_power=assigned,
            reason="emergency_replan"
            if emergency and accept
            else "beneficial_replan"
            if accept
            else "retain_incumbent",
            loss=float(candidate_loss if accept else current_loss),
            evidence=float(best[1] if best else 0.0),
            threshold=float(best[2] if best else 0.0),
            assignable_fleets=tuple(
                sorted(int(fleet.fleet_id) for fleet in assignable)
            ),
            locked_fleets=tuple(sorted(locked)),
            candidate_changed=changes(incumbent, final),
            stability=ledger,
        )

    def stability_state(
        self,
        plan: OperationPlan,
        group: ArmyGroupSpec,
        world: MilitaryWorldView,
        *,
        desired: Mapping[int, str | None],
        now: float,
        previous: Mapping | None = None,
    ) -> dict:
        """Return a JSON-safe ledger for the accepted allocation.

        The public allocator above owns the decision; this compact record keeps
        the last accepted context and plan so restarts do not silently churn.
        """

        ledger = dict(previous or _empty_ledger())
        ledger["last_context"] = _context(plan, group, world)
        ledger["last_time"] = float(now)
        ledger["last_plan"] = _key_string(desired)
        ledger["candidates"] = {}
        ledger["evidence"] = {}
        ledger["previous_gains"] = {}
        return ledger


def research_distance(
    graph: Mapping[str, tuple[str, ...]], left: int, right: int
) -> float:
    return distance(graph, str(left), str(right))
