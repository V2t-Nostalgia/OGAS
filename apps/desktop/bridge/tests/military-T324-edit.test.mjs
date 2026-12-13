import { test } from 'node:test';
import assert from 'node:assert/strict';
import { editDraft, editPayload, setWeight, combatGroupEligibility, createOperationDraft, buildAdjacency, validateOperationDraft, toggleFlank } from '../js/logic/military.js';

const operation = () => ({ operation_id: 'edit', name: 'Original', plan: { trunk: [1, 2, 3], left_flank_system_ids: [5], right_flank_system_ids: [6], flank_system_ids: [5, 6], tasks: [
  { role: 'ASSAULT', system_id: 3, required_power: 1200, weight: 2 },
  { role: 'FLANK', system_id: 5, required_power: 700, weight: 3 },
  { role: 'FLANK', system_id: 6, required_power: 700, weight: 1 },
] } });

test('T324 edit prefill shows observed flank power and weights without a false edit', () => {
  const op = operation(), draft = editDraft(op);
  assert.equal(draft.flankRequiredPower, 700); assert.deepEqual(draft.weights, { 3: 2, 5: 3, 6: 1 });
  assert.deepEqual(editPayload(op, draft), { operation: 'edit_operation', operation_id: 'edit' });
});

test('T324 editing one flank preserves all other flank sets in the backend replacement contract', () => {
  const op = operation(), draft = { ...editDraft(op), left: [] }, payload = editPayload(op, draft);
  assert.deepEqual(payload.left_flank_system_ids, []); assert.deepEqual(payload.right_flank_system_ids, [6]); assert.deepEqual(payload.flank_system_ids, []);
});

test('T324 resetting a custom weight sends its actual default and ignores whitespace-only name edits', () => {
  const op = operation(), draft = setWeight(editDraft(op), 5, '');
  assert.deepEqual(editPayload(op, draft).weights, { 5: 1 });
  assert.deepEqual(editPayload(op, { ...editDraft(op), name: '  Original  ' }), { operation: 'edit_operation', operation_id: 'edit' });
});

test('T324 eligibility preserves category evidence and independent move/attack unknowns', () => {
  for (const ship_class of ['shipclass_starbase', 'shipclass_constructor', 'shipclass_science_ship', 'shipclass_military_station']) assert.equal(combatGroupEligibility({ ship_class, power: 999999 }).planning_allowed, false);
  assert.deepEqual(combatGroupEligibility({ power: 999999, kind: 'military' }), { status: 'UNKNOWN', planning_allowed: false, reasons: ['ship_class_not_observed', 'move_callability_unknown'] });
  assert.equal(combatGroupEligibility({ ship_class: 'shipclass_military', can_move: null, can_attack: false }).planning_allowed, true);
  assert.equal(combatGroupEligibility({ ship_class: 'shipclass_military', can_move: null }).status, 'UNKNOWN');
  assert.equal(combatGroupEligibility({ ship_class: 'shipclass_military', can_move: false }).status, 'INELIGIBLE');
  assert.equal(combatGroupEligibility({ ship_class: 'shipclass_military', can_move: true, can_attack: null }).status, 'ELIGIBLE');
  const observed = { status: 'UNKNOWN', planning_allowed: true, reasons: ['move_callability_unknown'] };
  assert.equal(combatGroupEligibility({ combat_group_eligibility: observed }), observed);
});

test('T324 rerouted drafts validate old flanks and permit removing a now-disconnected flank', () => {
  const adj = buildAdjacency([[1, 2], [2, 3], [3, 6]]);
  const d = createOperationDraft({ name: 'Shortened route', start: 1, endpoint: 2, attackLine: [1, 2], requiredPower: 100, left: [6] });
  assert.ok(validateOperationDraft(d, adj).includes('mil.err.flank_not_adjacent'));
  const removed = toggleFlank(d, 6, 'left', adj); assert.deepEqual(removed.left, []); assert.deepEqual(validateOperationDraft(removed, adj), []);
});
