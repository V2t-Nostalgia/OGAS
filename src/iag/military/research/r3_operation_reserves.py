# Vendored research source: .integration/military-research/military_operations/prototype/operation_reserves.py
# Source SHA256: 41547def298879b7d3a5e18b6b0aab05030302c8f7d8a4801943c80d7b2bb1ae
# Adapted only for package-relative imports; see provenance.json.
"""R3 deterministic reservation experiment; not a native command executor.

Extends the R1 counterfactual/commitment design without a new optimization claim.
The tiny enumerator tests semantics, not production scalability. ACK/arrival are
explicit synthetic events; no game battle, occupation or casualty simulation.
"""
from dataclasses import dataclass, replace
from itertools import product

from .r1_allocation import Fleet, Task, eligible, loss, powers, attack_ready, validate_inputs, distance, finite_number
from .r1_domain import OwnershipRegistry, FleetControl, Rotation, RepairState

GRAPH = {'pool': ('front', 'flank', 'rear', 'repair'),
         'front': ('pool',), 'flank': ('pool',),
         'rear': ('pool',), 'repair': ('pool',)}
POLICIES = ('naive_free_reserve', 'counterfactual', 'unqualified_commitment', 'reservation_commitment')


@dataclass
class Motion:
    generation: int
    target: str
    task_id: str
    ack_at: int
    arrival_at: int
    acknowledged: bool = False


class ReserveOperation:
    def __init__(self, policy, *, delay=1, travel=3, reserve_power=10):
        if policy not in POLICIES or type(delay) is not int or delay < 1 or type(travel) is not int or travel < 1:
            raise ValueError('invalid synthetic policy or causal timing')
        if not finite_number(reserve_power) or reserve_power < 0:
            raise ValueError('reserve power must be finite nonnegative number, not boolean')
        self.policy, self.delay, self.travel = policy, delay, travel
        self.registry = OwnershipRegistry()
        for group in ('assault', 'follow_on'):
            self.registry.assign_group(group, 'operation')
        self.fleets = {
            'damaged': Fleet('damaged', 10, 'front', available=False),
            'reserve': Fleet('reserve', reserve_power, 'pool'),
            'flagship': Fleet('flagship', 30, 'pool', flagship=True),
            'follow_flagship': Fleet('follow_flagship', 30, 'pool', flagship=True)}
        for name in self.fleets:
            self.registry.enroll(name, 'assault' if name in ('damaged', 'flagship') else 'follow_on')
        self.controls = {name: FleetControl(name) for name in self.fleets}
        self.plan = {name: None for name in self.fleets}
        self.tasks = (Task('front', 'front', 10, 2), Task('flank', 'flank', 10, 1.5))
        self.rotation = Rotation('damaged', 'front', 10, 'repair', 'pool')
        self.motions = {}  # submitted, awaiting outcome
        self.active = {}  # accepted physical movement, independent of desired plan
        self.unknown = set()
        self.rejected = set()
        self.last_dispatched = {name: None for name in self.fleets}
        self.generation = {name: 0 for name in self.fleets}
        self.commands = []
        self.last_snapshot = -1
        self.last_event_step = -1
        self.last_task_signature = None
        self.previous_tasks = {}
        self.last_result = None
        self.repair_return_step = None
        self.suppressed_stale_events = 0

    def _transfer(self, name, destination):
        source = self.registry.fleet_groups[name]
        if source != destination:
            self.registry.transfer_member(name, source, destination)

    def manual_override(self, name):
        self.controls[name].observe_manual_order()
        self.plan[name] = None
        self.motions.pop(name, None)
        self.active.pop(name, None)
        self.unknown.discard(name)
        self.generation[name] += 1
        self.fleets[name] = replace(self.fleets[name], available=False, in_transit=False)

    def repair_observation(self, system, *, complete=False, step=None):
        state = self.rotation.observe_damaged(system, repair_complete=complete)
        self.fleets['damaged'] = replace(self.fleets['damaged'], location=system,
                                       available=state == RepairState.FOLLOW_ON_POOL and not self.controls['damaged'].manual_override,
                                       in_transit=state in (RepairState.WITHDRAWING, RepairState.RETURNING))
        if state == RepairState.FOLLOW_ON_POOL:
            self._transfer('damaged', 'follow_on')
            self.repair_return_step = step

    def observe_physical_position(self, name, system, *, in_transit):
        """External physical observation, not an ACK or automatic reconciliation.

        Supports both latent outcomes of UNKNOWN. Keep an unresolved fleet out
        of the attack gate even if physically observed at the target.
        """
        if name not in self.fleets or system not in GRAPH or type(in_transit) is not bool:
            raise ValueError('invalid physical observation')
        self.fleets[name] = replace(self.fleets[name], location=system,
                                   in_transit=in_transit or name in self.motions)

    def apply_ack(self, name, generation, *, outcome='accepted', step=None):
        if outcome not in ('accepted', 'rejected', 'unknown'):
            raise ValueError('invalid command outcome')
        motion = self.motions.get(name)
        if motion is None or generation != motion.generation or self.controls[name].manual_override:
            self.suppressed_stale_events += 1
            return False
        event_step = motion.ack_at if step is None else step
        if type(event_step) is not int or event_step < motion.ack_at - self.delay or event_step < max(self.last_snapshot, self.last_event_step):
            raise ValueError('ACK time must be causal integer observation time')
        if outcome == 'accepted' and event_step < motion.ack_at:
            raise ValueError('accepted ACK precedes configured causal delay')
        self.last_event_step = event_step
        if outcome == 'unknown':
            self.unknown.add(name)
            return False  # keep exclusive reservation; never treat uncertainty as rejection
        self.unknown.discard(name)
        del self.motions[name]
        if outcome == 'rejected':
            self.rejected.add((name, motion.target))
            prior = self.active.get(name)
            self.plan[name] = prior.task_id if prior else None
            self.fleets[name] = replace(self.fleets[name], in_transit=bool(prior and prior.arrival_at > (step or 0)))
            return False
        motion.acknowledged = True
        accepted_at = motion.ack_at if step is None else step
        hops = distance(GRAPH, self.fleets[name].location, motion.target)
        motion.arrival_at = accepted_at + max(1, int(hops)) * self.travel
        self.active[name] = motion
        self.fleets[name] = replace(self.fleets[name], in_transit=True)
        return True

    def advance(self, step):
        # Existing accepted movement continues while a replacement awaits ACK.
        # Arrival at this tick is resolved before a new accepted command starts.
        for name, motion in list(self.active.items()):
            if step >= motion.arrival_at:
                self.fleets[name] = replace(self.fleets[name], location=motion.target,
                                           in_transit=name in self.motions)
                self._transfer(name, 'assault' if motion.target == 'front' else 'follow_on')
        for name, motion in list(self.motions.items()):
            if step >= motion.ack_at and name not in self.unknown:
                self.apply_ack(name, motion.generation, step=step)

    def _candidate(self, current, fleets, changed_external):
        options = []
        for f in fleets:
            if f.fleet_id in self.unknown:
                options.append((self.motions[f.fleet_id].task_id,))
                continue
            if (self.policy in ('reservation_commitment','unqualified_commitment') and (f.fleet_id in self.motions or (f.fleet_id in self.active and self.active[f.fleet_id].arrival_at > self.now))
                    and not changed_external):
                options.append((current[f.fleet_id],))
            else:
                options.append((None,) + tuple(t.task_id for t in self.tasks if eligible(f, t, GRAPH) and (f.fleet_id, t.location) not in self.rejected))
        if self.policy == 'naive_free_reserve':
            # Deliberate failure: rebuild against CURRENT effective gaps, not the
            # candidate's residual gaps. Pending/unacknowledged assignment counts;
            # ACK makes it disappear from coverage, even though still reserved.
            visible = tuple(replace(f, available=False) if (f.fleet_id in self.active and self.active[f.fleet_id].arrival_at > self.now) else f for f in fleets)
            coverage = powers(current, visible, self.tasks)
            priorities = {t.task_id: t.weight * max(0, t.required_power - coverage[t.task_id]) / t.required_power
                          for t in self.tasks}
            result = {f.fleet_id: None for f in fleets}
            for task in sorted(self.tasks, key=lambda t: (-priorities[t.task_id], t.task_id)):
                candidates = [f for f in fleets if result[f.fleet_id] is None and eligible(f, task, GRAPH)]
                chosen, total = [], 0
                for f in sorted(candidates, key=lambda f: f.fleet_id):
                    if total >= task.required_power:
                        break
                    chosen.append(f); total += f.power
                if total >= task.required_power:
                    for f in chosen:
                        result[f.fleet_id] = task.task_id
            return result
        best = dict(current)
        best_score = loss(best, fleets, self.tasks, GRAPH, travel_cost=0)
        best_changes = 0
        for assignment in product(*options):
            candidate = dict(zip((f.fleet_id for f in fleets), assignment))
            score = loss(candidate, fleets, self.tasks, GRAPH, travel_cost=0)
            # Exact ties retain incumbent. Risk includes every vacated task.
            changed_count = sum(candidate[name] != current[name] for name in current)
            if score < best_score - 1e-12 or (abs(score-best_score) <= 1e-12 and changed_count < best_changes):
                best, best_score, best_changes = candidate, score, changed_count
        return best

    def observe(self, snapshot, *, tasks=None):
        if type(snapshot) is not int or snapshot < max(self.last_snapshot, self.last_event_step):
            raise ValueError('snapshot regression')
        if snapshot == self.last_snapshot:
            if tasks is not None and tasks != self.tasks:
                raise ValueError('same snapshot has conflicting task payload')
            return dict(self.last_result, commands=[])  # never resubmit an intent
        if tasks is not None:
            validate_inputs(tuple(self.fleets.values()), tasks, GRAPH)
        self.now = snapshot
        self.advance(snapshot)
        if tasks is not None:
            self.tasks = tasks
        signature = tuple((t.task_id, t.location, t.required_power, t.weight) for t in self.tasks)
        changed_external = self.last_task_signature is not None and signature != self.last_task_signature
        material_event = any(t.emergency and (t.task_id not in self.previous_tasks or self.previous_tasks[t.task_id].emergency_revision != t.emergency_revision or self.previous_tasks[t.task_id].location != t.location) for t in self.tasks)
        material_event = material_event or any(task_id not in {t.task_id for t in self.tasks} for task_id in self.previous_tasks)
        material_event = material_event or any(t.task_id in self.previous_tasks and t.location != self.previous_tasks[t.task_id].location for t in self.tasks)
        self.previous_tasks = {t.task_id:t for t in self.tasks}
        self.last_task_signature = signature
        if changed_external:
            self.rejected.clear()
        fleets = tuple(self.fleets.values())
        names = {t.task_id for t in self.tasks}
        current = {f.fleet_id: self.plan[f.fleet_id] if f.available and self.plan[f.fleet_id] in names else None for f in fleets}
        candidate = self._candidate(current, fleets, material_event if self.policy == 'reservation_commitment' else changed_external)
        for name in self.unknown:
            candidate[name] = self.motions[name].task_id
        emitted = []
        for f in fleets:
            target = candidate[f.fleet_id]
            # One unresolved request per whole fleet, including UNKNOWN outcomes.
            # Desired task may change, but no duplicate speculative dispatch.
            if f.fleet_id in self.motions:
                continue
            active = self.active.get(f.fleet_id)
            if target is None:
                continue
            target_system = next(t.location for t in self.tasks if t.task_id == target)
            if active is not None and active.task_id == target and active.target == target_system:
                continue
            if self.controls[f.fleet_id].manual_override or f.flagship:
                raise AssertionError('authority or reserve violation')
            target_system = next(t.location for t in self.tasks if t.task_id == target)
            if (f.fleet_id, target_system) in self.rejected:
                continue
            self.generation[f.fleet_id] += 1
            gen = self.generation[f.fleet_id]
            self.motions[f.fleet_id] = Motion(gen, target_system, target, snapshot + self.delay, -1)
            # Conservative present gate while command outcome is unresolved.
            self.fleets[f.fleet_id] = replace(f, in_transit=True)
            event = {'step': snapshot, 'fleet': f.fleet_id, 'from': self.last_dispatched[f.fleet_id],
                     'to': target, 'generation': gen}
            self.last_dispatched[f.fleet_id] = target
            emitted.append(event); self.commands.append(event)
        self.plan = candidate
        front_tasks = {t.task_id for t in self.tasks if t.location == self.rotation.target_system}
        nominated = tuple(name for name, task in self.plan.items() if task in front_tasks and name != 'damaged')
        self.rotation.nominate_replacements(nominated)
        fleets = tuple(self.fleets.values())
        assigned = powers(self.plan, fleets, self.tasks)
        committed_plan = {f.fleet_id: (self.motions[f.fleet_id].task_id if f.fleet_id in self.motions else self.active[f.fleet_id].task_id if f.fleet_id in self.active else None) for f in fleets}
        task_locations = {t.task_id: t.location for t in self.tasks}
        committed_fleets = tuple(replace(f, available=False) if ((self.motions.get(f.fleet_id) or self.active.get(f.fleet_id)) is not None and (self.motions.get(f.fleet_id) or self.active.get(f.fleet_id)).target != task_locations.get(committed_plan[f.fleet_id])) else f for f in fleets)
        committed = powers(committed_plan, committed_fleets, self.tasks)
        present = powers(self.plan, fleets, self.tasks, onsite=True)
        observations = {f.fleet_id: {'alive': True, 'ready': f.available, 'in_transit': f.in_transit,
                                    'system': f.location, 'power': f.power} for f in fleets}
        shortfalls = {t.task_id: max(0, t.required_power - assigned[t.task_id]) for t in self.tasks}
        risk = sum(t.weight * (max(0, t.required_power-present[t.task_id]) / t.required_power
                               + .5 * (present[t.task_id] < t.required_power)) for t in self.tasks)
        result = {'step': snapshot, 'plan': dict(self.plan), 'assigned': assigned, 'committed': committed, 'committed_plan': committed_plan, 'present': present,
                  'shortfall': shortfalls, 'ready': attack_ready(self.plan, fleets, self.tasks),
                  'replacement_fulfilled': self.rotation.replacement_fulfilled(observations),
                  'replacement_shortfall': self.rotation.replacement_shortfall(observations),
                  'risk': risk, 'commands': emitted, 'groups': dict(self.registry.fleet_groups),
                  'repair_state': self.rotation.repair_state.value,
                  'pending': {n: vars(m).copy() for n, m in self.motions.items()},
                  'accepted': {n: vars(m).copy() for n, m in self.active.items()},
                  'unknown': sorted(self.unknown), 'rejected': sorted(self.rejected)}
        self.last_snapshot, self.last_result = snapshot, result
        return result
