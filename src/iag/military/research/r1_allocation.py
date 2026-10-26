# Vendored research source: .integration/military-research/military_operations/prototype/allocation.py
# Source SHA256: d4de2a4bf3485ac33951fcc9af35cc1b04725520571c49a937e8e1fdeff00347
# Adapted only for package-relative imports; see provenance.json.
"""Research-only whole-fleet graph allocation. No game execution or Broker replacement."""
from __future__ import annotations
from dataclasses import dataclass
from collections import deque
from itertools import product
from math import inf, isfinite
from typing import Mapping

Graph = Mapping[str, tuple[str, ...]]
Plan = dict[str, str | None]

@dataclass(frozen=True)
class Fleet:
    fleet_id: str
    power: float
    location: str
    flagship: bool = False
    available: bool = True
    in_transit: bool = False
    allowed_tasks: tuple[str, ...] | None = None

@dataclass(frozen=True)
class Task:
    task_id: str
    location: str
    required_power: float
    weight: float = 1.0
    emergency: bool = False
    emergency_revision: int = 0

@dataclass(frozen=True)
class Policy:
    name: str
    switching_cost: float = 0.0
    hysteresis: float = 0.0
    event_quantum: float = 0.0
    commitment: bool = False
    flawed_current_deficit: bool = False

@dataclass
class Decision:
    plan: Plan
    reason: str
    solved: bool
    loss: float
    changed_fleets: tuple[str, ...]


def path(graph: Graph, start: str, end: str) -> tuple[str, ...]:
    if start not in graph or end not in graph:
        return ()
    queue = deque([(start,)])
    visited = {start}
    while queue:
        current = queue.popleft()
        if current[-1] == end:
            return current
        for nxt in sorted(graph[current[-1]]):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(current + (nxt,))
    return ()


def distance(graph: Graph, start: str, end: str) -> float:
    route = path(graph, start, end)
    return len(route) - 1 if route else inf


def finite_number(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value)
    except (OverflowError, ValueError):
        return False


def validate_inputs(fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph) -> None:
    for f in fleets:
        if not isinstance(f.fleet_id, str) or not f.fleet_id or not isinstance(f.location, str):
            raise ValueError('invalid fleet identifiers')
    for t in tasks:
        if not isinstance(t.task_id, str) or not t.task_id or not isinstance(t.location, str):
            raise ValueError('invalid task identifiers')
    if any(not isinstance(n, str) or not n for n in graph):
        raise ValueError('invalid graph node')
    if len({f.fleet_id for f in fleets}) != len(fleets):
        raise ValueError('duplicate fleet identity')
    if len({t.task_id for t in tasks}) != len(tasks):
        raise ValueError('duplicate task identity')
    for f in fleets:
        if any(type(v) is not bool for v in (f.flagship, f.available, f.in_transit)):
            raise ValueError('fleet flags must be actual booleans')
        if f.allowed_tasks is not None and (not isinstance(f.allowed_tasks, tuple) or any(not isinstance(t, str) or not t for t in f.allowed_tasks)):
            raise ValueError('allowed_tasks must be a tuple of task identifiers')
        if not isinstance(f.fleet_id, str) or not f.fleet_id or not finite_number(f.power) or f.power < 0 or f.location not in graph:
            raise ValueError('invalid fleet')
    for t in tasks:
        if type(t.emergency) is not bool:
            raise ValueError('emergency must be an actual boolean')
        if not isinstance(t.emergency_revision, int) or isinstance(t.emergency_revision, bool) or t.emergency_revision < 0:
            raise ValueError('emergency revision must be a nonnegative integer')
        if not isinstance(t.task_id, str) or not t.task_id or not finite_number(t.required_power) or t.required_power <= 0:
            raise ValueError('invalid task requirement; empty enemy still needs presence')
        if not finite_number(t.weight) or t.weight < 0 or t.location not in graph:
            raise ValueError('invalid task')
    for adjacent in graph.values():
        if any(n not in graph for n in adjacent):
            raise ValueError('unknown graph endpoint')


def eligible(f: Fleet, t: Task, graph: Graph, allow_emergency_reserve: bool = False) -> bool:
    return (f.available and (not f.flagship or (allow_emergency_reserve and t.emergency))
            and (f.allowed_tasks is None or t.task_id in f.allowed_tasks)
            and isfinite(distance(graph, f.location, t.location)))


def validate_plan(plan: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
                  allow_emergency_reserve: bool = False) -> None:
    validate_inputs(fleets, tasks, graph)
    if type(allow_emergency_reserve) is not bool:
        raise ValueError('emergency reserve permission must be an actual boolean')
    if set(plan) != {f.fleet_id for f in fleets}:
        raise ValueError('plan must contain every fleet exactly once')
    lookup = {t.task_id: t for t in tasks}
    for f in fleets:
        task_id = plan[f.fleet_id]
        if task_id is not None and not isinstance(task_id, str):
            raise ValueError('assignment must be one task identifier or None')
        if task_id is not None and (task_id not in lookup or not eligible(f, lookup[task_id], graph, allow_emergency_reserve)):
            raise ValueError('ineligible allocation')


def powers(plan: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], onsite: bool = False) -> dict[str, float]:
    result = {t.task_id: 0.0 for t in tasks}
    lookup = {t.task_id: t for t in tasks}
    for f in fleets:
        target = plan.get(f.fleet_id)
        if target in lookup and f.available:
            if not onsite or (not f.in_transit and f.location == lookup[target].location):
                result[target] += f.power
    return result


def attack_ready(plan: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...]) -> dict[str, bool]:
    actual = powers(plan, fleets, tasks, onsite=True)
    return {t.task_id: actual[t.task_id] >= t.required_power for t in tasks}


def loss(plan: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
         travel_cost: float = 0.002) -> float:
    """Counterfactual complete-plan loss; threshold penalty encourages viable coalitions."""
    planned = powers(plan, fleets, tasks)
    result = 0.0
    task_lookup = {t.task_id: t for t in tasks}
    for t in tasks:
        shortfall = max(0.0, t.required_power - planned[t.task_id])
        result += t.weight * (shortfall / t.required_power + 0.5 * (shortfall > 0))
    for f in fleets:
        target = plan.get(f.fleet_id)
        if target in task_lookup:
            result += travel_cost * distance(graph, f.location, task_lookup[target].location)
    return result


def changes(old: Plan, new: Plan) -> tuple[str, ...]:
    return tuple(sorted(k for k in new if old.get(k) != new[k]))


def greedy(fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
           allow_emergency_reserve: bool = False, priorities: dict[str, float] | None = None) -> Plan:
    plan = {f.fleet_id: None for f in fleets}
    ordered = sorted(tasks, key=lambda t: (-(priorities[t.task_id] if priorities else t.weight), t.task_id))
    for t in ordered:
        candidates = sorted((f for f in fleets if plan[f.fleet_id] is None and eligible(f, t, graph, allow_emergency_reserve)),
                            key=lambda f: (distance(graph, f.location, t.location), -f.power, f.fleet_id))
        selected = []
        total = 0.0
        for f in candidates:
            if total >= t.required_power:
                break
            selected.append(f)
            total += f.power
        # Insufficient coalitions remain available, rather than being sent piecemeal.
        if total >= t.required_power:
            for f in selected:
                plan[f.fleet_id] = t.task_id
    return plan


def improve(plan: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
            allow_emergency_reserve: bool = False) -> Plan:
    best = dict(plan)
    best_loss = loss(best, fleets, tasks, graph)
    while True:
        candidate, candidate_loss = best, best_loss
        trials = []
        for f in fleets:
            for t in (None,) + tasks:
                if t is not None and not eligible(f, t, graph, allow_emergency_reserve):
                    continue
                trial = dict(best)
                trial[f.fleet_id] = t.task_id if t else None
                trials.append(trial)
        for ix, a in enumerate(fleets):
            for b in fleets[ix + 1:]:
                trial = dict(best)
                trial[a.fleet_id], trial[b.fleet_id] = trial[b.fleet_id], trial[a.fleet_id]
                trials.append(trial)
        for trial in trials:
            try:
                validate_plan(trial, fleets, tasks, graph, allow_emergency_reserve)
            except ValueError:
                continue
            value = loss(trial, fleets, tasks, graph)
            if value < candidate_loss - 1e-12:
                candidate, candidate_loss = trial, value
        if candidate_loss >= best_loss - 1e-12:
            return best
        best, best_loss = candidate, candidate_loss


def exact_oracle(fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
                 allow_emergency_reserve: bool = False) -> tuple[Plan, float, int]:
    validate_inputs(fleets, tasks, graph)
    if type(allow_emergency_reserve) is not bool:
        raise ValueError('emergency reserve permission must be an actual boolean')
    options = [(None,) + tuple(t.task_id for t in tasks if eligible(f, t, graph, allow_emergency_reserve)) for f in fleets]
    count = 1
    for choices in options:
        count *= len(choices)
    if count > 2_000_000:
        raise ValueError('exhaustive oracle budget exceeded')
    best = {f.fleet_id: None for f in fleets}
    value = loss(best, fleets, tasks, graph)
    for assignment in product(*options):
        candidate = dict(zip((f.fleet_id for f in fleets), assignment))
        score = loss(candidate, fleets, tasks, graph)
        if score < value - 1e-12:
            best, value = candidate, score
    return best, value, count


class Allocator:
    """Stateful research decision policy. Returned intents are not native commands."""
    def __init__(self, policy: Policy):
        if not isinstance(policy.name, str) or not policy.name:
            raise ValueError('policy needs a name')
        if any(type(v) is not bool for v in (policy.commitment, policy.flawed_current_deficit)):
            raise ValueError('policy flags must be actual booleans')
        if any(not finite_number(v) or v < 0 for v in (policy.switching_cost, policy.hysteresis, policy.event_quantum)):
            raise ValueError('policy costs and thresholds must be finite and nonnegative')
        self.policy = policy
        self.previous_signature = None
        self.previous_emergencies = {}

    def decide(self, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph,
               incumbent: Plan, allow_emergency_reserve: bool = False) -> Decision:
        validate_inputs(fleets, tasks, graph)
        if type(allow_emergency_reserve) is not bool:
            raise ValueError('emergency reserve permission must be an actual boolean')
        if set(incumbent) != {f.fleet_id for f in fleets}:
            raise ValueError('incumbent identities do not match snapshot')
        lookup = {t.task_id: t for t in tasks}
        current = dict(incumbent)
        for f in fleets:
            target = current[f.fleet_id]
            if target is not None and not isinstance(target, str):
                raise ValueError('incumbent task must be one identifier or None')
            if target is not None and (target not in lookup or not eligible(f, lookup[target], graph, allow_emergency_reserve)):
                current[f.fleet_id] = None
        invalidated = current != incumbent
        # A persistent emergency STATE does not authorize endless free switching.
        # Bypass once for a new/changed observed threat. Weight jitter alone is
        # not new evidence; explicit event revision/location is.
        emergencies = {t.task_id: (t.location, t.emergency_revision) for t in tasks if t.emergency}
        emergency = invalidated or any(self.previous_emergencies.get(k) != v for k, v in emergencies.items())
        self.previous_emergencies = emergencies
        q = self.policy.event_quantum
        # Position changes are observed events; risk quantization is just an ablation.
        signature = (tuple((f.fleet_id, f.location, f.power, f.available, f.in_transit, f.flagship, f.allowed_tasks) for f in fleets),
                     tuple((t.task_id, t.location, t.required_power, round(t.weight / q) if q else t.weight, t.emergency, t.emergency_revision) for t in tasks),
                     tuple(sorted((node, tuple(sorted(edges))) for node, edges in graph.items())), allow_emergency_reserve)
        if q and signature == self.previous_signature and not emergency:
            return Decision(current, 'unchanged_event_signature', False, loss(current, fleets, tasks, graph), changes(incumbent, current))
        self.previous_signature = signature
        priorities = None
        if self.policy.flawed_current_deficit:
            covered = powers(current, fleets, tasks)
            priorities = {t.task_id: t.weight * max(0.0, t.required_power - covered[t.task_id]) / t.required_power for t in tasks}
        candidate = greedy(fleets, tasks, graph, allow_emergency_reserve, priorities)
        if not self.policy.flawed_current_deficit:
            candidate = improve(candidate, fleets, tasks, graph, allow_emergency_reserve)
            from_current = improve(current, fleets, tasks, graph, allow_emergency_reserve)
            if loss(from_current, fleets, tasks, graph) <= loss(candidate, fleets, tasks, graph):
                candidate = from_current
        if self.policy.commitment and not emergency:
            # Milestone: arrival at the currently assigned task, not elapsed time.
            for f in fleets:
                target = current[f.fleet_id]
                if target in lookup and (f.in_transit or f.location != lookup[target].location):
                    candidate[f.fleet_id] = target
        validate_plan(candidate, fleets, tasks, graph, allow_emergency_reserve)
        altered = changes(current, candidate)
        improvement = loss(current, fleets, tasks, graph) - loss(candidate, fleets, tasks, graph)
        threshold = self.policy.switching_cost * len(altered) + self.policy.hysteresis
        accept = self.policy.flawed_current_deficit or improvement > (0.0 if emergency else threshold) + 1e-12
        final = candidate if accept else current
        return Decision(final, ('emergency_replan' if emergency else 'beneficial_replan') if accept else 'retain_incumbent', True,
                        loss(final, fleets, tasks, graph), changes(incumbent, final))
