// T-275 render-stability shim tests: replaying unchanged data into a rendered
// view must cause zero structural DOM mutations. The only legal writes are
// clock-type text updates (relative times, elapsed seconds); element
// insertions or removals mean a rebuild slipped through and poll ticks will
// restart CSS entry animations again.
//
// Two layers are covered:
//   1. the conversation panel (roster chips, gate, composer, job card, messages)
//   2. the data service dedupe: identical poll payloads must not notify at all.

import { test, after } from 'node:test';
after(() => setTimeout(() => process.exit(), 200));
import assert from 'node:assert/strict';
import { installDom, domStats } from './helpers/dom-shim.mjs';

installDom();

const { createConversation } = await import('../js/logic/conversation.js');
const { createConversationPanel } = await import('../js/views/command.js');
const { createI18n } = await import('../js/core/i18n.js');
const { createStore } = await import('../js/core/store.js');
const { createDataService } = await import('../js/views/data.js');
const { default: en } = await import('../js/locales/en.js');

function makeCtx(convo) {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const listeners = new Map();
  const slices = {
    overview: { data: { departments: [{ role: 'economy', state: 'idle', model: 'm', configured: true }], governance: { governed: true, delegated: true } }, error: null },
    selection: { data: { manage_player: true }, error: null },
    health: { data: {}, error: null },
    status: { data: { session: {} }, error: null },
    link: { data: null, error: null },
    executions: { data: { executions: [] }, error: null },
    plans: { data: null, error: null },
  };
  return {
    t: i18n.t,
    plural: i18n.plural,
    i18n,
    conversation: convo,
    identity: { country_id: 3 },
    api: convo.api,
    can: () => ({ ok: true }),
    sound: { play() {} },
    data: { refresh() {} },
    prefs: { get: () => ({ drawer: { role: 'economy' }, command: { role: 'economy' } }), set() {} },
    store: {
      get: (k) => slices[k] || { data: null, error: null },
      on: (k, fn) => {
        if (!listeners.has(k)) listeners.set(k, new Set());
        listeners.get(k).add(fn);
        return () => listeners.get(k).delete(fn);
      },
      emit: (k) => { for (const fn of listeners.get(k) || []) fn(); },
    },
  };
}

const flush = async (n = 8) => { for (let i = 0; i < n; i++) await Promise.resolve(); };

test('replaying identical transcripts causes zero structural mutations', async () => {
  const transcript = {
    role: 'economy', session_id: 's-economy',
    items: [
      { item_id: 'm1', item_type: 'user_message', kind: 'user', turn_id: 't1', at: '2026-01-01T00:00:01Z', text: 'raise alloys' },
      { item_id: 'r1', item_type: 'reasoning', turn_id: 't1', at: '2026-01-01T00:00:01Z', text: 'checking stockpiles' },
      { item_id: 'c1', item_type: 'tool_call', turn_id: 't1', at: '2026-01-01T00:00:01Z', name: 'observe_empire', arguments: '{}', ok: true, seconds: 1.2, result: '{}' },
      { item_id: 'a1', item_type: 'agent_message', turn_id: 't1', at: '2026-01-01T00:00:02Z', text: 'done', partial: false },
    ],
    turns: [{ type: 'turn.completed', turn_id: 't1', at: '2026-01-01T00:00:02Z' }],
    live: { epoch: 1, cursor: 9, turn_id: null, items: [] },
    running: null, queued: [],
  };
  const transcripts = {
    supreme_leader: { role: 'supreme_leader', session_id: 's', items: [], turns: [], live: { epoch: 1, cursor: 9, turn_id: null, items: [] }, running: null, queued: [] },
    economy: transcript,
    diplomacy: { role: 'diplomacy', session_id: 's', items: [], turns: [], live: { epoch: 1, cursor: 9, turn_id: null, items: [] }, running: null, queued: [] },
    military: { role: 'military', session_id: 's', items: [], turns: [], live: { epoch: 1, cursor: 9, turn_id: null, items: [] }, running: null, queued: [] },
  };
  const pending = [];
  const api = {
    async get(path) {
      if (path.includes('/chat?')) {
        const role = new URLSearchParams(path.split('?')[1]).get('role');
        return { ok: true, data: structuredClone(transcripts[role]) };
      }
      if (path.includes('/agent/events')) return new Promise((resolve) => pending.push(resolve));
      return { ok: true, data: {} };
    },
    async post() { return { ok: false, error: { message: 'x' } }; },
  };
  const convo = createConversation({ api, countryId: 3 });
  const ctx = makeCtx(convo);
  const panel = createConversationPanel(ctx, {});
  convo.start();
  await flush(20);

  domStats.reset();
  // A reset forces a transcript reload with byte-identical content: keyed
  // reconciliation must reuse every row in place. Only clock text may rewrite.
  for (let round = 0; round < 4; round++) {
    const resolve = pending.shift();
    if (resolve) resolve({ ok: true, data: { epoch: 1, cursor: 9, reset: true, events: [] } });
    await flush(20);
    for (const key of ['overview', 'selection', 'health', 'link', 'status', 'executions', 'plans']) {
      ctx.store.emit(key);
    }
    await flush();
  }
  assert.equal(domStats.structural(), 0,
    `no element may be inserted or removed when data is unchanged (adds=${domStats.addEl}, removes=${domStats.removeEl})`);
  panel.destroy();
  convo.dispose();
});


test('data service does not notify subscribers for identical poll payloads', async () => {
  const store = createStore();
  const payload = { departments: [], governance: { governed: true } };
  const api = { async get() { return { ok: true, data: JSON.parse(JSON.stringify(payload)) }; }, async post() { return { ok: false, error: {} }; } };
  const ctx = {
    api,
    store,
    identity: { country_id: 3, session_id: 's1' },
    prefs: { get: () => ({ notifications: { durations: {} } }), set() {} },
    desktop: null,
  };
  const svc = createDataService(ctx);
  let notifications = 0;
  store.on('overview', () => { notifications++; });

  await svc.fetchSlice('overview', 'x');
  const afterFirst = notifications;
  assert.ok(afterFirst >= 1, 'the first payload populates the slice');
  for (let i = 0; i < 4; i++) await svc.fetchSlice('overview', 'x');
  assert.equal(notifications, afterFirst, 'identical re-polls never notify');
  svc.stop();
});

test('data service does not notify subscribers for a repeated identical error', async () => {
  const store = createStore();
  const failure = { kind: 'transport', message: 'offline' };
  const api = { async get() { return { ok: false, error: failure }; }, async post() { return { ok: false, error: {} }; } };
  const ctx = {
    api,
    store,
    identity: { country_id: 3, session_id: 's1' },
    prefs: { get: () => ({ notifications: { durations: {} } }), set() {} },
    desktop: null,
  };
  const svc = createDataService(ctx);
  let notifications = 0;
  store.on('military', () => { notifications++; });

  await svc.fetchSlice('military', 'x');
  const afterFirst = notifications;
  for (let i = 0; i < 3; i++) await svc.fetchSlice('military', 'x');
  assert.equal(notifications, afterFirst, 'a repeated identical error never renotifies');
  svc.stop();
});

// --- T-292: per-view guards must hold even when the slice carries a fresh
// timestamp on every poll (the overview-payload pattern). Root-level
// bookkeeping fields are never part of what a view renders, so the page must
// not rebuild.

function makePageCtx(slices) {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const listeners = new Map();
  const ctx = {
    t: i18n.t,
    plural: i18n.plural,
    i18n,
    identity: { country_id: 3 },
    api: { async get() { return { ok: false, error: {} }; }, async post() { return { ok: false, error: {} }; } },
    can: () => ({ ok: true }),
    sound: { play() {} },
    data: { refresh() {} },
    prefs: { get: () => ({ developer: { enabled: false }, drawer: { role: 'economy' }, command: { role: 'economy' } }), set() {} },
    desktop: null,
    galaxy: {
      dynamic: { fleets: [] },
      adjacency: new Map(),
      system: () => null,
      dyn: () => null,
      country: () => null,
      chart: null,
      communications: [],
    },
    store: {
      get: (k) => slices[k] || { data: null, error: null },
      on: (k, fn) => {
        if (!listeners.has(k)) listeners.set(k, new Set());
        listeners.get(k).add(fn);
        return () => listeners.get(k).delete(fn);
      },
      emit: (k) => { for (const fn of listeners.get(k) || []) fn(); },
    },
  };
  return ctx;
}

test('military page does not rebuild when only a slice timestamp changes', async () => {
  const { createMilitaryPage } = await import('../js/views/military.js');
  const mil = {
    operations: [{ operation_id: 'op-1', name: 'Spear', status: 'ACTIVE_TASK', revision: 1, plan: { trunk: [1, 2], left_flank_system_ids: [], right_flank_system_ids: [], flank_system_ids: [], tasks: [] }, commands: [], groups: {} }],
    groups: [{ group_id: 'g1', name: 'First Fleet', status: 'ACTIVE_TASK', role: 'ASSAULT', flagship_fleet_id: 10, member_fleet_ids: [11] }],
  };
  const slices = {
    military: { data: JSON.parse(JSON.stringify({ ...mil, observed_at: '2026-01-01T00:00:00Z' })), error: null },
    galaxy: { revision: 1, dynamicAt: null, error: null, at: null, loading: false },
    overview: { data: {}, error: null },
  };
  const ctx = makePageCtx(slices);
  const page = createMilitaryPage(ctx);
  await flush();
  assert.ok(page.el, 'page constructed');
  domStats.reset();
  // Same entities, fresh root timestamp: exactly what overview-style payloads do.
  for (let round = 0; round < 4; round++) {
    slices.military = { data: JSON.parse(JSON.stringify({ ...mil, observed_at: new Date(Date.now() + round * 6000).toISOString() })), error: null };
    ctx.store.emit('military');
    ctx.store.emit('galaxy');
    ctx.store.emit('link');
    await flush();
  }
  assert.equal(domStats.structural(), 0,
    `military page must not rebuild on timestamp-only changes (adds=${domStats.addEl}, removes=${domStats.removeEl})`);
  // A real change must still rebuild.
  slices.military = { data: JSON.parse(JSON.stringify({ ...mil, operations: [], observed_at: '2026-01-01T01:00:00Z' })), error: null };
  ctx.store.emit('military');
  await flush();
  assert.ok(domStats.structural() > 0, 'a real operations change rebuilds the order list');
  if (page.destroy) page.destroy();
});

test('modules page does not rebuild when only a slice timestamp changes', async () => {
  const { createModulesPage } = await import('../js/views/modules.js');
  const mods = { modules: [{ module_id: 'galaxy_meeting', version: '1.0', enabled: true, loaded: true }] };
  const slices = {
    modules: { data: JSON.parse(JSON.stringify({ ...mods, fetched_at: '2026-01-01T00:00:00Z' })), error: null },
    status: { data: { services: { broker: 'running' }, session: {} }, error: null },
  };
  const ctx = makePageCtx(slices);
  const page = createModulesPage(ctx);
  await flush();
  domStats.reset();
  for (let round = 0; round < 4; round++) {
    slices.modules = { data: JSON.parse(JSON.stringify({ ...mods, fetched_at: new Date(Date.now() + round * 5000).toISOString() })), error: null };
    slices.status = { data: { services: { broker: 'running' }, session: {}, tick: round }, error: null };
    ctx.store.emit('modules');
    ctx.store.emit('status');
    await flush();
  }
  assert.equal(domStats.structural(), 0,
    `modules page must not rebuild on timestamp-only changes (adds=${domStats.addEl}, removes=${domStats.removeEl})`);
  slices.modules = { data: JSON.parse(JSON.stringify({ ...mods, modules: [], fetched_at: '2026-01-01T01:00:00Z' })), error: null };
  ctx.store.emit('modules');
  await flush();
  assert.ok(domStats.structural() > 0, 'a real module-list change rebuilds');
  if (page.destroy) page.destroy();
});

test('unchanged payload clears a refresh error in subscribed views', async (t) => {
  const store = createStore();
  let reply = { ok: true, data: { modules: [] } };
  const ctx = { api: { get: async () => reply }, store, identity: { country_id: 3, session_id: 's1' },
    prefs: { get: () => ({ notifications: { durations: {} } }), set() {} }, desktop: null };
  const svc = createDataService(ctx);
  t.after(() => svc.stop());
  await svc.fetchSlice('modules', 'modules');
  const changes = [];
  store.on('modules', row => changes.push(row.error?.message ?? 'ready'));
  reply = { ok: false, error: { kind: 'transport', message: 'offline' } };
  await svc.fetchSlice('modules', 'modules');
  reply = { ok: true, data: { modules: [] } };
  await svc.fetchSlice('modules', 'modules');
  await svc.fetchSlice('modules', 'modules');
  assert.deepEqual(changes, ['offline', 'ready']);
});

test('module cards update stale and permission messages while retaining their data', async (t) => {
  const { createModulesPage } = await import('../js/views/modules.js');
  const slices = { modules: { data: { modules: [{ module_id: 'm', enabled: true }] }, error: null },
    status: { data: {} } };
  const ctx = makePageCtx(slices);
  let reason = 'starting';
  ctx.can = () => ({ ok: false, reason });
  const page = createModulesPage(ctx);
  t.after(() => page.destroy());
  const list = page.el.querySelector('.mod-list');
  assert.match(list.textContent, /starting/);
  slices.modules.error = { kind: 'transport', message: 'refresh interrupted' };
  ctx.store.emit('modules');
  assert.match(list.textContent, /refresh interrupted/);
  reason = 'session closed';
  ctx.store.emit('link');
  assert.match(list.textContent, /session closed/);
  assert.doesNotMatch(list.textContent, /starting/);
  slices.modules.error = null;
  ctx.store.emit('modules');
  assert.doesNotMatch(list.textContent, /refresh interrupted/);
});

test('overview clock preserves observation errors and clears a missing timestamp', async (t) => {
  const { createOverviewPage } = await import('../js/views/overview.js');
  const { createGalaxyCache } = await import('../js/logic/galaxy.js');
  const obs = { error: 'observation interrupted', observed_at: '2026-01-01T00:00:00Z', game_date: '2200.01.01' };
  const slices = { overview: { data: { observation: obs }, error: null }, link: { state: 'live', reasons: [] } };
  const ctx = makePageCtx(slices);
  ctx.galaxy = createGalaxyCache();
  const page = createOverviewPage(ctx);
  t.after(() => page.destroy());
  const caption = () => page.el.querySelector('.cap-obs').textContent;
  assert.equal(caption(), obs.error);
  ctx.store.emit('link');
  assert.equal(caption(), obs.error);
  delete obs.error;
  ctx.store.emit('overview');
  assert.notEqual(caption(), '—');
  delete obs.observed_at;
  ctx.store.emit('overview');
  assert.equal(caption(), '—');
});

async function shellFixture(t) {
  const { createShell } = await import('../js/views/shell.js');
  const { ElementShim } = await import('./helpers/dom-shim.mjs');
  Object.defineProperty(ElementShim.prototype, 'parentElement', { configurable: true, get() { return this.parentNode; } });
  t.after(() => delete ElementShim.prototype.parentElement);
  const originalWindow = globalThis.window;
  const originalLocation = globalThis.location;
  t.after(() => { globalThis.window = originalWindow; globalThis.location = originalLocation; });
  t.mock.method(globalThis, 'setInterval', () => 0);
  t.mock.method(globalThis, 'setTimeout', () => 0);
  ElementShim.prototype.append = function (...nodes) { for (const node of nodes) this.appendChild(node); };
  t.after(() => delete ElementShim.prototype.append);
  globalThis.window = { addEventListener() {} };
  globalThis.location = { hash: '#/modules' };
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const session = { save_name: 'before.sav', write_allowed: false, campaign_binding: { state: 'bound' } };
  const store = createStore({
    identity: { data: null }, overview: { data: null }, status: { data: { session } },
    modules: { data: { modules: [] } }, link: { state: 'live', lastSync: {} },
    eventsState: { counts: { unread: 0 } },
  });
  const routes = [];
  const ctx = { store, i18n, can: () => ({ ok: true }), t: i18n.t, identity: { name: 'Test', country_id: 0 },
    themeEngine: { current: null }, onTheme() {}, data: { setRoute(page) { routes.push(page); }, refresh() {} },
    events: { list: () => [] }, toasts: { tick: () => ({ shown: [], expired: [] }), visible: () => [], pending: () => 0 },
  };
  const shell = createShell(ctx);
  return { shell, ctx, routes, store, session };
}

test('navigation mounts only visited pages, reuses them and does not force layout', async (t) => {
  const { ElementShim } = await import('./helpers/dom-shim.mjs');
  let layouts = 0;
  Object.defineProperty(ElementShim.prototype, 'offsetWidth', { configurable: true, get() { layouts++; return 640; } });
  t.after(() => delete ElementShim.prototype.offsetWidth);
  const { shell, ctx, routes } = await shellFixture(t);
  const viewport = shell.el.querySelector('.viewport');
  const modules = viewport.firstElementChild;
  assert.equal(viewport.children.length, 1);
  const originalHistory = globalThis.history;
  const pushed = [];
  globalThis.history = { pushState(_state, _title, hash) { pushed.push(hash); location.hash = hash; } };
  t.after(() => { globalThis.history = originalHistory; });
  ctx.api = { get: async () => ({ ok: false, error: { message: 'offline' } }) };
  const rail = shell.el.querySelector('.rail');
  const link = { hash: '#/game-diplomacy' };
  const target = { closest: () => link };
  rail.dispatch('click', { target, button: 0, ctrlKey: true });
  assert.deepEqual(pushed, []);
  rail.dispatch('click', { target, button: 0 });
  const game = viewport.querySelector('.gdip-page');
  assert.equal(modules.hidden, true);
  assert.equal(game.hidden, false);
  assert.ok(game.classList.contains('page-enter'));
  ctx.navigate('#/modules');
  assert.deepEqual(pushed, ['#/game-diplomacy', '#/modules']);
  assert.deepEqual(routes, ['modules', 'game-diplomacy', 'modules']);
  assert.equal(viewport.children.length, 2);
  assert.equal(modules.hidden, false);
  assert.equal(game.hidden, true);
  assert.equal(layouts, 0);
});

test('shell crown follows the current save and campaign status on independent updates', async (t) => {
  const { shell, store, session } = await shellFixture(t);
  const subtitle = shell.el.querySelector('.sub');
  const chip = shell.el.querySelector('.mode-chip');
  assert.match(subtitle.textContent, /before\.sav/);
  store.set('status', { data: { session: { ...session, save_name: 'after.sav' } } });
  assert.match(subtitle.textContent, /after\.sav/);
  assert.equal(chip.hidden, true);
  const mismatch = { state: 'campaign_mismatch', bound: { campaign: 'A' }, actual: { campaign_name: 'B', empire_name: 'C' } };
  store.set('status', { data: { session: { ...session, save_name: 'after.sav', campaign_binding: mismatch } } });
  assert.equal(chip.hidden, false);
  assert.ok(chip.textContent);
});

for (const [key, method, payload] of [
  ['eventsState', 'refreshEvents', { events: [] }],
  ['galaxy', 'refreshGalaxy', { geometry_key: 'same', geometry: { systems: [], hyperlanes: [] },
    dynamic: { systems: [], fleets: [], countries: [] } }],
]) {
  test(key + ' notifies once on recovery even with no new records', async (t) => {
    const store = createStore();
    let reply = { ok: true, data: payload };
    const service = createDataService({ store, api: { get: async () => reply },
      identity: { country_id: 1 }, prefs: { get: () => ({ notifications: { durations: {} } }) } });
    t.after(() => service.stop());
    await service[method]();
    const seen = [];
    store.on(key, state => seen.push(state.error?.message || 'ready'));
    reply = { ok: false, error: { kind: 'transport', message: 'offline' } };
    await service[method]();
    const { geometry, ...unchanged } = payload;
    reply = { ok: true, data: unchanged };
    await service[method]();
    await service[method]();
    assert.deepEqual(seen, ['offline', 'ready']);
  });
}

test('overview refreshes the observation-only tooltip when the reason changes', async (t) => {
  const { createOverviewPage } = await import('../js/views/overview.js');
  const { createGalaxyCache } = await import('../js/logic/galaxy.js');
  const slices = { overview: { data: {} }, link: { state: 'observing', reasons: [{ detail: 'starting' }] } };
  const ctx = makePageCtx(slices);
  ctx.galaxy = createGalaxyCache();
  const page = createOverviewPage(ctx);
  t.after(() => page.destroy());
  const reason = () => page.el.querySelector('.flag.warn').getAttribute('title');
  assert.equal(reason(), 'starting');
  slices.link.reasons = [{ detail: 'waiting for save' }];
  ctx.store.emit('link');
  assert.equal(reason(), 'waiting for save');
});
