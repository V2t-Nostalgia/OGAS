import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './helpers/dom-shim.mjs';
import { createI18n } from '../js/core/i18n.js';
import { advanceNotice, createSinglePlayer, optionsFor } from '../js/views/single-player.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
const settle = () => new Promise(resolve => setImmediate(resolve));
const rowOf = panel => action => panel.querySelectorAll('.sp-control').find(el => el.dataset.action === action);
const press = async (row, times = 1) => {
  for (let i = 0; i < times; i++) row.querySelector('button').dispatch('click');
  await settle();
};

for (const locale of ['en', 'zh-CN']) test('no control asks for a separate approval tick ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const api = { async post() { return { ok: true, data: { saves: [], running: false } }; } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  assert.equal(panel.querySelectorAll('input').filter(el => el.type === 'checkbox').length, 0);
  assert.ok(!panel.textContent.includes(i18n.t('single.allow')));
  // New games and empire designs live on the start screen, not in this panel.
  assert.equal(rowOf(panel)('setup'), undefined);
  assert.equal(panel.querySelectorAll('textarea').length, 0);
});

for (const locale of ['en', 'zh-CN']) test('save and load send the current draft ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [], refreshed = [];
  const api = { async post(url, body) {
    requests.push(body);
    if (body.action === 'load') return { ok: true, data: { outcome: 'confirmed', result: { paused: true } } };
    if (body.action === 'save') return { ok: true, data: { outcome: 'confirmed', result: { path: 'save games/a/Second.sav' } } };
    return { ok: true, data: { saves: ['save games/a/one.sav', 'save games/a/two.sav'], running: true } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t, data: {
    refresh: key => refreshed.push(key), refreshManaged: () => refreshed.push('managed'),
  } });
  const row = rowOf(panel);
  const save = row('save');
  const name = save.parentNode.querySelector('input');
  // The button itself says when it cannot run; a valid name is all it needs.
  assert.equal(save.querySelector('button').disabled, true);
  name.value = 'Second';
  name.dispatch('input');
  assert.equal(save.querySelector('button').disabled, false);
  await press(save);
  assert.deepEqual([requests[0].action, requests[0].name, requests[0].authorize], ['save', 'Second', 'save']);
  await press(row('saves'));
  const list = row('load').parentNode.parentNode.querySelector('select');
  list.value = 'save games/a/two.sav';
  // Loading inside a running campaign discards unsaved progress: the first press only asks.
  await press(row('load'));
  assert.deepEqual(requests.map(body => body.action), ['save', 'saves']);
  assert.equal(row('load').querySelector('button').textContent, i18n.t('single.confirm_load'));
  await press(row('load'));
  assert.equal(requests[2].path, 'save games/a/two.sav');
  assert.deepEqual([requests[2].authorize, requests[2].confirm], ['load', true]);
  assert.deepEqual(refreshed, ['status', 'selection', 'overview', 'modules', 'managed']);
});

const { settings } = JSON.parse(readFileSync(new URL('../../../../src/iag/platform/NEW_GAME_SETTINGS_462.json', import.meta.url)));
test('size-dependent options and extended crisis scale', () => {
  const opts = (key, size) => optionsFor(settings.find(r => r.key === key), size);
  assert.equal(opts('num_empires','tiny').at(-1), 6);
  assert.ok(opts('crises','small').includes(25));
  assert.ok(!opts('galaxy_shape','tiny').includes('spiral_6'));
});

for (const locale of ['en', 'zh-CN']) test('load from the current main menu ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const calls = [];
  const path = 'save games/b/Day Ten.sav';
  const api = { async post(url, body) {
    calls.push(body);
    return { ok: true, data: body.action === 'saves' ? { saves: [path], running: true, main_menu: true }
      : { outcome: 'confirmed', result: { state: 'loaded', paused: true, path, campaign: { date: '2200.01.10' } } } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  const row = rowOf(panel);
  await press(row('saves'));
  assert.ok(panel.textContent.includes(i18n.t('single.menuHint')));
  assert.equal(row('menu'), undefined);
  panel.querySelector('select').value = path;
  // Nothing is in progress at the main menu, so one press loads.
  await press(row('load'));
  assert.deepEqual([calls[1].path, calls[1].authorize, calls[1].confirm], [path, 'load', true]);
  assert.ok(panel.querySelector('output').textContent.includes('2200.01.10'));
  assert.ok(panel.querySelector('output').textContent.includes(i18n.t('single.paused')));
});

for (const locale of ['en', 'zh-CN']) test('multiplayer lock is explained beside session controls ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const store = { get: () => ({data: { session: { autonomy_revocation_reason: 'multiplayer_host_attempt' } }}) };
  const api = { post: async (_, body) => body.action === 'saves'
    ? {ok: true, data: {saves: ['save games/a/one.sav'], running: true}}
    : {ok: false, error: {message: 'multiplayer_locked'}} };
  const panel = createSinglePlayer({ api, store, i18n, t: i18n.t });
  const row = rowOf(panel);
  for (const op of ['saves', 'load', 'pause', 'save']) {
    if (op === 'save') {
      const name = row(op).parentNode.querySelector('input');
      name.value = 'BlockedMP';
      name.dispatch('input');
    }
    await press(row(op), op === 'load' ? 2 : 1);
    if (op === 'saves') continue;
    assert.ok(panel.querySelector('output').textContent.includes(i18n.t('execution.revoked.locked',
      { reason: i18n.t('execution.revoked.host') })));
  }
});

for (const locale of ['en', 'zh-CN']) test('r31 clock reasons and independent pause ' + locale, () => {
  const { t } = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  for (const [reason, key] of Object.entries({
    multiplayer_locked: 'advanceMultiplayer', pause_locked: 'pauseLocked',
    authorization_expired: 'expired', pause_not_delivered: 'notDelivered', target_overshot: 'overshot',
  })) {
    const notice = advanceNotice(t, { detail: 'run_until_' + reason, emergency_pause: 'paused' });
    assert.equal(notice, t('single.' + key) + ' ' + t('single.advanceStopped'));
    assert.ok(!notice.includes('single.'));
  }
  const pending = advanceNotice(t, { emergency_pause: 'unconfirmed', result: {
    terminal_pause_posted: true, authorization_expired: true, target_overshot: true, game_date: '2204.01.03',
  } });
  assert.equal(pending, ['overshot', 'expired', 'pausePosted'].map(k => t('single.' + k)).join(' ') + ' 2204.01.03');
  assert.equal(advanceNotice(t, { outcome: 'confirmed', detail: 'date', result: { target_overshot: false } }), '');
});

// Leaving the campaign discards unsaved progress, so it is always asked twice; a refused
// attempt puts the button back, and a single further press does not send it again.
const MENU_REPLIES = {
  'the opening dialog blocks leaving': [{ outcome: 'rejected', detail: 'session_menu_blocked', result: { state: 'in_campaign' } },
    i18n => i18n.t('single.menuBlocked')],
  'the engine call had no observed effect': [{ outcome: 'rejected', detail: 'session_menu_effect_not_observed_no_retry',
    result: { state: 'not_executed', modal_state: 'unknown' } }, i18n => i18n.t('single.menuNotExecuted')],
  'a known dialog is in the way': [{ outcome: 'rejected', detail: 'session_menu_modal_blocked',
    result: { state: 'not_executed', modal_state: 'blocked', modal_kind: 'start_screen', modal_window: 'future_window' } },
  i18n => i18n.t('single.menuModalBlocked', { name: i18n.t('single.modal.startScreen') })],
  'an unknown dialog is in the way': [{ outcome: 'rejected', detail: 'session_menu_modal_blocked',
    result: { state: 'not_executed', modal_state: 'blocked', modal_kind: 'unknown_future', modal_window: 'future_window' } },
  i18n => i18n.t('single.menuModalBlocked', { name: 'future_window' })],
};
for (const locale of ['en', 'zh-CN']) for (const [name, [reply, expected]] of Object.entries(MENU_REPLIES))
test(`return to menu is confirmed in place and reported once when ${name} ${locale}`, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [];
  const api = { async post(_, body) {
    requests.push(body);
    if (body.action === 'saves') return { ok: true, data: { running: true, saves: [] } };
    return { ok: true, data: reply };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  const row = rowOf(panel);
  await press(row('saves'));
  const button = row('menu').querySelector('button');
  await press(row('menu'));
  assert.deepEqual(requests.map(r => r.action), ['saves']);
  assert.equal(button.textContent, i18n.t('single.confirm_menu'));
  await press(row('menu'));
  assert.deepEqual(requests.map(r => r.action), ['saves', 'menu']);
  assert.equal(panel.querySelector('output').textContent, expected(i18n));
  assert.ok(!panel.textContent.includes(i18n.t('single.queued')));
  assert.equal(button.textContent, i18n.t('single.menu'));
  await press(row('menu'));
  assert.deepEqual(requests.map(r => r.action), ['saves', 'menu']);
});
