# Vendored research source: .integration/military-research/military_operations/prototype/joint_formation_allocation.py
# Source SHA256: 5768a2410ae84a5ca51e0022508a27f4bb1acd1e619add8d1b72293ad55bd504
# Adapted only for package-relative imports; see provenance.json.
"""Bounded research: joint safe real-flagship anchors and exclusive whole fleets.
All tasks are SAFE staging requirements. Outputs are forecasts, never commands.
"""
from dataclasses import dataclass, replace, asdict
from itertools import product
from time import perf_counter
from .r1_allocation import Fleet, Task, path, distance, loss, powers, validate_inputs

@dataclass(frozen=True)
class Group:
    group_id: str
    role: str
    flagship_id: str
    level: int
    candidates: tuple[str, ...]

@dataclass(frozen=True)
class Member:
    fleet: Fleet
    group_id: str
    operation_id: str = 'op'
    manual: bool = False
    replacement_for: str | None = None
    committed_task: str | None = None
    remaining_route: tuple[str, ...] = ()

@dataclass(frozen=True)
class Instance:
    name: str
    graph: dict
    groups: tuple[Group, ...]
    members: tuple[Member, ...]
    tasks: tuple[Task, ...]
    task_groups: dict
    controlled: tuple[str, ...]
    unsafe: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()
    edited_trunk: tuple[str, ...] = ('H','R','RR')
    terminal: str = 'RR'
    operation_id: str = 'op'


def canonical_instance(s):
    """Only identity collections are unordered; never sort strategic/physical paths."""
    return replace(s,groups=tuple(sorted(s.groups,key=lambda g:g.group_id)),
                   members=tuple(sorted(s.members,key=lambda m:m.fleet.fleet_id)),
                   tasks=tuple(sorted(s.tasks,key=lambda t:t.task_id)))


def plan_tie_key(plan):
    return tuple((fleet_id,plan[fleet_id] or '') for fleet_id in sorted(plan))


def safe_graph(s):
    allowed = set(s.controlled)-set(s.unsafe)-set(s.blocked)
    return {n: tuple(x for x in edges if x in allowed) for n,edges in s.graph.items() if n in allowed}


def radius_graph(s):
    return {n:tuple(x for x in edges if x not in s.blocked) for n,edges in s.graph.items() if n not in s.blocked}

def validate(s):
    validate_inputs(tuple(m.fleet for m in s.members), s.tasks, s.graph)
    gs = {g.group_id:g for g in s.groups}
    ms = {m.fleet.fleet_id:m for m in s.members}
    ts = {t.task_id:t for t in s.tasks}
    if len(gs)!=2 or sorted(g.role for g in s.groups)!=['assault','follow_on']:
        raise ValueError('exactly two distinct assault/follow-on groups required')
    if set(s.task_groups)!=set(ts) or any(g not in gs for g in s.task_groups.values()):
        raise ValueError('task ownership required')
    if not s.edited_trunk or s.edited_trunk[-1]!=s.terminal or any(n not in s.graph for n in s.edited_trunk):
        raise ValueError('invalid immutable strategic intent')
    if any(b not in s.graph[a] for a,b in zip(s.edited_trunk,s.edited_trunk[1:])):
        raise ValueError('trunk must use real edges')
    for g in s.groups:
        if type(g.level) is not int or g.level not in (1,2) or g.flagship_id not in ms:
            raise ValueError('invalid group/real flagship')
        f = ms[g.flagship_id]
        if not f.fleet.flagship or f.group_id!=g.group_id or f.operation_id!=s.operation_id:
            raise ValueError('flagship must be a real owned reserve')
        if not f.fleet.available: raise ValueError('unavailable flagship requires explicit recovery; cannot plan normal deployment')
        if f.fleet.in_transit: raise ValueError('moving flagship needs future observation, not static relocation')
        if any(n not in s.graph for n in g.candidates): raise ValueError('unknown anchor')
    for m in s.members:
        if type(m.manual) is not bool or m.group_id not in gs: raise ValueError('invalid member')
        if m.replacement_for is not None and (m.replacement_for not in gs or gs[m.group_id].role!='follow_on' or gs[m.replacement_for].role!='assault' or m.fleet.flagship):
            raise ValueError('only explicitly permitted follow-on replacement transfer')
        if m.committed_task is not None:
            if m.committed_task not in ts or m.fleet.flagship or not m.fleet.available or m.operation_id!=s.operation_id:
                raise ValueError('invalid active commitment')
            route=m.remaining_route
            if not route or route[0]!=m.fleet.location or route[-1]!=ts[m.committed_task].location or any(b not in s.graph[a] for a,b in zip(route,route[1:])):
                raise ValueError('commitment needs valid actual remaining route')
        elif m.fleet.in_transit and not m.manual:
            raise ValueError('unresolved automated transit cannot be silently reassigned')


def permitted(m, task_id, s):
    owner=s.task_groups[task_id]
    return (m.operation_id==s.operation_id and not m.manual and m.fleet.available
            and not m.fleet.flagship and (owner==m.group_id or owner==m.replacement_for)
            and (m.fleet.allowed_tasks is None or task_id in m.fleet.allowed_tasks))


def anchor_options(s):
    graph=safe_graph(s); ms={m.fleet.fleet_id:m for m in s.members}
    result=[]
    for g in s.groups:
        flagship=ms[g.flagship_id]
        opts=[]
        for anchor in sorted(set(g.candidates)):
            if not path(graph,flagship.fleet.location,anchor): continue
            if flagship.manual and anchor!=flagship.fleet.location: continue
            # Conservatively constrain every point of preserved actual routes.
            commitments=[m for m in s.members if not m.manual and m.committed_task is not None and s.task_groups[m.committed_task]==g.group_id]
            if any(any(n not in graph or distance(radius_graph(s),anchor,n)>g.level for n in m.remaining_route) for m in commitments): continue
            opts.append(anchor)
        result.append(tuple(opts))
    return tuple(result)


def projected(s, anchors):
    graph=safe_graph(s); gs={g.group_id:g for g in s.groups}
    fleets=[]
    for m in s.members:
        allowed=[]
        for t in s.tasks:
            g=gs[s.task_groups[t.task_id]]
            if (permitted(m,t.task_id,s) and path(graph,m.fleet.location,t.location)
                    and distance(radius_graph(s),anchors[g.group_id],t.location)<=g.level):
                allowed.append(t.task_id)
        # Preserve real observations; projection changes eligibility only.
        fleets.append(replace(m.fleet,allowed_tasks=tuple(allowed),available=m.fleet.available and not m.manual and m.operation_id==s.operation_id))
    return tuple(fleets)


def idle_endpoint(s, m, anchors):
    """Maximum radius, not mandatory center rendezvous. Never move a safe insider."""
    graph=safe_graph(s); g=next(g for g in s.groups if g.group_id==m.group_id)
    if m.fleet.fleet_id==g.flagship_id:
        return anchors[g.group_id] if path(graph,m.fleet.location,anchors[g.group_id]) else None
    candidates=[n for n in graph if distance(radius_graph(s),anchors[g.group_id],n)<=g.level and path(graph,m.fleet.location,n)]
    return min(candidates,key=lambda n:(distance(graph,m.fleet.location,n),n)) if candidates else None


def exact_at(s, anchors):
    s=canonical_instance(s)
    graph=safe_graph(s); fleets=projected(s,anchors)
    choices=[]
    for m,f in zip(s.members,fleets):
        if m.committed_task is not None and not m.manual:
            if m.committed_task not in f.allowed_tasks: return None,0
            choices.append((m.committed_task,))
        else:
            # Safe in-radius idle deployment applies only if left unassigned.
            # An authorized replacement can instead join the receiving group.
            can_idle=(m.manual or m.operation_id!=s.operation_id or not f.available or idle_endpoint(s,m,anchors) is not None)
            choices.append(((None,) if can_idle else ())+f.allowed_tasks)
        if not choices[-1]: return None,0
    count=1
    for c in choices: count*=len(c)
    if count>2_000_000: raise ValueError('explicit finite enumeration budget exceeded')
    best=None
    for combo in product(*choices):
        plan=dict(zip((f.fleet_id for f in fleets),combo))
        value=loss(plan,fleets,s.tasks,graph)
        if (best is None or value<best[0]-1e-12
                or (abs(value-best[0])<=1e-12 and plan_tie_key(plan)<plan_tie_key(best[1]))):
            best=(value,plan,fleets)
    return best,count


def solve(s, method='joint'):
    start=perf_counter(); validate(s); s=canonical_instance(s)
    if method not in ('joint','sequential'): raise ValueError('unknown method')
    graph=safe_graph(s); ms={m.fleet.fleet_id:m for m in s.members}
    options=anchor_options(s)
    pairs=[dict(zip((g.group_id for g in s.groups),combo)) for combo in product(*options)]
    def movement(a): return sum(distance(graph,ms[g.flagship_id].fleet.location,a[g.group_id]) for g in s.groups)
    if method=='sequential' and pairs:
        def geometry(a):
            return sum(t.weight for t in s.tasks if distance(radius_graph(s),a[s.task_groups[t.task_id]],t.location)<=next(g.level for g in s.groups if g.group_id==s.task_groups[t.task_id]))
        pairs=[min(pairs,key=lambda a:(-geometry(a),movement(a),tuple(a.values())))]
    best=None; count=0
    for a in pairs:
        answer,n=exact_at(s,a); count+=n
        if answer is None: continue
        key=(answer[0],movement(a),tuple(a.values()))
        if best is None or key<best[0]: best=(key,a,answer)
    base={'method':method,'candidate_pairs':len(pairs),'allocation_combinations':count,'edited_trunk':s.edited_trunk,'terminal':s.terminal,
          'manual_exceptions':[m.fleet.fleet_id for m in s.members if m.manual], 'elapsed_ms':1000*(perf_counter()-start)}
    if best is None: return dict(base,status='NO_ADMISSIBLE_ANCHOR_OR_COMMITMENT',objective=None,objective_bound=None,plan=None,forecast_deployment_radius_violations=None)
    key,a,(value,plan,fs)=best
    assigned=powers(plan,fs,s.tasks)
    committed_plan={m.fleet.fleet_id:m.committed_task if not m.manual else None for m in s.members}
    committed=powers(committed_plan,fs,s.tasks)
    present=powers(committed_plan,fs,s.tasks,onsite=True)
    deployment={}
    for m in s.members:
        if m.manual or m.operation_id!=s.operation_id or not m.fleet.available: continue
        target=plan[m.fleet.fleet_id]
        group=s.task_groups[target] if target is not None else m.group_id
        endpoint=next(t.location for t in s.tasks if t.task_id==target) if target is not None else idle_endpoint(s,m,a)
        deployment[m.fleet.fleet_id]={'group':group,'endpoint':endpoint,'safe_path':m.remaining_route if m.committed_task is not None else path(graph,m.fleet.location,endpoint)}
    current_violations=sum(distance(radius_graph(s),a[m.group_id],m.fleet.location)>next(g.level for g in s.groups if g.group_id==m.group_id) for m in s.members if not m.manual and m.operation_id==s.operation_id and m.fleet.available)
    violations=sum(distance(radius_graph(s),a[s.task_groups[target]],next(t.location for t in s.tasks if t.task_id==target))>next(g.level for g in s.groups if g.group_id==s.task_groups[target]) for target in plan.values() if target is not None)
    return dict(base,status='FINITE_ENUMERATION_OPTIMAL' if method=='joint' else 'FIXED_ANCHOR_ENUMERATION_OPTIMAL',objective=value,objective_bound=value,bound_scope='all_admissible_anchor_pairs' if method=='joint' else 'selected_anchor_pair_only',anchors=a,plan=plan,
        assigned_power=assigned,committed_power=committed,present_power=present,
        shortfall={t.task_id:max(0,t.required_power-assigned[t.task_id]) for t in s.tasks},
        forecast_serviced_tasks=sum(assigned[t.task_id]>=t.required_power for t in s.tasks),
        present_ready_tasks=sum(present[t.task_id]>=t.required_power for t in s.tasks),
        forecast_assigned_target_radius_violations=violations,forecast_deployment_radius_violations=sum(distance(radius_graph(s),a[d['group']],d['endpoint'])>next(g.level for g in s.groups if g.group_id==d['group']) for d in deployment.values()),forecast_deployment=deployment,current_positions_outside_candidate_radius=current_violations,flagship_travel_hops=movement(a),
        completed_game_actions=0)
