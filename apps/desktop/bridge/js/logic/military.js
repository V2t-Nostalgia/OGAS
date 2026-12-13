// Military plan editing helpers (contract §5.8). DOM-free.
// The attack line (spearhead) must follow observed hyperlanes; flanks are explicit systems.

import { buildAdjacency } from './galaxy.js';
import { classifyCommand } from './execution.js';

export { buildAdjacency };

// Group planning and current command callability are different observations.
// Power and the display-only `kind` never establish combat membership.
export function combatGroupEligibility(fleet = {}) {
  const observed = fleet.combat_group_eligibility;
  if (observed) return observed;
  const reasons = [];
  if (fleet.ship_class != null && fleet.ship_class !== 'shipclass_military') reasons.push(`not_a_combat_fleet:${fleet.ship_class}`);
  if (fleet.stationary_installation === true) reasons.push('stationary_installation');
  if (fleet.mobile === false) reasons.push('fleet_is_not_mobile');
  if (fleet.valid_for_combat === false) reasons.push('valid_for_combat_is_false');
  if (fleet.can_move === false) reasons.push('move_not_callable');
  if (fleet.alive === false) reasons.push('fleet_not_alive');
  if (fleet.manual === true) reasons.push('manual_control');
  if (reasons.length) return { status: 'INELIGIBLE', planning_allowed: false, reasons };
  if (fleet.ship_class == null) reasons.push('ship_class_not_observed');
  if (fleet.can_move == null) reasons.push('move_callability_unknown');
  return { status: reasons.length ? 'UNKNOWN' : 'ELIGIBLE', planning_allowed: fleet.ship_class === 'shipclass_military', reasons };
}

export function operationViewState(op) {
  const plan = op.plan || {};
  return [op.operation_id, op.name, op.status, op.revision, op.required_power, op.direction,
    [plan.trunk, plan.left_flank_system_ids, plan.right_flank_system_ids, plan.flank_system_ids, plan.tasks, plan.revision, plan.fleet_eligibility],
    Object.values(op.groups || {}).map((g) => [g.group_id, g.name, g.role, g.status, Object.entries(g.controls || {}).map(([id, c]) => [id, c.owner, c.state, c.manual_override])]),
    operationLadder(op), [...trunkStatus(op)], op.execution, op.warnings, op.limitations, op.native_follow,
    (op.commands || []).map((c) => [c.kind, c.state, c.fleet_id, c.destination_system_id])];
}

export function shortestPath(adj, from, to) {
  from = Number(from); to = Number(to);
  if (!adj.has(from) || !adj.has(to)) return from === to ? [from] : null;
  if (from === to) return [from];
  const prev = new Map([[from, null]]);
  const queue = [from];
  for (let qi = 0; qi < queue.length; qi++) {
    const cur = queue[qi];
    for (const n of adj.get(cur) || []) {
      if (prev.has(n)) continue;
      prev.set(n, cur);
      if (n === to) {
        const path = [to];
        let p = cur;
        while (p !== null) { path.push(p); p = prev.get(p); }
        return path.reverse();
      }
      queue.push(n);
    }
  }
  return null;
}

// Route through ordered waypoints along lanes. Returns null when any leg is unreachable.
export function routeThrough(adj, points) {
  const pts = points.map(Number).filter((n) => Number.isFinite(n));
  if (!pts.length) return [];
  let path = [pts[0]];
  for (let i = 1; i < pts.length; i++) {
    const leg = shortestPath(adj, pts[i - 1], pts[i]);
    if (!leg) return null;
    path = path.concat(leg.slice(1));
  }
  return path;
}

export function isLanePath(adj, path) {
  if (!Array.isArray(path) || !path.length) return false;
  for (let i = 1; i < path.length; i++) {
    const n = adj.get(Number(path[i - 1]));
    if (!n || !n.has(Number(path[i]))) return false;
  }
  return true;
}

// --- operation draft ---------------------------------------------------------
export function createOperationDraft(init = {}) {
  return {
    name: '', start: null, endpoint: null, waypoints: [], attackLine: [],
    left: [], right: [], flank: [], requiredPower: '', flankRequiredPower: '',
    weights: {}, groupId: null, attackTargets: {}, direction: 'advance', routeError: null,
    ...init,
  };
}

export function recomputeAttackLine(d, adj) {
  if (d.start === null || d.endpoint === null) return { ...d, attackLine: d.start !== null ? [d.start] : [], routeError: null };
  const line = routeThrough(adj, [d.start, ...d.waypoints, d.endpoint]);
  if (!line) return { ...d, attackLine: [], routeError: 'mil.err.no_route' };
  const onLine = new Set(line);
  // a system on the spearhead cannot also be a flank
  return {
    ...d, attackLine: line, routeError: null,
    left: d.left.filter((s) => !onLine.has(s)), right: d.right.filter((s) => !onLine.has(s)), flank: d.flank.filter((s) => !onLine.has(s)),
  };
}

export function setStart(d, id, adj) { return recomputeAttackLine({ ...d, start: Number(id) }, adj); }
export function setEndpoint(d, id, adj) { return recomputeAttackLine({ ...d, endpoint: Number(id) }, adj); }
export function addWaypoint(d, id, adj) {
  id = Number(id);
  if (d.waypoints.includes(id) || id === d.start || id === d.endpoint) return d;
  return recomputeAttackLine({ ...d, waypoints: [...d.waypoints, id] }, adj);
}
export function removeWaypoint(d, id, adj) { return recomputeAttackLine({ ...d, waypoints: d.waypoints.filter((w) => w !== Number(id)) }, adj); }

// side ∈ left | right | flank. Toggling moves a system between sets.
// With `adj`, a flank must lie within one explicit hyperlane of the attack line
// (the backend refuses formal targets outside the trunk's candidates).
export function toggleFlank(d, id, side, adj = null) {
  id = Number(id);
  if (d[side].includes(id)) return { ...d, [side]: d[side].filter((s) => s !== id), flankError: null };
  if (d.attackLine.includes(id)) return { ...d, flankError: 'mil.err.flank_on_trunk' };
  if (adj && d.attackLine.length && !flankCandidates(adj, d.attackLine).has(id)) return { ...d, flankError: 'mil.err.flank_not_adjacent' };
  const without = { left: d.left.filter((s) => s !== id), right: d.right.filter((s) => s !== id), flank: d.flank.filter((s) => s !== id) };
  const had = d[side].includes(id);
  if (!had) without[side] = [...without[side], id];
  return { ...d, ...without, flankError: null };
}

export function setWeight(d, id, value) {
  const weights = { ...d.weights };
  const n = Number(value);
  if (value === '' || value === null || !Number.isFinite(n) || n <= 0) delete weights[Number(id)];
  else weights[Number(id)] = n;
  return { ...d, weights };
}

export function validateOperationDraft(d, adj) {
  const errors = [];
  if (!String(d.name || '').trim()) errors.push('mil.err.name');
  if (d.start === null) errors.push('mil.err.start');
  if (d.endpoint === null) errors.push('mil.err.endpoint');
  if (d.routeError) errors.push(d.routeError);
  else if (d.start !== null && d.endpoint !== null && !isLanePath(adj, d.attackLine) && d.attackLine.length > 1) errors.push('mil.err.not_lanes');
  const flanks = [...d.left, ...d.right, ...d.flank];
  if (flanks.some((id) => d.attackLine.includes(id))) errors.push('mil.err.flank_on_trunk');
  else if (flanks.some((id) => !flankCandidates(adj, d.attackLine).has(id))) errors.push('mil.err.flank_not_adjacent');
  const rp = Number(d.requiredPower);
  if (!(rp > 0)) errors.push('mil.err.power');
  if (d.flankRequiredPower !== '' && d.flankRequiredPower !== null && !(Number(d.flankRequiredPower) > 0)) errors.push('mil.err.flank_power');
  return errors;
}

export function toCreateOperationPayload(d) {
  const p = {
    operation: 'create_operation',
    name: String(d.name).trim(),
    start_system_id: d.start,
    endpoint_system_id: d.endpoint,
    attack_line: d.attackLine,
    required_power: Number(d.requiredPower),
    direction: 'advance',
  };
  if (d.left.length) p.left_flank_system_ids = d.left;
  if (d.right.length) p.right_flank_system_ids = d.right;
  if (d.flank.length) p.flank_system_ids = d.flank;
  if (d.flankRequiredPower !== '' && d.flankRequiredPower !== null && Number(d.flankRequiredPower) > 0) p.flank_required_power = Number(d.flankRequiredPower);
  if (Object.keys(d.weights).length) p.weights = { ...d.weights };
  if (d.groupId) p.group_id = d.groupId;
  if (Object.keys(d.attackTargets || {}).length) p.attack_targets = { ...d.attackTargets };
  return p;
}

// Prefill a draft from an existing operation for editing.
export function draftFromOperation(op) {
  const plan = (op && op.plan) || {};
  const trunk = (plan.trunk || []).map(Number);
  return createOperationDraft({
    name: op.name || '',
    start: trunk.length ? trunk[0] : null,
    endpoint: trunk.length ? trunk[trunk.length - 1] : null,
    waypoints: [],
    attackLine: trunk,
    left: (plan.left_flank_system_ids || []).map(Number),
    right: (plan.right_flank_system_ids || []).map(Number),
    flank: (plan.flank_system_ids || []).map(Number).filter((s) => !(plan.left_flank_system_ids || []).includes(s) && !(plan.right_flank_system_ids || []).includes(s)),
    requiredPower: op.required_power ?? ((plan.tasks || []).filter((t) => t.role === 'ASSAULT').reduce((a, t) => Math.max(a, Number(t.required_power) || 0), 0) || ''),
    flankRequiredPower: (plan.tasks || []).find((t) => t.role === 'FLANK')?.required_power ?? '',
    weights: Object.fromEntries((plan.tasks || []).filter((t) => Number(t.weight) > 0).map((t) => [t.system_id, Number(t.weight)])),
    direction: (op.direction && op.direction.value) || 'advance',
    editing: op.operation_id,
  });
}

const sameList = (a, b) => a.length === b.length && a.every((x, i) => Number(x) === Number(b[i]));
const sameSet = (a, b) => a.length === b.length && a.every((x) => b.map(Number).includes(Number(x)));

export function toEditOperationPayload(op, d) {
  const plan = (op && op.plan) || {};
  const p = { operation: 'edit_operation', operation_id: op.operation_id };
  const trunk = (plan.trunk || []).map(Number);
  if (!sameList(d.attackLine, trunk)) p.attack_line = d.attackLine;
  const oldEnd = trunk.length ? trunk[trunk.length - 1] : null;
  if (d.endpoint !== null && d.endpoint !== oldEnd) { p.endpoint = d.endpoint; p.replace_endpoint = true; }
  if (!sameSet(d.left, plan.left_flank_system_ids || [])) p.left_flank_system_ids = d.left;
  if (!sameSet(d.right, plan.right_flank_system_ids || [])) p.right_flank_system_ids = d.right;
  const oldFlank = (plan.flank_system_ids || []).map(Number).filter((s) => !(plan.left_flank_system_ids || []).map(Number).includes(s) && !(plan.right_flank_system_ids || []).map(Number).includes(s));
  if (!sameSet(d.flank, oldFlank)) p.flank_system_ids = d.flank;
  // The backend replaces all flank metadata as soon as any flank field is sent.
  if (['left_flank_system_ids', 'right_flank_system_ids', 'flank_system_ids'].some((key) => key in p)) {
    p.left_flank_system_ids = d.left; p.right_flank_system_ids = d.right; p.flank_system_ids = d.flank;
  }
  const oldWeights = Object.fromEntries((plan.tasks || []).filter((t) => Number(t.weight) > 0).map((t) => [t.system_id, Number(t.weight)]));
  const weights = {};
  for (const id of draftFormalTargets(d)) {
    const value = d.weights[id] ?? (id === d.endpoint ? 2 : 1);
    if (Number(value) !== Number(oldWeights[id] ?? (id === oldEnd ? 2 : 1))) weights[id] = Number(value);
  }
  if (Object.keys(weights).length) p.weights = weights;
  if (String(d.name).trim() && String(d.name).trim() !== String(op.name || '').trim()) p.name = String(d.name).trim();
  if (Number(d.requiredPower) > 0) p.required_power = Number(d.requiredPower);
  if (d.flankRequiredPower !== '' && Number(d.flankRequiredPower) > 0) p.flank_required_power = Number(d.flankRequiredPower);
  return p;
}

export function hasEditChanges(p) { return Object.keys(p).some((k) => !['operation', 'operation_id'].includes(k)); }

// --- army groups ------------------------------------------------------------
export function newGroupId(name, rand = Math.random) {
  const slug = String(name || 'group').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 24) || 'group';
  return `ag-${slug}-${Math.floor(rand() * 0xffffff).toString(16).padStart(6, '0')}`;
}

// fleetsInUse: Set of fleet ids already in a group/operation.
export function buildCreateGroup(form, fleetsInUse = new Set()) {
  const errors = [];
  const members = [...new Set((form.memberFleetIds || []).map(String))];
  const flag = form.flagshipFleetId != null ? String(form.flagshipFleetId) : null;
  if (!form.groupId) errors.push('mil.err.group_id');
  if (!['ASSAULT', 'FOLLOW_ON'].includes(form.role)) errors.push('mil.err.group_role');
  if (!flag) errors.push('mil.err.flagship');
  // Q10 resolved against the real backend (ArmyGroupSpec): "the flagship cannot also
  // be an ordinary group member" — member_fleet_ids must exclude the flagship.
  const ordinary = flag ? members.filter((m) => m !== flag) : members;
  members.length = 0; members.push(...ordinary);
  const clash = [flag, ...members].filter((m) => m !== null && fleetsInUse.has(m));
  if (clash.length) errors.push('mil.err.fleet_in_use');
  const level = Number(form.formationLevel) === 2 ? 2 : 1;
  const payload = {
    operation: 'create_group', group_id: form.groupId, role: form.role, flagship_fleet_id: numOrStr(flag),
    member_fleet_ids: members.map(numOrStr), formation_level: level,
    anchor_system_id: form.anchorSystemId == null || form.anchorSystemId === '' ? null : Number(form.anchorSystemId),
    allow_emergency_reserve: !!form.allowEmergencyReserve,
  };
  if (form.operationId) payload.operation_id = form.operationId;
  return { payload, errors };
}

export function buildRelease(kind, { operationId, groupId, fleetIds, assignTo, reason }) {
  const errors = [];
  if (!['release_task', 'release_control'].includes(kind)) errors.push('mil.err.release_kind');
  if (!String(reason || '').trim()) errors.push('mil.err.reason');
  if (!operationId && !groupId && !(fleetIds && fleetIds.length)) errors.push('mil.err.release_target');
  const p = { operation: kind, reason: String(reason || '').trim() };
  if (operationId) p.operation_id = operationId;
  if (groupId) p.group_id = groupId;
  if (fleetIds && fleetIds.length) p.fleet_ids = fleetIds.map(numOrStr);
  if (assignTo) p.assign_to = assignTo;
  return { payload: p, errors };
}

function numOrStr(v) { const n = Number(v); return Number.isFinite(n) && String(n) === String(v) ? n : v; }

export function fleetsInUse(military) {
  const s = new Set();
  for (const g of [...((military && military.groups) || []), ...((military && military.army_groups) || [])]) {
    for (const f of g.member_fleet_ids || []) s.add(String(f));
    if (g.flagship_fleet_id != null) s.add(String(g.flagship_fleet_id));
  }
  return s;
}

// --- operation progress ladder ---------------------------------------------
// planned → accepted → arrived → controlled (accepted ≠ arrived ≠ control ≠ victory).
export function operationLadder(op) {
  const commands = (op && op.commands) || [];
  const counts = { planned: 0, accepted: 0, arrived: 0, rejected: 0, failed: 0, uncertain: 0, cancelled: 0, unknown: 0 };
  for (const c of commands) counts[classifyCommand(c.state)] = (counts[classifyCommand(c.state)] || 0) + 1;
  const prog = (op && op.progress) || {};
  const trunk = ((op && op.plan && op.plan.trunk) || []).map(Number);
  const controlled = new Set((prog.controlled_systems || []).map(Number));
  return {
    commands: counts,
    controlledOnTrunk: trunk.filter((s) => controlled.has(s)).length,
    trunkLength: trunk.length,
    tasksDone: (prog.completed_tasks || []).length,
    tasksTotal: ((op && op.plan && op.plan.tasks) || []).length,
    assaultDone: !!prog.assault_done, flankDone: !!prog.flank_done, operationDone: !!prog.operation_done,
    planningOnly: commands.length > 0 && commands.every((c) => ['DESIRED', 'RESERVED'].includes(c.state)),
  };
}

// System status along the trunk for map styling.
export function trunkStatus(op) {
  const out = new Map();
  const prog = (op && op.progress) || {};
  const controlled = new Set((prog.controlled_systems || []).map(Number));
  const arrivedSys = new Set();
  const acceptedSys = new Set();
  for (const c of (op && op.commands) || []) {
    const t = classifyCommand(c.state);
    if (t === 'arrived') arrivedSys.add(Number(c.destination_system_id));
    if (t === 'accepted') acceptedSys.add(Number(c.destination_system_id));
  }
  for (const s of ((op && op.plan && op.plan.trunk) || []).map(Number)) {
    out.set(s, controlled.has(s) ? 'controlled' : arrivedSys.has(s) ? 'arrived' : acceptedSys.has(s) ? 'accepted' : 'planned');
  }
  return out;
}

// Arrow geometry for a screen-space polyline: returns {line:[pts], head:[3 pts]} or null.
export function arrowGeometry(points, { headLength = 14, headWidth = 10 } = {}) {
  if (!points || points.length < 2) return null;
  const a = points[points.length - 2], b = points[points.length - 1];
  const dx = b.x - a.x, dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len, uy = dy / len;
  const hl = Math.min(headLength, len * 0.8);
  const base = { x: b.x - ux * hl, y: b.y - uy * hl };
  const head = [b, { x: base.x - uy * headWidth / 2, y: base.y + ux * headWidth / 2 }, { x: base.x + uy * headWidth / 2, y: base.y - ux * headWidth / 2 }];
  return { line: [...points.slice(0, -1), base], head };
}


// --- continuation helpers (military workspace) ---------------------------------

// Systems one explicit hyperlane away from the attack line (valid flank targets).
export function flankCandidates(adj, trunk) {
  const on = new Set((trunk || []).map(Number));
  const out = new Set();
  for (const s of on) for (const n of adj.get(s) || []) if (!on.has(n)) out.add(n);
  return out;
}

// Edit draft that preserves the current spearhead exactly: interior trunk systems
// become waypoints, so re-routing after a change keeps the shape the player sees.
export function editDraft(op) {
  const d = draftFromOperation(op);
  const trunk = d.attackLine;
  return { ...d, waypoints: trunk.length > 2 ? trunk.slice(1, -1) : [], originalPower: d.requiredPower, originalFlankPower: d.flankRequiredPower };
}

// Edit payload without unchanged power fields (draftFromOperation pre-fills power).
export function editPayload(op, d) {
  const p = toEditOperationPayload(op, d);
  if (d.originalPower !== undefined && d.originalPower !== '' && Number(d.requiredPower) === Number(d.originalPower)) delete p.required_power;
  if (d.originalFlankPower !== undefined && Number(d.flankRequiredPower) === Number(d.originalFlankPower)) delete p.flank_required_power;
  return p;
}

// Map geometry of an operation: start, trunk, endpoint, flanks by side, group anchors.
export function operationSystems(op) {
  const plan = (op && op.plan) || {};
  const trunk = (plan.trunk || []).map(Number);
  const left = (plan.left_flank_system_ids || []).map(Number);
  const right = (plan.right_flank_system_ids || []).map(Number);
  const flank = (plan.flank_system_ids || []).map(Number).filter((s) => !left.includes(s) && !right.includes(s));
  const anchors = [];
  for (const g of Object.values((op && op.groups) || {})) {
    if (g && g.anchor_system_id !== null && g.anchor_system_id !== undefined) anchors.push({ group_id: g.group_id, system_id: Number(g.anchor_system_id), target: g.anchor_target_system_id ?? null, role: g.role });
  }
  return { start: trunk.length ? trunk[0] : null, endpoint: trunk.length ? trunk[trunk.length - 1] : null, trunk, left, right, flank, anchors, all: [...new Set([...trunk, ...left, ...right, ...flank])] };
}

// fleet id (string) → {groupId, operationId, status, role}
export function fleetAssignments(military) {
  const out = new Map();
  for (const g of (military && military.groups) || []) {
    for (const f of [g.flagship_fleet_id, ...(g.member_fleet_ids || [])]) {
      if (f === null || f === undefined) continue;
      out.set(String(f), { groupId: g.group_id, operationId: g.operation_id || null, status: g.status || null, flagship: String(f) === String(g.flagship_fleet_id), role: g.role || null });
    }
  }
  return out;
}

// Formal targets of a draft (endpoint + flanks) — the systems that carry task weights.
export function draftFormalTargets(d) {
  return [...new Set([d.endpoint, ...d.left, ...d.right, ...d.flank].filter((x) => x !== null && x !== undefined).map(Number))];
}

// Control status → lamp class.
export function statusLamp(status) {
  return { ACTIVE_TASK: 'working', PENDING_FOR_TASK: 'caution', IDLE: 'idle', DRAFT: 'off' }[status] || 'off';
}

// Command ladder tier for chips (arrived has its own tier; planned is DESIRED/RESERVED).
export function commandTier(state) { return classifyCommand(state); }

// Readiness to execute: everything that must be true before a command can move a fleet.
export function executionReadiness(op, { linkState = null } = {}) {
  const ex = (op && op.execution) || {};
  const items = [
    { key: 'executor', ok: !!ex.executor_configured },
    { key: 'authority', ok: !!ex.authority_configured },
    { key: 'capabilities', ok: !!ex.capabilities_supplied },
    { key: 'live', ok: linkState === 'live' },
    { key: 'direction', ok: !op || !op.direction || op.direction.supported !== false },
  ];
  return { items, ready: items.every((i) => i.ok) };
}
