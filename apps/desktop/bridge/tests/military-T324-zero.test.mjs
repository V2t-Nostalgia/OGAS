import test from 'node:test';
import assert from 'node:assert/strict';
import { buildCreateGroup, buildRelease, createOperationDraft, toCreateOperationPayload, validateOperationDraft } from '../js/logic/military.js';

const group = { groupId: '0', role: 'ASSAULT', flagshipFleetId: 0, memberFleetIds: [1], formationLevel: 1 };

test('T324 semantic zero: explicit numeric/string anchor zero differs from no selection', () => {
  for (const anchorSystemId of [0, '0']) {
    const result = buildCreateGroup({ ...group, anchorSystemId });
    assert.deepEqual(result.errors, []);
    assert.equal(result.payload.anchor_system_id, 0);
    assert.equal(result.payload.flagship_fleet_id, 0);
    assert.equal(result.payload.group_id, '0');
    assert.deepEqual(result.payload.member_fleet_ids, [1]);
  }
  for (const anchorSystemId of [null, undefined, '']) {
    assert.equal(buildCreateGroup({ ...group, anchorSystemId }).payload.anchor_system_id, null);
  }
});

test('T324 semantic zero: operation start, endpoint, flank and group identifiers retain zero', () => {
  const adj = new Map([[0, new Set([1])], [1, new Set([0, 2])], [2, new Set([1])]]);
  for (const [start, endpoint, attackLine, left] of [[0, 1, [0, 1], []], [1, 0, [1, 0], []], [1, 2, [1, 2], [0]]]) {
    const draft = { ...createOperationDraft(), name: 'Zero route', requiredPower: 1, groupId: '0', start, endpoint, attackLine, left };
    assert.deepEqual(validateOperationDraft(draft, adj), []);
    const payload = toCreateOperationPayload(draft);
    assert.equal(payload.start_system_id, start);
    assert.equal(payload.endpoint_system_id, endpoint);
    assert.equal(payload.group_id, '0');
    if (left.length) assert.deepEqual(payload.left_flank_system_ids, [0]);
  }
});

test('T324 semantic zero: releasing group string zero and fleet zero preserves both targets', () => {
  const result = buildRelease('release_control', { groupId: '0', fleetIds: [0], reason: 'Player release' });
  assert.deepEqual(result.errors, []);
  assert.equal(result.payload.group_id, '0');
  assert.deepEqual(result.payload.fleet_ids, [0]);
});
