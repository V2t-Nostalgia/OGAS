# Vendored research source: .integration/military-research/military_operations/prototype/formation_study.py
# Source SHA256: a811df14cca7d708abf66760686f46051eefea42dde6ffaaa8404a1b1a3801b0
# Adapted only for package-relative imports; see provenance.json.
"""R4 offline formation policy. Proposals only, never native execution.

Control and enemy evidence are independent of arrival. Finite synthetic edge
ETAs are assumptions; no battle, occupation, repair, or Level0 claim.
"""
from dataclasses import dataclass, field
from itertools import combinations
import math
from .r1_domain import ArmyGroup, GroupState, HyperlaneGraph, OperationPlan, OperationProgress, DomainError


@dataclass(frozen=True)
class FleetObservation:
    system: str
    in_transit: bool = False
    alive: bool = True
    # Active attack route is accepted, remaining route evidence, not stale intent.
    attack_target: str | None = None
    remaining_route: tuple[str, ...] = ()
    manual: bool = False


@dataclass(frozen=True)
class Snapshot:
    sequence: int
    fleets: dict[str, FleetObservation]
    controlled: frozenset[str]
    enemies: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Proposal:
    fleet: str
    kind: str
    target: str
    route: tuple[str, ...]


@dataclass
class Maneuver:
    destination: str
    started: int
    deadline: int


def distance(graph, a, b):
    try:
        return graph.distance(a, b)
    except DomainError:
        return float('inf')


def safe_route(graph, start, end, snapshot):
    """BFS on already controlled, no-observed-enemy nodes only.

    Unknown enemy means zero, as required by optimistic observation. Control is
    still positive evidence, not inferred from unknown enemy or fleet arrival.
    """
    safe = {n for n in snapshot.controlled if n in graph.edges and n not in graph.blocked and snapshot.enemies.get(n, 0) == 0}
    if start not in safe or end not in safe:
        return None
    restricted = HyperlaneGraph({n: sorted(graph.edges[n] & safe) for n in sorted(safe)})
    try:
        return restricted.shortest_path(start, end)
    except DomainError:
        return None


def compatible_directions(graph, anchors, targets, radius):
    """Maximum-priority-prefix tie-broken feasible subset; no fleet allocation.

    Target order is supplied strategic priority. Enumerates finite subsets to
    report infeasible simultaneous directions, never replaces their endpoints.
    """
    for count in range(len(targets), -1, -1):
        for indices in combinations(range(len(targets)), count):
            chosen = tuple(targets[i] for i in indices)
            feasible = sorted(a for a in anchors if all(distance(graph, a, t) <= radius for t in chosen))
            if feasible:
                return chosen, tuple(t for t in targets if t not in chosen), feasible[0]
    return (), tuple(targets), None


class FormationStudy:
    def __init__(self, graph, plan, group, edge_ticks, *, stale_after=5, idle_after=8, timeout_slack=3):
        plan.validate(graph)
        if group.formation_level not in (1, 2):
            raise DomainError('Level0 requires native follow evidence')
        if group.assigned_operation != plan.operation_id:
            raise DomainError('Operation ownership mismatch')
        ids = group.member_fleet_ids | {group.flagship_fleet_id}
        if set(edge_ticks) != ids or any(type(v) is not int or v <= 0 for v in edge_ticks.values()):
            raise DomainError('Require positive finite integer edge ETA for each whole fleet')
        self.graph, self.plan, self.group = graph, plan, group
        self.progress = OperationProgress(plan)
        self.edge_ticks = dict(edge_ticks)
        self.stale_after, self.idle_after, self.slack = stale_after, idle_after, timeout_slack
        self.last_sequence, self.last_fresh = -1, 0
        self.last_tick = -1
        self.last_progress, self.last_signature = 0, None
        self.maneuver = None
        self.stalled = None
        self.events = []
        self.last_snapshot = None

    def event(self, tick, kind, **data):
        self.events.append(dict(tick=tick, kind=kind, **data))

    def stall(self, tick, reason):
        if self.stalled is None:
            self.stalled = reason
            self.event(tick, 'stalled', reason=reason)

    def replace_plan(self, plan, tick):
        plan.validate(self.graph)
        if plan.operation_id != self.plan.operation_id:
            raise DomainError('Cannot silently switch operation')
        self.plan = self.progress.plan = plan
        self.event(tick, 'explicit_plan_edit')
        # Do not cancel an existing accepted attack or in-flight maneuver.

    def radius_ok(self, snapshot):
        return all(f in snapshot.fleets and snapshot.fleets[f].alive and
                   distance(self.graph, self.group.anchor_position, snapshot.fleets[f].system) <= self.group.formation_level
                   for f in self.group.member_fleet_ids if f not in snapshot.fleets or not snapshot.fleets[f].manual)

    def desired_targets(self, snapshot):
        if self.group.role == 'ASSAULT':
            if self.plan.trunk[-1] in snapshot.controlled:
                return ()
            return tuple(n for n in self.plan.trunk if n not in snapshot.controlled)[:1]
        # Follow-on independently cleans formal side targets; no assault wait on X.
        side = sorted(self.plan.formal_targets - set(self.plan.trunk) - snapshot.controlled)
        return tuple(side or [n for n in self.plan.trunk if n not in snapshot.controlled])[:1]

    def validate_observation(self, tick, snapshot):
        if type(tick) is not int or tick < 0 or tick < self.last_tick:
            raise DomainError('Clock must be nonnegative monotone integer')
        if type(snapshot.sequence) is not int or snapshot.sequence < 0:
            raise DomainError('Sequence must be nonnegative integer')
        if not set(snapshot.controlled) <= self.graph.edges.keys():
            raise DomainError('Unknown controlled system')
        for n,power in snapshot.enemies.items():
            if n not in self.graph.edges or type(power) not in (int,float) or not math.isfinite(power) or power<0:
                raise DomainError('Invalid enemy observation')
        for fleet,o in snapshot.fleets.items():
            if not isinstance(fleet,str) or not fleet or o.system not in self.graph.edges:
                raise DomainError('Invalid fleet identity/location')
            if any(type(v) is not bool for v in (o.in_transit,o.alive,o.manual)):
                raise DomainError('Observation flags require exact booleans')
            if o.attack_target is not None and o.attack_target not in self.graph.edges:
                raise DomainError('Unknown attack target')
            if o.remaining_route:
                self.graph.validate_route(o.remaining_route)
                if o.remaining_route[0] != o.system:
                    raise DomainError('Remaining route must begin at observed source')
        if snapshot.sequence == self.last_sequence and snapshot != self.last_snapshot:
            raise DomainError('Conflicting same-sequence snapshot')

    def step(self, tick, snapshot):
        self.validate_observation(tick,snapshot)
        self.last_tick = tick
        if snapshot.sequence <= self.last_sequence:
            self.event(tick, 'stale_rejected')
            if tick - self.last_fresh >= self.stale_after:
                self.stall(tick, 'stale_observations')
            return []
        self.last_sequence, self.last_fresh, self.last_snapshot = snapshot.sequence, tick, snapshot
        for f,o in snapshot.fleets.items():
            if f in self.group.member_fleet_ids | {self.group.flagship_fleet_id} and o.alive and o.in_transit and not o.manual and len(o.remaining_route)<2:
                self.stall(tick,'unresolved_automated_transit_route')
                return []
        self.progress.controlled_systems = set(snapshot.controlled)
        for f in sorted(self.group.member_fleet_ids):
            o = snapshot.fleets.get(f)
            if o and o.manual and distance(self.graph,self.group.anchor_position,o.system)>self.group.formation_level:
                self.event(tick,'manual_member_outside_automatic_formation',fleet=f,system=o.system,anchor=self.group.anchor_position,distance=distance(self.graph,self.group.anchor_position,o.system))
        signature = (tuple(sorted(snapshot.controlled)), tuple(sorted((f, o.system, o.in_transit, o.alive) for f, o in snapshot.fleets.items())))
        if signature != self.last_signature:
            self.last_signature, self.last_progress = signature, tick
        flag = snapshot.fleets.get(self.group.flagship_fleet_id)
        if flag is None and self.group.operational_state not in (GroupState.INCAPACITATED, GroupState.SUCCESSION):
            self.stall(tick, 'missing_flagship_observation')
            return []
        if flag is not None and not flag.alive:
            self.group.observe_flagship(self.group.flagship_fleet_id, flag.system, alive=False)
            self.maneuver = None
            self.group.maneuver_task = None
            self.event(tick, 'flagship_loss_frozen', anchor=self.group.anchor_position)
        if self.group.operational_state in (GroupState.INCAPACITATED, GroupState.SUCCESSION):
            successor = self.group.successor_fleet_id
            obs = snapshot.fleets.get(successor)
            if successor and obs and not obs.in_transit:
                if self.group.observe_successor_arrival(successor, obs.system, alive=obs.alive):
                    self.event(tick, 'succession_arrived', anchor=self.group.anchor_position)
                else:
                    return []
            else:
                return []
        flag = snapshot.fleets[self.group.flagship_fleet_id]
        self.group.observe_flagship(self.group.flagship_fleet_id, flag.system)
        if flag.manual:
            self.event(tick,'flagship_manual_anchor_authority_conflict',anchor=flag.system)
            if self.maneuver and tick > self.maneuver.deadline:
                self.stall(tick,'maneuver_deadline_incomplete_manual_flagship')
            return []  # Preserve existing frontline tasks; never override human.
        if self.stalled:
            return []  # Explicit recovery/research decision required, never auto-reset timeout.
        if self.maneuver:
            m = self.maneuver
            if tick > m.deadline:
                self.stall(tick, 'maneuver_deadline_incomplete')
                return []
            dest_safe = m.destination in snapshot.controlled and snapshot.enemies.get(m.destination, 0) == 0
            flag_obs = snapshot.fleets[self.group.flagship_fleet_id]
            remaining_safe = all(n in snapshot.controlled and snapshot.enemies.get(n, 0) == 0 for n in flag_obs.remaining_route)
            if not dest_safe or not remaining_safe:
                self.stall(tick, 'anchor_safety_changed')
                return []
            ids = {f for f in self.group.member_fleet_ids if f not in snapshot.fleets or not snapshot.fleets[f].manual} | {self.group.flagship_fleet_id}
            if (self.group.anchor_position == m.destination and self.radius_ok(snapshot)
                    and all(f in snapshot.fleets and not snapshot.fleets[f].in_transit for f in ids)):
                # Full ArmyGroup.finish_maneuver checks all members, including
                # human-controlled exceptions. Do not misreport that invariant.
                manual = {f for f in self.group.member_fleet_ids if snapshot.fleets[f].manual}
                if manual:
                    self.group.operational_state, self.group.maneuver_task = GroupState.READY, None
                    self.event(tick,'automatic_subset_restored_manual_exceptions',fleets=sorted(manual))
                else:
                    self.group.finish_maneuver(self.graph, {f:o.system for f,o in snapshot.fleets.items()})
                self.event(tick, 'maneuver_completed', duration=tick-m.started)
                self.maneuver = None
            else:
                return []  # No cancellation of an active attack to repair distance.
        if not self.radius_ok(snapshot):
            self.stall(tick, 'unexpected_normal_radius_violation')
            return []
        targets = self.desired_targets(snapshot)
        if not targets:
            return []  # Keep ACTIVE_TASK semantics; no implicit release.
        target = targets[0]
        members = [(f,snapshot.fleets[f]) for f in sorted(self.group.member_fleet_ids) if f in snapshot.fleets]
        idle = [(f,o) for f,o in members if o.alive and not o.manual and not o.in_transit and not o.attack_target]
        if distance(self.graph, self.group.anchor_position, target) <= self.group.formation_level:
            proposals = []
            for f,o in idle:
                route = self.graph.shortest_path(o.system, target)
                if all(distance(self.graph, self.group.anchor_position,n) <= self.group.formation_level for n in route):
                    proposals.append(Proposal(f, 'attack', target, route))
            if proposals:
                return proposals
            if tick-self.last_progress >= self.idle_after:
                self.stall(tick,'awaiting_attack_or_control_evidence')
            return []
        # Candidate anchors can only move through controlled nodes. Every active
        # attack's remaining accepted route must fit destination radius. Idle
        # members can regroup during maneuver; no virtual forward anchor.
        locked = {n for _,o in members if o.attack_target and not o.manual for n in (o.system, o.attack_target, *o.remaining_route)}
        candidates = []
        for anchor in sorted(snapshot.controlled):
            if anchor == self.group.anchor_position:
                continue
            route = safe_route(self.graph, self.group.anchor_position, anchor, snapshot)
            if route and all(distance(self.graph,anchor,n) <= self.group.formation_level for n in locked | {target}):
                # Require genuine improvement toward unresolved target.
                if distance(self.graph,anchor,target) < distance(self.graph,self.group.anchor_position,target):
                    candidates.append((len(route), anchor, route))
        if candidates and not flag.manual and not flag.in_transit:
            _, anchor, route = min(candidates)
            proposals = [Proposal(self.group.flagship_fleet_id, 'anchor_move', anchor, route)]
            durations = [(len(route)-1)*self.edge_ticks[self.group.flagship_fleet_id]]
            for f,o in members:
                if o.manual or not o.alive:
                    continue
                if o.attack_target or o.in_transit:
                    durations.append(max(0,len(o.remaining_route)-1)*self.edge_ticks[f])
                elif distance(self.graph,anchor,o.system) > self.group.formation_level:
                    member_route = safe_route(self.graph,o.system,anchor,snapshot)
                    if member_route is None:
                        self.stall(tick,'member_has_no_safe_regroup_route')
                        return []
                    proposals.append(Proposal(f,'regroup',anchor,member_route))
                    durations.append((len(member_route)-1)*self.edge_ticks[f])
            self.group.begin_maneuver(f'anchor:{tick}:{anchor}')
            self.maneuver = Maneuver(anchor,tick,tick+max(durations)+self.slack)
            self.event(tick,'maneuver_started',destination=anchor,deadline=self.maneuver.deadline)
            return proposals
        if tick-self.last_progress >= self.idle_after:
            self.stall(tick,'no_safe_progress_or_committed_direction_conflict')
        return []
