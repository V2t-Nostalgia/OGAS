import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './helpers/dom-shim.mjs';
import { createI18n } from '../js/core/i18n.js';
import { advanceNotice, createSinglePlayer, optionsFor } from '../js/views/single-player.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
for (const locale of ['en', 'zh-CN']) test('save and load approvals follow the current draft ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [], refreshed = [];
  const api = { async post(url, body) {
    requests.push(body);
    if (body.action === 'load') return { ok: true, data: { outcome: 'confirmed', result: { paused: true } } };
    return { ok: true, data: { saves: ['save games/a/one.sav', 'save games/a/two.sav'], running: true } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t, data: {
    refresh: key => refreshed.push(key), refreshManaged: () => refreshed.push('managed'),
  } });
  const row = action => panel.querySelectorAll('.sp-control').find(el => el.dataset.action === action);
  const grant = action => {
    const box = row(action).querySelector('input');
    box.checked = true;
    box.dispatch('change');
  };
  const save = row('save');
  const name = save.parentNode.querySelector('input');
  assert.equal(save.querySelector('input').disabled, true);
  name.value = 'First';
  name.dispatch('input');
  grant('save');
  assert.equal(save.querySelector('button').disabled, false);
  name.value = 'Second';
  name.dispatch('input');
  assert.equal(save.querySelector('button').disabled, true);
  assert.equal(save.querySelector('input').checked, false);
  grant('saves');
  row('saves').querySelector('button').dispatch('click');
  await new Promise(resolve => setImmediate(resolve));
  const list = row('load').parentNode.querySelector('select');
  list.value = 'save games/a/one.sav';
  grant('load');
  list.value = 'save games/a/two.sav';
  row('load').querySelector('button').dispatch('click');
  assert.deepEqual(requests.map(body => body.action), ['saves']);
  grant('load');
  row('load').querySelector('button').dispatch('click');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests[1].path, 'save games/a/two.sav');
  assert.equal(requests[1].authorize, 'load');
  assert.deepEqual(refreshed, ['status', 'selection', 'overview', 'modules', 'managed']);
});
const { settings } = JSON.parse(readFileSync(new URL('../../../../src/iag/platform/NEW_GAME_SETTINGS_462.json', import.meta.url)));
for (const locale of ['en', 'zh-CN']) test('single player setup ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [];
  const api = { async post(url, body) {
    requests.push([url, body]);
    return { ok: true, data: { settings, empires: [{ key: 'demo', custom: false }], dlcs: [] } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  assert.ok(panel.querySelectorAll('button').every(b => b.disabled));
  const grant = panel.querySelector('input');
  grant.checked = true;
  grant.dispatch('change');
  panel.querySelector('button').dispatch('click');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 1, panel.textContent.slice(0,300));
  assert.equal(requests[0][1].authorize, 'setup');
  assert.equal(grant.checked, false);
  assert.equal(panel.querySelectorAll('.sp-grid').flatMap(el => el.children).length, settings.length, panel.textContent.slice(0,300));
  assert.ok(panel.querySelectorAll('button').every(b => b.disabled));
  assert.ok(panel.textContent.includes(locale === 'en' ? 'Difficulty' : '难度'));
});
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
  async function click(key) {
    const row = panel.querySelectorAll('.sp-control').find(el => el.querySelector('button').textContent === i18n.t('single.' + key));
    const box = row.querySelector('input');
    assert.ok(row.querySelector('button').disabled);
    box.checked = true;
    box.dispatch('change');
    row.querySelector('button').dispatch('click');
    await new Promise(resolve => setImmediate(resolve));
  }
  await click('saves');
  assert.ok(panel.textContent.includes(i18n.t('single.menuHint')));
  assert.ok(!panel.querySelectorAll('button').some(b => b.textContent === i18n.t('single.menu')));
  panel.querySelector('select').value = path;
  await click('load');
  assert.deepEqual([calls[1].path, calls[1].authorize, calls[1].confirm], [path, 'load', true]);
  assert.ok(panel.querySelector('output').textContent.includes('2200.01.10'));
  assert.ok(panel.querySelector('output').textContent.includes(i18n.t('single.paused')));
});

for (const locale of ['en', 'zh-CN']) test('multiplayer lock is explained beside session controls ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const store = { get: () => ({data: { session: { autonomy_revocation_reason: 'multiplayer_host_attempt' } }}) };
  const api = { post: async (_, body) => body.action === 'saves'
    ? {ok: true, data: {saves: ['save games/a/one.sav'], running: true}}
    : {ok: false, error: {message: 'Close the game before changing setup'}} };
  const panel = createSinglePlayer({ api, store, i18n, t: i18n.t });
  for (const op of ['saves', 'load', 'setup', 'pause', 'save']) {
    const row = panel.querySelectorAll('.sp-control').find(el => el.dataset.action === op);
    if (op === 'load') row.parentNode.querySelector('select').value = 'save games/a/one.sav';
    if (op === 'save') {
      const name = row.parentNode.querySelector('input');
      name.value = 'BlockedMP';
      name.dispatch('input');
    }
    const approve = row.querySelector('input');
    approve.checked = true;
    approve.dispatch('change');
    row.querySelector('button').dispatch('click');
    await new Promise(resolve => setImmediate(resolve));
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

for (const locale of ['en', 'zh-CN']) test('menu approval expires when the opening dialog blocks leaving ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [];
  const api = { async post(_, body) {
    requests.push(body);
    if (body.action === 'saves') return { ok: true, data: { running: true, saves: [] } };
    return { ok: true, data: { outcome: 'rejected', detail: 'session_menu_blocked', result: { state: 'in_campaign' } } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  const row = key => panel.querySelectorAll('.sp-control').find(e => e.dataset.action === key);
  for (const key of ['saves', 'menu']) {
    const approval = row(key).querySelector('input');
    approval.checked = true;
    approval.dispatch('change');
    row(key).querySelector('button').dispatch('click');
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.equal(panel.querySelector('output').textContent, i18n.t('single.menuBlocked'));
  assert.ok(!panel.textContent.includes(i18n.t('single.queued')));
  assert.equal(row('menu').querySelector('input').checked, false);
  const button = row('menu').querySelector('button');
  assert.equal(button.disabled, true);
  button.dispatch('click');
  assert.deepEqual(requests.map(r => r.action), ['saves', 'menu']);
});

for (const locale of ['en', 'zh-CN']) test('r32 menu reports observed failure once ' + locale, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [];
  const api = { async post(_, body) {
    requests.push(body);
    if (body.action === 'saves') return { ok: true, data: { running: true, saves: [] } };
    return { ok: true, data: { outcome: 'rejected', detail: 'session_menu_effect_not_observed_no_retry', result: { state: 'not_executed', modal_state: 'unknown' } } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  const row = key => panel.querySelectorAll('.sp-control').find(e => e.dataset.action === key);
  for (const key of ['saves', 'menu']) {
    const approval = row(key).querySelector('input');
    approval.checked = true;
    approval.dispatch('change');
    row(key).querySelector('button').dispatch('click');
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.equal(panel.querySelector('output').textContent, i18n.t('single.menuNotExecuted'));
  assert.ok(!panel.textContent.includes(i18n.t('single.queued')));
  assert.equal(row('menu').querySelector('input').checked, false);
  const button = row('menu').querySelector('button');
  assert.equal(button.disabled, true);
  button.dispatch('click');
  assert.deepEqual(requests.map(r => r.action), ['saves', 'menu']);
});

for (const locale of ['en', 'zh-CN']) for (const kind of ['start_screen', 'unknown_future'])
test('r33 menu consumes approval and identifies dialog ' + locale + kind, async () => {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const requests = [];
  const api = { async post(_, body) {
    requests.push(body);
    if (body.action === 'saves') return { ok: true, data: { running: true, saves: [] } };
    return { ok: true, data: { outcome: 'rejected', detail: 'session_menu_modal_blocked', result: { state: 'not_executed', modal_state: 'blocked', modal_kind: kind, modal_window: 'future_window', return_call_attempted: false } } };
  } };
  const panel = createSinglePlayer({ api, i18n, t: i18n.t });
  const row = key => panel.querySelectorAll('.sp-control').find(e => e.dataset.action === key);
  for (const key of ['saves', 'menu']) {
    const approval = row(key).querySelector('input');
    approval.checked = true;
    approval.dispatch('change');
    row(key).querySelector('button').dispatch('click');
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.equal(panel.querySelector('output').textContent, i18n.t('single.menuModalBlocked', { name: kind === 'start_screen' ? i18n.t('single.modal.startScreen') : 'future_window' }));
  assert.ok(!panel.textContent.includes(i18n.t('single.queued')));
  assert.equal(row('menu').querySelector('input').checked, false);
  const button = row('menu').querySelector('button');
  assert.equal(button.disabled, true);
  button.dispatch('click');
  assert.deepEqual(requests.map(r => r.action), ['saves', 'menu']);
});
