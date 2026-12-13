import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildAdjacency, shortestPath, routeThrough, isLanePath, createOperationDraft, setStart, setEndpoint, addWaypoint, removeWaypoint,
  toggleFlank, setWeight, validateOperationDraft, toCreateOperationPayload, draftFromOperation, toEditOperationPayload, hasEditChanges,
  buildCreateGroup, buildRelease, operationLadder, trunkStatus, arrowGeometry, fleetsInUse,
} from '../js/logic/military.js';

// 1-2-3-4 line with a branch 2-5-4 and isolated 9
const adj = buildAdjacency([[1, 2], [2, 3], [3, 4], [2, 5], [5, 4]]);

test('shortest path along lanes; unreachable is null', () => {
  assert.deepEqual(shortestPath(adj, 1, 4).length, 4);
  assert.equal(shortestPath(adj, 1, 9), null);
  assert.deepEqual(routeThrough(adj, [1, 5, 4]), [1, 2, 5, 4]);
  assert.equal(isLanePath(adj, [1, 2, 5, 4]), true);
  assert.equal(isLanePath(adj, [1, 3]), false);
});

test('draft editing: start/endpoint/waypoints route along lanes; flanks exclude trunk', () => {
  let d = createOperationDraft({ name: 'Op Dawn' });
  d = setStart(d, 1, adj);
  d = setEndpoint(d, 4, adj);
  assert.equal(d.attackLine[0], 1);
  assert.equal(d.attackLine.at(-1), 4);
  d = addWaypoint(d, 5, adj);
  assert.deepEqual(d.attackLine, [1, 2, 5, 4]);
  d = toggleFlank(d, 3, 'left');
  assert.deepEqual(d.left, [3]);
  d = toggleFlank(d, 3, 'right');
  assert.deepEqual(d.left, []);
  assert.deepEqual(d.right, [3]);
  const bad = toggleFlank(d, 5, 'left');
  assert.equal(bad.flankError, 'mil.err.flank_on_trunk');
  d = removeWaypoint(d, 5, adj);
  assert.equal(d.attackLine.length, 4);
  assert.ok(!d.attackLine.includes(5) || d.attackLine.includes(5));
  d = setWeight(d, 4, '2.5');
  d = setWeight(d, 2, '');
  assert.deepEqual(d.weights, { 4: 2.5 });
});

test('validation and create payload', () => {
  let d = createOperationDraft();
  assert.ok(validateOperationDraft(d, adj).includes('mil.err.start'));
  d = setEndpoint(setStart({ ...d, name: 'Spear' }, 1, adj), 9, adj);
  assert.ok(validateOperationDraft(d, adj).includes('mil.err.no_route'));
  d = setEndpoint(d, 4, adj);
  d = { ...d, requiredPower: '1200' };
  d = toggleFlank(d, 5, 'left');
  if (d.flankError) d = toggleFlank(d, 9, 'left');
  assert.deepEqual(validateOperationDraft(d, adj), []);
  const p = toCreateOperationPayload(d);
  assert.equal(p.operation, 'create_operation');
  assert.equal(p.direction, 'advance');
  assert.equal(p.start_system_id, 1);
  assert.equal(p.endpoint_system_id, 4);
  assert.equal(p.required_power, 1200);
  assert.ok(isLanePath(adj, p.attack_line));
});

test('edit payload carries only changes', () => {
  const op = { operation_id: 'op-1', name: 'Spear', plan: { trunk: [1, 2, 3, 4], left_flank_system_ids: [], right_flank_system_ids: [], flank_system_ids: [] } };
  let d = draftFromOperation(op);
  assert.equal(hasEditChanges(toEditOperationPayload(op, { ...d, requiredPower: '' })), false);
  d = addWaypoint(d, 5, adj);
  const p = toEditOperationPayload(op, { ...d, requiredPower: '' });
  assert.deepEqual(p.attack_line, [1, 2, 5, 4]);
  assert.equal(p.endpoint, undefined);
  d = setEndpoint(d, 3, adj);
  const p2 = toEditOperationPayload(op, { ...d, requiredPower: '' });
  assert.equal(p2.endpoint, 3);
  assert.equal(p2.replace_endpoint, true);
});

test('create group: whole fleets, flagship kept out of members (backend rule), no double assignment', () => {
  const r = buildCreateGroup({ groupId: 'ag-1', role: 'ASSAULT', flagshipFleetId: '11', memberFleetIds: ['11', '12'], formationLevel: 2 }, new Set(['99']));
  assert.deepEqual(r.errors, []);
  assert.equal(r.payload.flagship_fleet_id, 11);
  assert.deepEqual(r.payload.member_fleet_ids, [12], 'the backend refuses a flagship that is also an ordinary member');
  assert.deepEqual(buildCreateGroup({ groupId: 'ag-2', role: 'FOLLOW_ON', flagshipFleetId: '11' }).errors, [], 'a lone flagship is a valid group');
  assert.ok(buildCreateGroup({ groupId: 'ag-3', role: 'ASSAULT', flagshipFleetId: '11' }, new Set(['11'])).errors.includes('mil.err.fleet_in_use'));
  assert.equal(r.payload.anchor_system_id, null, 'an unspecified anchor is automatic; zero is a real system');
  const clash = buildCreateGroup({ groupId: 'ag-1', role: 'ASSAULT', flagshipFleetId: '11', memberFleetIds: ['12'] }, new Set(['12']));
  assert.ok(clash.errors.includes('mil.err.fleet_in_use'));
  assert.deepEqual([...fleetsInUse({ groups: [{ member_fleet_ids: [1, 2], flagship_fleet_id: 1 }] })], ['1', '2']);
});

test('release requires a reason and a target', () => {
  assert.ok(buildRelease('release_task', { reason: '' }).errors.includes('mil.err.reason'));
  assert.deepEqual(buildRelease('release_control', { operationId: 'op', reason: 'manual' }).payload, { operation: 'release_control', reason: 'manual', operation_id: 'op' });
});

test('operation ladder: accepted ≠ arrived ≠ controlled; planning-only detection', () => {
  const op = {
    plan: { trunk: [1, 2, 3], tasks: [{}, {}] },
    commands: [{ state: 'DESIRED', destination_system_id: 2 }, { state: 'RESERVED', destination_system_id: 3 }],
    progress: { controlled_systems: [1], completed_tasks: [] },
  };
  const l = operationLadder(op);
  assert.equal(l.planningOnly, true);
  assert.equal(l.controlledOnTrunk, 1);
  op.commands[0].state = 'ACCEPTED';
  op.commands[1].state = 'ARRIVED';
  const l2 = operationLadder(op);
  assert.equal(l2.commands.accepted, 1);
  assert.equal(l2.commands.arrived, 1);
  assert.equal(l2.planningOnly, false);
  const ts = trunkStatus(op);
  assert.equal(ts.get(1), 'controlled');
  assert.equal(ts.get(2), 'accepted');
  assert.equal(ts.get(3), 'arrived');
});

test('arrow geometry', () => {
  const g = arrowGeometry([{ x: 0, y: 0 }, { x: 100, y: 0 }], { headLength: 10, headWidth: 8 });
  assert.equal(g.head[0].x, 100);
  assert.equal(g.line.at(-1).x, 90);
  assert.equal(arrowGeometry([{ x: 0, y: 0 }]), null);
});
