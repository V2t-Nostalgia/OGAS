// In-game overlay logic: link, beacon state precedence, notice selection.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { overlayLink, beaconState, noticeList, pendingCount, isMajor, isPendingNotice, shortcutLabel, BEACON } from '../js/logic/beacon.js';
import { eventRoute } from '../js/logic/notifications.js';

const identity = { session_id: 's', country_id: 0, name: 'Concord', verified: true };
const status = { session: { write_allowed: false, authorized_country_ids: [] } };

test('overlay link follows the confirmed empire; no identity → unbound, not lost', () => {
  assert.equal(overlayLink({ backendPhase: 'ready', status, identity, primed: false }).state, 'boot');
  const obs = overlayLink({ backendPhase: 'ready', status, identity });
  assert.deepEqual([obs.state, obs.bound], ['observing', true]);
  const live = overlayLink({ backendPhase: 'ready', status: { session: { write_allowed: true, authorized_country_ids: [0] } }, identity });
  assert.equal(live.state, 'live');
  assert.equal(overlayLink({ backendPhase: 'ready', status, identity: null }).state, 'unbound');
  // platform down: lost, even without identity
  assert.equal(overlayLink({ backendPhase: 'starting', status, identity: null }).state, 'lost');
  assert.equal(overlayLink({ backendPhase: 'ready', status, statusError: 'ECONNREFUSED', identity }).state, 'lost');
  assert.equal(overlayLink({ backendPhase: 'ready', status, identity: { ...identity, verified: false } }).state, 'lost');
});

test('beacon precedence: offline > alert (momentary) > pending > quiet', () => {
  const now = 1000;
  assert.equal(beaconState({ link: 'lost', pending: 3, alertUntil: now + 5, now }), BEACON.OFFLINE);
  assert.equal(beaconState({ link: 'unbound', now }), BEACON.OFFLINE);
  assert.equal(beaconState({ link: 'observing', pending: 2, alertUntil: now + 5, now }), BEACON.ALERT);
  assert.equal(beaconState({ link: 'observing', pending: 2, alertUntil: now - 1, now }), BEACON.PENDING, 'alert settles');
  assert.equal(beaconState({ link: 'live', jobRunning: true, now }), BEACON.PENDING);
  assert.equal(beaconState({ link: 'live', now }), BEACON.QUIET);
  assert.equal(beaconState({ link: 'boot', now }), BEACON.QUIET, 'starting up is not an outage');
});

const ev = (seq, severity, extra = {}) => ({ seq, severity, read: false, acknowledged: false, requires_attention: false, category: 'system', ...extra });

test('major developments and pending notices', () => {
  assert.equal(isMajor(ev(1, 'warning')), true);
  assert.equal(isMajor(ev(1, 'critical', { read: true })), false, 'already read is not news');
  assert.equal(isMajor(ev(1, 'info', { requires_attention: true })), true);
  assert.equal(isMajor(ev(1, 'notice')), false);
  assert.equal(isPendingNotice(ev(1, 'notice')), true);
  assert.equal(isPendingNotice(ev(1, 'info')), false);
  assert.equal(isPendingNotice(ev(1, 'info', { read: true, requires_attention: true })), true, 'attention waits for acknowledgement');
  assert.equal(isPendingNotice(ev(1, 'notice'), 'warning'), false, 'respects the alert threshold');
  assert.equal(pendingCount([ev(1, 'info'), ev(2, 'notice'), ev(3, 'critical', { read: true }), ev(4, 'warning')]), 2);
});

test('notice list: attention first, then newest; read items stay listed; info filtered', () => {
  const list = noticeList([
    ev(1, 'notice', { read: true }), ev(2, 'info'), ev(3, 'warning'),
    ev(4, 'info', { requires_attention: true }), ev(5, 'critical', { requires_attention: true, acknowledged: true, read: true }),
  ]);
  assert.deepEqual(list.map((e) => e.seq), [4, 5, 3, 1]);
  assert.equal(noticeList([ev(1, 'notice'), ev(2, 'notice'), ev(3, 'notice')], { limit: 2 }).length, 2);
});

test('event routes and shortcut labels', () => {
  assert.equal(eventRoute({ category: 'diplomacy' }), '#/diplomacy');
  assert.equal(eventRoute({ category: 'department', refs: { role: 'economy' } }), '#/command/economy');
  assert.equal(eventRoute({ category: 'system', kind: 'config_error' }), '#/settings/empires');
  assert.equal(eventRoute({ category: 'connection' }), null);
  assert.equal(eventRoute(null), null);
  assert.equal(shortcutLabel('Alt+Shift+O'), 'Alt + Shift + O');
  assert.equal(shortcutLabel(''), '');
});
