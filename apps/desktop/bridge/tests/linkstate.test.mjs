import { test } from 'node:test';
import assert from 'node:assert/strict';
import { classifyLink, createLinkMachine, LINK, canPerform, dimLevel, transitionDuration, ILLUMINATION, DIM_MS, RESTORE_MS } from '../js/logic/linkstate.js';

const expected = { session_id: 's1', country_id: 3 };
const identity = { session_id: 's1', country_id: 3, verified: true, name: 'Empire' };
const status = (o = {}) => ({ session: { write_allowed: false, authorized_country_ids: [], game_date: '2231.04.12', ...o }, errors: {} });

test('classify: observing when healthy but no native authority', () => {
  const c = classifyLink({ backendPhase: 'ready', status: status(), observation: { game_date: '2231.04.12' }, identity, expected });
  assert.equal(c.state, LINK.OBSERVING);
  assert.equal(c.writeAllowed, false);
  assert.equal(c.reasons[0].code, 'no_native_authority');
});

test('classify: live only when write_allowed AND player authorized', () => {
  assert.equal(classifyLink({ backendPhase: 'ready', status: status({ write_allowed: true, authorized_country_ids: [3] }), identity, expected }).state, LINK.LIVE);
  assert.equal(classifyLink({ backendPhase: 'ready', status: status({ write_allowed: true, authorized_country_ids: [4] }), identity, expected }).state, LINK.OBSERVING);
  assert.equal(classifyLink({ backendPhase: 'ready', status: status({ write_allowed: false, authorized_country_ids: [3] }), identity, expected }).state, LINK.OBSERVING);
});

test('classify: lost on backend/observation/identity problems', () => {
  assert.equal(classifyLink({ backendPhase: 'restarting', status: status(), identity, expected }).state, LINK.LOST);
  const s = status(); s.errors.observation = 'save unreadable';
  assert.equal(classifyLink({ backendPhase: 'ready', status: s, identity, expected }).state, LINK.LOST);
  assert.equal(classifyLink({ backendPhase: 'ready', status: status(), observation: { error: 'x' }, identity, expected }).state, LINK.LOST);
  assert.equal(classifyLink({ backendPhase: 'ready', status: status(), identity: { ...identity, verified: false }, expected }).state, LINK.LOST);
  assert.equal(classifyLink({ backendPhase: 'ready', status: status(), identity: { ...identity, country_id: 9 }, expected }).state, LINK.LOST);
  assert.equal(classifyLink({ backendPhase: 'ready', statusError: 'ECONNREFUSED', identity, expected }).state, LINK.LOST);
});

test('machine: loss records last sync and requires fresh identity verification to restore', () => {
  let t = 1000;
  const m = createLinkMachine({ now: () => t, expected });
  const healthy = { backendPhase: 'ready', status: status(), observation: { game_date: '2231.04.12' }, identity };
  assert.equal(m.feed(healthy).state, LINK.OBSERVING);
  t = 5000;
  const lost = m.feed({ ...healthy, backendPhase: 'restarting' });
  assert.equal(lost.state, LINK.LOST);
  assert.equal(m.snapshot().lastSync.wall, 1000);
  assert.equal(m.snapshot().lastSync.gameDate, '2231.04.12');
  assert.equal(m.snapshot().readOnly, true);
  t = 9000;
  const back = m.feed(healthy);
  assert.equal(back.state, LINK.VERIFYING);
  assert.equal(back.needsVerify, true);
  assert.equal(canPerform(m.state, 'platform'), false);
  const r = m.resolveVerification(identity);
  assert.equal(r.restored, true);
  assert.equal(m.state, LINK.OBSERVING);
});

test('machine: reconnection with a different identity → mismatch (route to login), never restore', () => {
  const m = createLinkMachine({ expected });
  const healthy = { backendPhase: 'ready', status: status(), identity };
  m.feed(healthy);
  m.feed({ ...healthy, backendPhase: 'stopped' });
  m.feed(healthy);
  const r = m.resolveVerification({ ...identity, session_id: 'other' });
  assert.equal(r.mismatch, true);
  assert.equal(m.state, LINK.MISMATCH);
  assert.equal(m.feed(healthy).state, LINK.MISMATCH, 'mismatch is sticky until the identity flow resolves it');
});

test('machine: unverified identity on reconnection stays lost', () => {
  const m = createLinkMachine({ expected });
  const healthy = { backendPhase: 'ready', status: status(), identity };
  m.feed(healthy); m.feed({ ...healthy, backendPhase: 'stopped' }); m.feed(healthy);
  m.resolveVerification({ ...identity, verified: false });
  assert.equal(m.state, LINK.LOST);
});

test('permissions per state', () => {
  assert.equal(canPerform(LINK.LIVE, 'game'), true);
  assert.equal(canPerform(LINK.OBSERVING, 'game'), false);
  assert.equal(canPerform(LINK.OBSERVING, 'platform'), true);
  assert.equal(canPerform(LINK.LOST, 'platform'), false);
  assert.equal(canPerform(LINK.LOST, 'read'), true);
});

test('dimming is gradual (2–4 s) and restores gradually', () => {
  assert.ok(DIM_MS >= 2000 && DIM_MS <= 4000);
  assert.equal(transitionDuration(LINK.OBSERVING, LINK.LOST), DIM_MS);
  assert.equal(transitionDuration(LINK.LOST, LINK.OBSERVING), RESTORE_MS);
  const a = dimLevel(1, ILLUMINATION.lost, 0, DIM_MS);
  const mid = dimLevel(1, ILLUMINATION.lost, DIM_MS / 2, DIM_MS);
  const end = dimLevel(1, ILLUMINATION.lost, DIM_MS, DIM_MS);
  assert.equal(a, 1);
  assert.ok(mid < 1 && mid > ILLUMINATION.lost);
  assert.equal(end, ILLUMINATION.lost);
  assert.ok(ILLUMINATION.lost > 0.3, 'historical data must stay readable');
});
