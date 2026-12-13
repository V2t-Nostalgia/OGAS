import { test } from 'node:test';
import assert from 'node:assert/strict';
import { phaseFromRaw, classifyExecution, classifyCommand, classifyTask, classifyIntent, summarizeTick, taskProgress } from '../js/logic/execution.js';

test('raw ledger states map to phases', () => {
  assert.equal(phaseFromRaw('dispatching'), 'submitted');
  assert.equal(phaseFromRaw('provisional_pending_save'), 'accepted');
  assert.equal(phaseFromRaw('execution_observed'), 'accepted');
  assert.equal(phaseFromRaw('confirmed_by_packet'), 'verified');
  assert.equal(phaseFromRaw('confirmed_by_save'), 'verified');
  assert.equal(phaseFromRaw('confirmed_domain_state'), 'verified');
  assert.equal(phaseFromRaw('uncertain'), 'uncertain');
  assert.equal(phaseFromRaw('nonsense'), null);
});

test('accepted is never an effect; domain_state is "recorded", not an in-game effect', () => {
  const acc = classifyExecution({ phase: 'accepted' });
  assert.equal(acc.effect, false);
  assert.equal(acc.terminal, false);
  const rec = classifyExecution({ raw_state: 'confirmed_domain_state' });
  assert.equal(rec.tier, 'recorded');
  assert.equal(rec.effect, false);
  const pkt = classifyExecution({ phase: 'verified', verification_tier: 'packet' });
  assert.equal(pkt.effect, true);
  assert.equal(pkt.labelKey, 'tier.verified_packet');
  const unc = classifyExecution({ phase: 'uncertain' });
  assert.equal(unc.needsInspection, true);
  assert.equal(classifyExecution({ phase: 'weird' }).phase, 'unknown');
});

test('manual diplomacy distinguishes save confirmation, sending, response and consumption', () => {
  const manual = { action_type: 'set_galactic_proposal_stance', raw_state: 'confirmed_by_save',
    phase: 'verified', verification_tier: 'save', save_evidence: { verified: true } };
  assert.equal(classifyExecution(manual).labelKey, 'execution.receipt.confirmed_by_save');
  for (const status of ['sent', 'accepted', 'rejected', 'consumed']) {
    const consumed = status === 'consumed';
    const projected = classifyExecution({ ...manual, phase: consumed ? 'accepted' : 'verified',
      raw_state: consumed ? 'provisional_pending_save' : manual.raw_state,
      save_evidence: { response_status: status } });
    assert.equal(projected.labelKey, 'gdip.receipt_status.' + status);
    if (consumed) assert.equal(projected.effect, false);
  }
});

test('military command ladder', () => {
  assert.equal(classifyCommand('DESIRED'), 'planned');
  assert.equal(classifyCommand('RESERVED'), 'planned');
  assert.equal(classifyCommand('ACCEPTED_PENDING'), 'accepted');
  assert.equal(classifyCommand('ARRIVED'), 'arrived');
  assert.equal(classifyCommand('UNKNOWN'), 'uncertain');
  assert.equal(classifyCommand('ORPHANED'), 'cancelled');
});

test('plan task and intent states', () => {
  assert.equal(classifyTask('claimed'), 'submitted');
  assert.equal(classifyTask('correction_required'), 'deferred');
  assert.equal(classifyIntent('prepared'), 'planned');
  assert.equal(classifyIntent('deferred'), 'deferred');
  const p = taskProgress([{ state: 'verified' }, { state: 'accepted' }, { state: 'cancelled' }, { state: 'failed' }]);
  assert.deepEqual(p, { total: 3, done: 1, accepted: 1, failed: 1, uncertain: 0 });
});

test('tick result is split by truth tier', () => {
  const rows = summarizeTick({
    role_responses: [{ role: 'economy', message: 'Raising alloys.' }],
    planned_roles: ['economy'],
    submitted: [{ action_type: 'build', accepted: true }, { action_type: 'x', accepted: false, error: 'denied' }],
    verified: [{ intent_id: 'r1', verified: true, state: 'verified' }],
    deferred: [{ reason: 'session_write_denied', detail: 'no live game' }],
    errors: ['boom'],
  });
  const tiers = rows.map((r) => r.tier);
  assert.deepEqual(tiers, ['response', 'proposal', 'submitted', 'accepted', 'verified', 'deferred', 'failed']);
  assert.equal(rows.find((r) => r.tier === 'deferred').items[0].label, 'session_write_denied');
  assert.deepEqual(summarizeTick(null), []);
});
