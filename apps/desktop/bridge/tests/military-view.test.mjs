import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildAdjacency, createOperationDraft, setStart, setEndpoint, toggleFlank, flankCandidates, editDraft, editPayload,
  operationSystems, fleetAssignments, draftFormalTargets, statusLamp, executionReadiness, hasEditChanges, recomputeAttackLine,
} from '../js/logic/military.js';

// 1-2-3-4 line, branch 2-5-4, spur 3-6, isolated 9
const adj = buildAdjacency([[1, 2], [2, 3], [3, 4], [2, 5], [5, 4], [3, 6]]);

test('flank candidates are exactly one lane from the attack line', () => {
  assert.deepEqual([...flankCandidates(adj, [1, 2, 3, 4])].sort(), [5, 6]);
  let d = setEndpoint(setStart(createOperationDraft({ name: 'x' }), 1, adj), 4, adj);
  d = toggleFlank(d, 6, 'left', adj);
  assert.deepEqual(d.left, [6]);
  const far = toggleFlank(d, 9, 'right', adj);
  assert.equal(far.flankError, 'mil.err.flank_not_adjacent');
  assert.deepEqual(far.right, []);
  assert.deepEqual(draftFormalTargets(d), [4, 6]);
});

test('edit draft preserves the spearhead and omits unchanged power', () => {
  const op = { operation_id: 'op-1', name: 'Spear', plan: { trunk: [1, 2, 5, 4], left_flank_system_ids: [], right_flank_system_ids: [], flank_system_ids: [], tasks: [{ role: 'ASSAULT', required_power: 2000 }] } };
  const d = recomputeAttackLine(editDraft(op), adj);
  assert.deepEqual(d.attackLine, [1, 2, 5, 4], 'interior systems are kept as waypoints, not re-routed to the shortest path');
  assert.equal(hasEditChanges(editPayload(op, d)), false);
  const p = editPayload(op, { ...d, requiredPower: '2500' });
  assert.equal(p.required_power, 2500);
});

test('operation geometry, assignments and readiness', () => {
  const op = {
    plan: { trunk: [1, 2, 3], left_flank_system_ids: [5], right_flank_system_ids: [], flank_system_ids: [5, 6] },
    groups: { g1: { group_id: 'g1', anchor_system_id: 1, role: 'ASSAULT' } },
    execution: { executor_configured: true, authority_configured: true, capabilities_supplied: false },
    direction: { value: 'advance', supported: true },
  };
  const s = operationSystems(op);
  assert.equal(s.start, 1); assert.equal(s.endpoint, 3);
  assert.deepEqual(s.left, [5]); assert.deepEqual(s.flank, [6]);
  assert.deepEqual(s.anchors.map((a) => a.system_id), [1]);
  const as = fleetAssignments({ groups: [{ group_id: 'g1', operation_id: 'op', status: 'ACTIVE_TASK', flagship_fleet_id: 10, member_fleet_ids: [11] }] });
  assert.equal(as.get('10').flagship, true);
  assert.equal(as.get('11').operationId, 'op');
  assert.equal(statusLamp('PENDING_FOR_TASK'), 'caution');
  const r = executionReadiness(op, { linkState: 'observing' });
  assert.equal(r.ready, false, 'no live session and no capabilities → not ready');
  assert.deepEqual(r.items.filter((i) => !i.ok).map((i) => i.key), ['capabilities', 'live']);
});
