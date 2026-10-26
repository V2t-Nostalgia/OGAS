# Vendored research source: .integration/military-research/military_operations/prototype/stability_v2.py
# Source SHA256: e78069b98148afc7b41bd93bd2a4e88a131589766dbb116553b2220467b4bdb0
# Adapted only for package-relative imports; see provenance.json.
"""R2 signed evidence policies. Research allocator wrapper, never a native executor.

Loss has arbitrary utility/time units; evidence and switching cost have utility units.
Previous observed signals are held over elapsed time. Current observations earn no
retroactive credit. A statistical false-alarm guarantee is deliberately NOT claimed.
"""
from __future__ import annotations
from dataclasses import dataclass
from copy import deepcopy
from math import exp
from .r1_allocation import (Fleet, Task, Policy, Allocator, Plan, Graph, validate_inputs,
                        validate_plan, finite_number, distance, loss, changes, greedy, improve)

@dataclass(frozen=True)
class EvidenceConfig:
    name: str
    mode: str = 'cusum'
    reference_rate: float = .02
    memory_time: float = 128.0
    horizon: float = 32.0
    switching_charge: float = .23
    travel_price: float = .25
    candidate_limit: int = 32
    max_observation_gap: float = 4.0

@dataclass
class EvidenceDecision:
    plan: Plan
    reason: str
    changed_fleets: tuple[str, ...]
    evidence: float
    threshold: float
    instantaneous_advantage: float
    candidate_count: int


def integrate(evidence: float, signal: float, elapsed: float, config: EvidenceConfig) -> float:
    """Exact zero-order-hold leaky integral; reflected negative evidence is retained until zero."""
    if not finite_number(elapsed) or elapsed < 0:
        raise ValueError('elapsed must be finite and nonnegative')
    if not finite_number(evidence) or not finite_number(signal):
        raise ValueError('invalid evidence input')
    rate = signal - config.reference_rate
    if config.mode == 'positive_only':
        rate = max(0.0, rate)  # Intentionally flawed noise-rectification comparator.
    if config.mode == 'reset' and rate <= 0:
        return 0.0
    if config.mode == 'leaky':
        alpha = exp(-elapsed / config.memory_time)
        return max(0.0, alpha * evidence + config.memory_time * (1 - alpha) * rate)
    return max(0.0, evidence + rate * elapsed)


def key(plan: Plan) -> tuple:
    return tuple(sorted((fleet_id, task_id or '') for fleet_id, task_id in plan.items()))


def projected_switch_cost(old: Plan, new: Plan, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...],
                          graph: Graph, config: EvidenceConfig, edge_times: dict[str, float]) -> float:
    task_by_id = {t.task_id: t for t in tasks}
    changed = changes(old, new)
    result = config.switching_charge * len(changed)
    for f in fleets:
        if f.fleet_id not in changed or new[f.fleet_id] is None:
            continue
        destination = task_by_id[new[f.fleet_id]]
        old_destination = task_by_id.get(old[f.fleet_id])
        old_distance = distance(graph, f.location, old_destination.location) if old_destination else 0
        new_distance = distance(graph, f.location, destination.location)
        additional_time = max(0.0, new_distance - old_distance) * edge_times.get(f.fleet_id, 1.0)
        # Bounded contribution is a declared proxy, NOT a calibrated casualty estimate.
        result += config.travel_price * additional_time * destination.weight * min(1.0, f.power / destination.required_power)
    return result


class EvidenceAllocator:
    def __init__(self, config: EvidenceConfig):
        if not isinstance(config.name, str) or not config.name:
            raise ValueError('config name required')
        if config.mode not in ('cusum', 'leaky', 'reset', 'horizon', 'positive_only'):
            raise ValueError('unknown evidence mode')
        if type(config.candidate_limit) is not int or not 1 <= config.candidate_limit <= 256:
            raise ValueError('candidate_limit must be an integer in1..256')
        for value in (config.reference_rate, config.memory_time, config.horizon, config.switching_charge, config.travel_price, config.max_observation_gap):
            if not finite_number(value) or value < 0:
                raise ValueError('config values must be finite nonnegative numbers')
        if config.memory_time <= 0 or config.horizon <= 0 or config.max_observation_gap <= 0:
            raise ValueError('memory and horizon must be positive')
        self.config = config
        self.safety = Allocator(Policy('r2_safety', switching_cost=1e100, hysteresis=1e100))
        self.last_time = None
        self.last_plan = None
        self.last_context = None
        self.candidates: dict[tuple, Plan] = {}
        self.evidence: dict[tuple, float] = {}
        self.previous_gains: dict[tuple, float] = {}

    def clear(self):
        self.candidates.clear()
        self.evidence.clear()
        self.previous_gains.clear()

    def decide(self, *args, **kwargs) -> EvidenceDecision:
        # Rejected observations consume neither time nor emergency bookkeeping.
        # Commit the complete state only after every validation/calculation succeeds.
        trial = deepcopy(self)
        result = trial._decide(*args, **kwargs)
        self.__dict__.update(trial.__dict__)
        return result

    def _decide(self, fleets: tuple[Fleet, ...], tasks: tuple[Task, ...], graph: Graph, incumbent: Plan,
               now: float, candidates: tuple[Plan, ...] | None = None,
               edge_times: dict[str, float] | None = None, allow_emergency_reserve: bool = False) -> EvidenceDecision:
        validate_inputs(fleets, tasks, graph)
        if not finite_number(now) or now < 0 or (self.last_time is not None and now <= self.last_time):
            raise ValueError('observation time must be finite, nonnegative and strictly increasing')
        if edge_times is not None and not isinstance(edge_times, dict):
            raise ValueError('edge_times must be a mapping or None')
        edge_times = edge_times or {}
        if candidates is not None:
            if not isinstance(candidates, tuple):
                raise ValueError('candidate plans must be a tuple')
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    raise ValueError('candidate plan must be a mapping')
                validate_plan(candidate, fleets, tasks, graph, allow_emergency_reserve)
        if any(k not in incumbent or not finite_number(v) or v <= 0 for k, v in edge_times.items()):
            raise ValueError('invalid fleet edge-time estimate')
        safety = self.safety.decide(fleets, tasks, graph, incumbent, allow_emergency_reserve)
        context = (tuple(sorted((f.fleet_id, f.available, f.flagship, (f.allowed_tasks is None, tuple(sorted(f.allowed_tasks or ())))) for f in fleets)),
                   tuple(sorted((t.task_id, t.location, t.emergency, t.emergency_revision) for t in tasks)),
                   tuple(sorted((n, tuple(sorted(set(v)))) for n, v in graph.items())), allow_emergency_reserve)
        elapsed = 0 if self.last_time is None else now - self.last_time
        gap_reset = elapsed > self.config.max_observation_gap
        if gap_reset:
            self.clear()
            elapsed = 0
        if context != self.last_context or (self.last_plan is not None and key(incumbent) != self.last_plan):
            self.clear()
        self.last_time, self.last_context = now, context
        if safety.plan != incumbent:
            self.clear()
            self.last_plan = key(safety.plan)
            return EvidenceDecision(safety.plan, safety.reason, changes(incumbent, safety.plan), 0, 0, 0, 0)
        if candidates is None:
            candidate = improve(greedy(fleets, tasks, graph, allow_emergency_reserve), fleets, tasks, graph, allow_emergency_reserve)
            candidates = (candidate,)
        for candidate in candidates:
            validate_plan(candidate, fleets, tasks, graph, allow_emergency_reserve)
            candidate_key = key(candidate)
            if candidate_key != key(incumbent) and candidate_key not in self.candidates:
                if len(self.candidates) >= self.config.candidate_limit:
                    raise ValueError('candidate cache limit reached; provide a bounded coherent candidate set')
                self.candidates[candidate_key] = dict(candidate)
                self.evidence[candidate_key] = 0.0
        # Include previously retained alternatives even if they are currently worse.
        current_loss = loss(incumbent, fleets, tasks, graph, travel_cost=0)
        best = None
        best_surplus = float('-inf')
        for candidate_key, candidate in list(self.candidates.items()):
            try:
                validate_plan(candidate, fleets, tasks, graph, allow_emergency_reserve)
            except ValueError:
                del self.candidates[candidate_key]
                self.evidence.pop(candidate_key, None)
                self.previous_gains.pop(candidate_key, None)
                continue
            if candidate_key in self.previous_gains:
                self.evidence[candidate_key] = integrate(self.evidence[candidate_key], self.previous_gains[candidate_key], elapsed, self.config)
            gain = current_loss - loss(candidate, fleets, tasks, graph, travel_cost=0)
            if not finite_number(gain) or not finite_number(self.evidence[candidate_key]):
                raise ValueError('utility/evidence overflow')
            self.previous_gains[candidate_key] = gain
            if self.config.mode == 'reset' and gain <= self.config.reference_rate:
                self.evidence[candidate_key] = 0.0
            evidence = max(0.0, gain - self.config.reference_rate) * self.config.horizon if self.config.mode == 'horizon' else self.evidence[candidate_key]
            threshold = projected_switch_cost(incumbent, candidate, fleets, tasks, graph, self.config, edge_times)
            if not finite_number(evidence) or not finite_number(threshold):
                raise ValueError('projected evidence/cost overflow')
            surplus = evidence - threshold
            if gain > 1e-12 and surplus > best_surplus:
                best = (candidate, evidence, threshold, gain)
                best_surplus = surplus
        if best is not None and best_surplus > 1e-12:
            candidate, evidence, threshold, gain = best
            count = len(self.candidates)
            self.clear()
            self.last_plan = key(candidate)
            return EvidenceDecision(dict(candidate), 'sustained_advantage', changes(incumbent, candidate), evidence, threshold, gain, count)
        self.last_plan = key(incumbent)
        return EvidenceDecision(dict(incumbent), 'observation_gap_reset' if gap_reset else 'retain_evidence', (), best[1] if best else 0,
                                best[2] if best else 0, best[3] if best else 0, len(self.candidates))
