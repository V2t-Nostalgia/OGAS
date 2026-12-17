import assert from 'node:assert/strict';
import test from 'node:test';
import { normalizeError } from '../js/core/api.js';
import { createAppI18n } from '../js/locales/index.js';
import { createStore } from '../js/core/store.js';
import { createConversation } from '../js/logic/conversation.js';
import { createGalaxyCache } from '../js/logic/galaxy.js';
import { createDataService } from '../js/views/data.js';
import { createCommandPage } from '../js/views/command.js';
import { createDiplomacyPage } from '../js/views/diplomacy.js';
import { createLaunchSettings } from '../js/views/launch.js';
import { createModulesPage } from '../js/views/modules.js';
import { createMilitaryPage } from '../js/views/military.js';
import { createOverviewPage } from '../js/views/overview.js';
import { createGalaxyMap } from '../js/views/galaxymap.js';
import { createByoaSettings } from '../js/views/byoa.js';
import { createSettingsPage } from '../js/views/settings.js';
import { runLogin } from '../js/views/login.js';
import { h } from '../js/core/dom.js';
import { domStats, ElementShim, installDom, NodeShim } from './helpers/dom-shim.mjs';

installDom();
NodeShim.prototype.before ||= function (node) { this.parentNode?.insertBefore(node, this); };
NodeShim.prototype.contains ||= function (node) { return node === this || this.childNodes.some(c => c.contains?.(node)); };
NodeShim.prototype.remove ||= function () { this.parentNode?.removeChild(this); };
NodeShim.prototype.append ||= function (...nodes) { for (const node of nodes) this.appendChild(node); };
globalThis.window = { addEventListener() {}, removeEventListener() {} };
globalThis.history = { replaceState() {} };
globalThis.Path2D ||= class { rect() {} moveTo() {} lineTo() {} closePath() {} };
const slice = data => ({ data, error: null, loading: false, at: 1 });
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

function fixture(t) {
  const keys = ['overview', 'status', 'selection', 'health', 'plans', 'executions', 'diplomacy', 'launch', 'playsets'];
  const store = createStore(Object.fromEntries(keys.map(key => [key, slice(null)])));
  store.set('overview', slice({ departments: [], diplomacy: { available: true }, observation: { game_date: '2200.01.01' } }));
  store.set('status', slice({ session: {} }));
  store.set('link', { state: 'live', reasons: [] });
  const api = { get: async () => ({ ok: true, data: {} }), post: async () => { throw Error('unexpected POST'); } };
  const translate = (key, args) => args ? key + JSON.stringify(args) : key;
  const convo = createConversation({ api, countryId: 3 });
  t.after(() => convo.dispose());
  const prefs = { developer: { enabled: false }, drawer: { role: 'economy' }, command: { role: 'economy' },
    notifications: { durations: {}, toasts: false } };
  return {
    t: translate, plural: (key, count) => key + count, i18n: { locale: 'en', t: translate, number: String },
    identity: { country_id: 3, session_id: 'fixture' }, galaxy: createGalaxyCache(), store, api, conversation: convo,
    can: () => ({ ok: true }), prefs: { get: () => prefs, set() {} }, sound: { play() {}, unlock() {} },
    data: { refresh() {} }, navigate() {}, flash() {},
  };
}

const block = (title, desc, ...body) => h('section', null, title, desc, body);
const named = (root, tag, title) => root.querySelectorAll(tag).find(el => el.textContent === title);
const input = (root, label) => root.querySelectorAll('input').find(el => el.getAttribute('aria-label') === label);
async function click(element) {
  assert.ok(element);
  assert.equal(element.disabled, false);
  for (const handler of element.listeners.get('click') || []) await handler({ target: element });
}
function unchanged(action) {
  domStats.reset();
  action();
  assert.equal(domStats.structural(), 0);
}

test('Military saved fleet positions follow their own snapshot date', t => {
  const ctx = fixture(t);
  const fleet = { fleet_id: 7, name: 'First Fleet', owner_country_id: 3, system_id: 0 };
  const dynamic = { fleets: [fleet, { ...fleet, fleet_id: 8, name: 'Unlocated Fleet', system_id: null }] };
  ctx.store.set('military', slice({ operations: [], groups: [] }));
  ctx.galaxy.ingest({
    geometry_key: 'systems', geometry: { systems: [{ id: 0, name: 'Sol', x: 0, y: 0 }], hyperlanes: [] },
    dynamic, game_date: '2200.03.01',
  });
  const page = createMilitaryPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['system', '0', 'fleets']);
  const fleetRows = page.el.querySelector('.mil-order .tab-body') || page.el.querySelectorAll('.tab-body')[0];
  const details = page.el.querySelector('.mil-inspector');
  assert.match(fleetRows.textContent, /2200\.03\.01/);
  assert.match(details.textContent, /2200\.03\.01/);
  assert.doesNotMatch(details.textContent, /Unlocated Fleet/);
  ctx.store.set('status', slice({ session: { game_date: '2200.07.01' } }));
  assert.doesNotMatch(page.el.textContent, /2200\.07\.01/);
  ctx.galaxy.ingest({ geometry_key: 'systems', dynamic, game_date: '2200.04.01' });
  ctx.store.set('galaxy', slice({ generation: 1 }));
  assert.match(details.textContent, /2200\.04\.01/);
  assert.doesNotMatch(page.el.textContent, /2200\.03\.01/);
  unchanged(() => ctx.store.set('galaxy', slice({ generation: 2 })));
  ctx.galaxy.ingest({ geometry_key: 'systems', dynamic, game_date: null });
  ctx.store.set('galaxy', slice({ generation: 3 }));
  assert.match(details.textContent, /mil\.location_saved_unknown_date/);
  assert.doesNotMatch(page.el.textContent, /2200\.07\.01/);
});

test('Military locates each fleet using its own movement source', t => {
  const ctx = fixture(t);
  const fleets = [
    { fleet_id: 7, name: 'Saved Fleet', system_id: 0 },
    { fleet_id: 8, name: 'Live Fleet', system_id: 0 },
    { fleet_id: 9, name: 'Convoy', system_id: 0 },
    { fleet_id: 10, name: 'Orbital Lab', ship_class: 'shipclass_research_station', system_id: 0 },
  ];
  const status = (date) => ({ operations: [], groups: [], fleets,
    runtime_observation: { saved_source: { source: 'save', game_date: '2200.02.01' } },
    fact_sources: {
      7: { movement: { source: 'save', game_date: date } },
      8: { movement: { source: 'native_runtime', game_date: '2200.07.01' } },
      9: { movement: { source: 'save', game_date: date } },
      10: { movement: { source: 'save', game_date: '2200.01.01' } },
    },
  });
  ctx.galaxy.ingest({ geometry_key: 'systems', geometry: { systems: [{ id: 0, name: 'Sol', x: 0, y: 0 }], hyperlanes: [] } });
  ctx.store.set('military', slice(status('2200.03.01')));
  const page = createMilitaryPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['system', '0', 'fleets']);
  const row = (name) => page.el.querySelectorAll('.fleet-pick').find(el => el.textContent.includes(name)).textContent;
  assert.match(row('Saved Fleet'), /2200\.03\.01/);
  assert.doesNotMatch(row('Live Fleet'), /mil\.location_saved|2200\./);
  ctx.store.set('military', slice(status('2200.04.01')));
  assert.match(row('Saved Fleet'), /2200\.04\.01/);
  const details = page.el.querySelector('.mil-inspector');
  assert.match(details.textContent, /Saved Fleet, Convoy.*2200\.04\.01.*Live Fleet/);
  assert.equal(details.textContent.match(/2200\.04\.01/g).length, 1);
  assert.match(details.textContent, /map\.stations.*Orbital Lab.*2200\.01\.01/);
  assert.doesNotMatch(details.textContent, /2200\.02\.01|2200\.07\.01/);
  unchanged(() => ctx.store.set('military', slice(status('2200.04.01'))));
});

for (const [view, create, target] of [
  ['chat', createCommandPage, '.messages'],
  ['galaxy', createGalaxyMap, ''],
  ['modules', createModulesPage, '.mod-list'],
]) {
  test(view + ' reclassifies the same error text when the endpoint becomes unavailable', async t => {
    const ctx = fixture(t);
    const message = 'ordinary offline failure';
    async function fail(status) {
      const error = normalizeError({ message, status });
      if (view === 'chat') {
        ctx.api.get = async () => ({ ok: false, error });
        ctx.conversation.start();
        await flush();
      } else {
        ctx.store.set(view, { ...slice(null), error });
      }
    }
    await fail(0);
    const page = create(ctx);
    t.after(() => page.destroy());
    const root = target ? page.el.querySelector(target) : page.el;
    assert.match(root.querySelector('.state.warn').textContent, /state\.unreachable/);
    await fail(404);
    const box = root.querySelector('.state.unavailable');
    assert.ok(box, root.textContent);
    assert.match(box.textContent, /state\.unavailable.*ordinary offline failure/);
    await fail(404);
    assert.equal(root.querySelector('.state.unavailable'), box);
  });
}

test('opening Command schedules the four transcript reads and one configuration read', async t => {
  const ctx = fixture(t);
  const reads = [];
  ctx.api.get = path => { reads.push(path); return new Promise(() => {}); };
  ctx.data = createDataService(ctx);
  const page = createCommandPage(ctx);
  t.after(() => { page.destroy(); ctx.data.stop(); });
  const list = page.el.querySelector('.messages');
  let scrollReads = 0;
  Object.defineProperty(list, 'scrollHeight', { get() { scrollReads++; return 100; } });
  ctx.data.setRoute('command');
  page.onShow([]);
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(scrollReads, 0);
  assert.equal(reads.filter(path => path.startsWith('empires/3/chat?role=')).length, 4);
  assert.equal(reads.filter(path => path === 'empires/3/config').length, 1);
});

test('Command updates each governance flag and shows stale overview data until recovery', t => {
  const ctx = fixture(t);
  const { store } = ctx;
  const ov = store.get('overview').data;
  const governance = { governed: true, autonomy_enabled: false, execution_authorized: false };
  store.set('overview', slice({ ...ov, governance }));
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  const flags = () => page.el.querySelector('.gov-summary').textContent;
  assert.match(flags(), /gov_governed.*gov_manual.*gov_no_exec/);
  for (const [key, value, expected] of [
    ['execution_authorized', true, /gov_exec/],
    ['autonomy_enabled', true, /gov_autonomy/],
    ['governed', false, /gov_not_governed/],
  ]) {
    store.set('overview', slice({ ...ov, governance: { ...store.get('overview').data.governance, [key]: value } }));
    assert.match(flags(), expected);
  }
  const latest = store.get('overview');
  store.set('overview', { ...latest, error: { kind: 'transport', message: 'refresh interrupted' } });
  assert.match(page.el.textContent, /state\.stale: refresh interrupted/);
  store.set('overview', latest);
  assert.doesNotMatch(page.el.textContent, /refresh interrupted/);
  unchanged(() => store.set('overview', structuredClone(latest)));
});

test('PlanBook moves the selected department first without a new plan poll', t => {
  const ctx = fixture(t);
  const plans = ['economy', 'military'].map(role => ({
    role, plan_id: role, status: 'active', plan: { title: role.toUpperCase(), tasks: [] },
  }));
  ctx.store.set('plans', slice({ plans, intents: [] }));
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  const titles = () => page.el.querySelectorAll('.plan-card h4').map(node => node.textContent);
  assert.deepEqual(titles(), ['ECONOMY', 'MILITARY']);
  page.onShow(['military']);
  assert.deepEqual(titles(), ['MILITARY', 'ECONOMY']);
});

test('PlanBook follows pause changes even when the automatic review is unchanged', t => {
  const ctx = fixture(t);
  ctx.store.set('plans', slice({ plans: [], intents: [] }));
  const automatic_pause = { enabled: true, waiting_for_pause: 1, planning: true };
  const pause = paused => ctx.store.set('status', slice({ session: { desktop_execution: { paused, automatic_pause } } }));
  pause(false);
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  const book = page.el.querySelector('.planbook');
  assert.match(book.textContent, /pause\.waiting_for_pause/);
  pause(true);
  assert.match(book.textContent, /pause\.planning_paused/);
  assert.doesNotMatch(book.textContent, /pause\.waiting_for_pause/);
  unchanged(() => pause(true));
});

test('PlanBook deadlines and schedule follow observation dates without a new plan poll', t => {
  const ctx = fixture(t);
  const { store } = ctx;
  store.set('plans', slice({ plans: [{ plan_id: 'p1', role: 'economy', status: 'active',
    plan: { title: 'plan', tasks: [{ node_id: 't1', title: 'Task', state: 'pending', due: '2200.02.01' }] } }],
    schedule: [{ plan_id: 'p1', node_id: 't1', role: 'economy', state: 'pending', due_date: '2200.02.01' }], intents: [] }));
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  assert.match(page.el.querySelector('.planbook').textContent, /command\.in/);
  store.set('overview', slice({ ...store.get('overview').data, observation: { game_date: '2200.03.01' } }));
  assert.match(page.el.querySelector('.planbook').textContent, /command.overdue/);
  named(page.el, 'button', 'command.tab.schedule').dispatch('click');
  store.set('overview', slice({ ...store.get('overview').data, observation: { game_date: '2200.04.01' } }));
  assert.match(page.el.querySelector('.planbook').textContent, /2200.04.01/);
  unchanged(() => store.set('overview', structuredClone(store.get('overview'))));
});

test('About reads the build and channel from the desktop IPC result', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.desktop = { app: { info: async () => ({ ok: true, data: {
    version: '0.6.0-alpha.7', channel: 'alpha', buildId: 'rc12-stellaris-4.6.2',
  } }) } };
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['about']);
  await flush();
  const panel = page.el.querySelector('.set-section');
  assert.match(panel.textContent, /set.desktop_version_value.alpha.*0\.6\.0-alpha\.7/);
  assert.match(panel.textContent, /set.desktop_build.*rc12-stellaris-4\.6\.2/);
  assert.doesNotMatch(panel.textContent, /set.acceptance_candidate/);
});

test('About labels an acceptance candidate separately from its build identifier', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.desktop = { app: { info: async () => ({ ok: true, data: {
    version: '0.6.0-alpha.7', channel: 'alpha', buildId: 'rc1-stellaris-4.6.2', acceptanceCandidate: true,
  } }) } };
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['about']);
  await flush();
  const text = page.el.querySelector('.set-section').textContent;
  assert.match(text, /rc1-stellaris-4\.6\.2/);
  assert.match(text, /set.acceptance_candidate/);
});

test('Galaxy Meeting uses embedded rooms without a delivery selector or setup step', t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  const settings = createSettingsPage(ctx);
  t.after(() => settings.destroy());
  settings.onShow(['diplomacy']);
  const panel = settings.el.querySelector('.set-section');
  assert.match(panel.textContent, /set.galaxy_meeting_desc/);
  assert.equal(panel.querySelectorAll('select').length, 0);
  const page = createDiplomacyPage(ctx);
  t.after(() => page.destroy());
  ctx.store.set('overview', slice({ diplomacy: { available: false } }));
  assert.match(page.el.textContent, /dip.off.step_empires/);
  assert.doesNotMatch(page.el.textContent, /transport/);
});

test('Diplomacy refreshes a new invitation without a selection or route change', async t => {
  const ctx = fixture(t);
  const v = { country: { country_id: 3, mxid: 'player' }, identities: [], meetings: [], drafts: [], rooms: [] };
  ctx.store.set('diplomacy', slice(v));
  const page = createDiplomacyPage(ctx);
  t.after(() => page.destroy());
  assert.match(page.el.querySelector('.dip-right').textContent, /dip.nothing_awaiting/);
  const invitation = { meeting_session_id: 'm1', chairman_mxid: 'other', topic: 'New invitation',
    meeting_status: 'requested', mode: 'formal', participants: [{ mxid: 'player' }], invitation_approvals: [] };
  ctx.store.set('diplomacy', slice({ ...v, meetings: [invitation] }));
  assert.match(page.el.querySelector('.dip-right').textContent, /New invitation/);
  unchanged(() => ctx.store.set('diplomacy', structuredClone(ctx.store.get('diplomacy'))));
  await click(page.el.querySelector('.attn-item'));
  assert.match(page.el.querySelector('.dip-right').textContent, /meeting.accept/);
  ctx.store.set('diplomacy', slice({ ...v, meetings: [invitation],
    drafts: [{ draft_id: 'd1', meeting_session_id: 'm1', title: 'Live agenda', status: 'draft' }] }));
  assert.match(page.el.querySelector('.dip-right').textContent, /Live agenda/);
});

test('playset new, rename and copy recompute validity without replacing input or action nodes', async t => {
  const ctx = fixture(t);
  ctx.store.set('playsets', slice({ playsets: [] }));
  const submits = [];
  ctx.api.post = async (path, payload) => { submits.push([path, payload]); return { ok: false, error: { message: 'fixture' } }; };
  const launch = createLaunchSettings(ctx, { block, rerender() {}, visible: () => false });
  const root = h('div', null, launch.playsets());
  const name = input(root, 'playset.new_name');
  const create = named(root, 'button', 'playset.create');
  assert.ok(create.disabled);
  unchanged(() => { name.value = '   '; name.dispatch('input'); });
  assert.ok(create.disabled);
  unchanged(() => { name.value = '  Empty set  '; name.dispatch('input'); });
  assert.equal(create, named(root, 'button', 'playset.create'));
  assert.equal(name, input(root, 'playset.new_name'));
  await click(create);
  assert.deepEqual(submits[0], ['playsets', { name: 'Empty set', mods: [], make_current: true }]);
  const playset = { playset_id: 'one', name: 'Test', revision: 1, is_current: true, entries: [],
    summary: { launchable: true, mod_count: 0, enabled_count: 0, blocking_count: 0 } };
  ctx.store.set('playsets', slice({ playsets: [playset] }));
  const editor = h('div', null, launch.playsets());
  for (const label of ['playset.rename', 'playset.copy']) {
    const field = input(editor, label);
    const action = named(editor, 'button', label);
    unchanged(() => { field.value = ' '; field.dispatch('input'); });
    assert.ok(action.disabled, label);
    unchanged(() => { field.value = 'updated'; field.dispatch('input'); });
    assert.equal(action.disabled, false, label);
  }
  ctx.store.set('playsets', slice({ playsets: [{ ...playset, revision: 7 }] }));
  await click(named(editor, 'button', 'playset.rename'));
  assert.deepEqual(submits[1], ['playsets/one/rename', { name: 'updated', expected_revision: 7 }]);
});

test('late campaign, rules and playset details do not move the launch target', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  const list = name => ({ current_playset_id: 0, playsets: [{ name, playset_id: 0,
    summary: { launchable: true, enabled_count: 0 } }] });
  ctx.store.set('playsets', slice(list('Base')));
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['launch']);
  assert.ok(!named(page.el, 'button', 'launch.action.launch'));
  await flush();
  const beforeButton = () => {
    assert.ok(named(page.el, 'button', 'launch.action.launch'));
    return page.el.textContent.split('launch.action.launch')[0];
  };
  const initial = beforeButton();
  const launch = named(page.el, 'button', 'launch.action.launch');
  assert.doesNotMatch(initial, /launch\.(playset|mode|campaign|preflight)/);
  const resume = page.el.querySelector('input');
  resume.checked = true;
  resume.dispatch('change');
  launch.dispatch('pointerdown');
  const status = { session: { campaign_binding: { state: 'bound', source: 'runtime', bound: { campaign: 'ABC' } } },
    rules_index: { stage: 'failed', error: 'fixture' } };
  ctx.store.set('status', slice(status));
  ctx.store.set('playsets', slice(list('Long name '.repeat(20))));
  assert.match(page.el.textContent, /launch.campaign.bound/);
  assert.match(page.el.textContent, /Long name/);
  assert.equal(beforeButton(), initial);
  assert.equal(named(page.el, 'button', 'launch.action.launch') === launch, true,
    'a live refresh must not detach the pressed button before pointerup');
  assert.equal(page.el.querySelector('input') === resume, true);
  assert.equal(resume.checked, true);
  launch.dispatch('pointerup');
  unchanged(() => ctx.store.set('status', slice(structuredClone(status))));
  ctx.store.set('playsets', slice({ current_playset_id: 1, playsets: [{ ...list('New').playsets[0], playset_id: 1 }] }));
  assert.notEqual(named(page.el, 'button', 'launch.action.launch') === launch, true);
});

test('settings show runtime ready and rules failure as separate states, then clear only the latter', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('launch', slice({ session_launch: { status: 'launched', runtime_ready: true, pid: 13 }, multiplayer_guard: { installed: true, write_allowed: true } }));
  ctx.store.set('playsets', slice({ playsets: [] }));
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['launch']);
  await flush();
  const status = { session: {}, rules_index: { stage: 'failed', error_code: 'content_path_outside_layer', error: 'fixture' } };
  ctx.store.set('status', slice(status));
  assert.match(page.el.textContent, /launch.runtime_ready/);
  assert.match(page.el.textContent, /rules.index.failure/);
  assert.match(page.el.textContent, /rules.index.recovery_linked/);
  unchanged(() => ctx.store.set('status', slice(structuredClone(status))));
  ctx.store.set('status', slice({ ...status, rules_index: { stage: 'ready' } }));
  assert.match(page.el.textContent, /launch.runtime_ready/);
  assert.doesNotMatch(page.el.textContent, /rules.index.failure/);
  const pending = { session: { definition_selfcheck: { state: 'pending', tables: [] } } };
  ctx.store.set('status', slice(pending));
  assert.match(page.el.textContent, /native.definitions.pending/);
  unchanged(() => ctx.store.set('status', slice(structuredClone(pending))));
  const complete = { session: { definition_selfcheck: { state: 'complete', tables: [
    { table: 'CTechnology', qualified: true }, { table: 'CBuildingType', qualified: false, reason: 'element_unreadable' },
  ] } } };
  ctx.store.set('status', slice(complete));
  assert.match(page.el.textContent, /native.definitions.complete/);
  assert.match(page.el.textContent, /native.definitions.unavailable/);
  assert.match(page.el.querySelectorAll('details').at(-1).textContent, /element_unreadable/);
  assert.doesNotMatch(page.el.textContent, /native.definitions.pending|CTechnology/);
  unchanged(() => ctx.store.set('status', slice(structuredClone(complete))));
});

test('a revoked harness remains visible on both the permission and command pages after game rebind', t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  const show = reason => ctx.store.set('status', slice({ session: {
    autonomy_revocation_reason: reason, multiplayer_guard: { installed: true, write_allowed: true },
    desktop_execution: { session_id: 'campaign', country_id: 3, paused: true, actions: [], granted_actions: [] },
  } }));
  show(null);
  const settings = createSettingsPage(ctx);
  const command = createCommandPage(ctx);
  t.after(() => { settings.destroy(); command.destroy(); });
  settings.onShow(['empires']);
  for (const page of [settings, command]) assert.doesNotMatch(page.el.textContent, /execution\.revoked/);
  for (const reason of ['host', 'join']) {
    const update = () => show(`multiplayer_${reason}_attempt`);
    update();
    for (const page of [settings, command]) assert.ok(page.el.textContent.includes(`execution.revoked.${reason}`));
    unchanged(update);
  }
});

for (const locale of ['zh-CN', 'en']) test(`explicit AI management follows acknowledgement, scope and multiplayer (${locale})`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale);
  ctx.t = ctx.i18n.t;
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3, ai_country_ids: [] }));
  const ai = { country_id: 0, name: 'Sol', state: 'released', claim_sequence: null, selected: false, operations: ['claim'] };
  const view = { scope: 'A', session_id: 'fixture', player_country_id: 3, available: true, paused: true, empires: [ai] };
  const update = () => ctx.store.set('managedEmpires', slice(structuredClone(view)));
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['empires']);
  await flush();
  const op = key => named(page.el, 'button', ctx.t('managed.op.' + key));
  const picker = () => page.el.querySelectorAll('select').find(el => el.getAttribute('aria-label') === ctx.t('managed.choose'));
  const choose = () => { picker().value = '0'; picker().dispatch('change'); };
  update();
  assert.equal(op('claim').disabled, true);
  choose();
  assert.equal(op('claim').disabled, false);
  const original = picker();
  unchanged(update);
  assert.equal(picker(), original);
  assert.equal(picker().value, '0');
  const posts = [];
  ctx.api.post = async (route, body) => {
    assert.equal(route, 'bridge/managed-empires');
    posts.push(body);
    return { ok: true, data: { state: 'active' } };
  };
  const beforeLock = op('claim');
  const prior = ctx.store.get('status').data;
  ctx.store.set('status', slice({ ...prior, session: { ...prior.session,
    autonomy_revocation_reason: 'multiplayer_host_attempt', multiplayer_guard: { write_allowed: true } } }));
  assert.ok(!picker() && !op('claim') && !op('release') && !op('pause') && !op('resume'));
  assert.ok(page.el.textContent.includes(ctx.t('execution.revoked.host')));
  await click(beforeLock);
  assert.equal(posts.length, 0);
  ctx.store.set('managedEmpires', slice({ ...view, release_only: true, empires: [
    { ...ai, state: 'active', claim_sequence: 9, operations: ['release'] }] }));
  assert.ok(op('release') && !op('pause') && !op('claim') && !picker());
  update();
  ctx.store.set('status', slice(prior));
  choose();
  const stale = op('claim');
  view.scope = 'B';
  update();
  await click(stale);
  assert.equal(posts.length, 0);
  assert.equal(op('claim').disabled, true);
  choose();
  ctx.data.refreshManaged = async () => {
    Object.assign(ai, { state: 'active', operations: ['pause', 'release'], selected: true, claim_sequence: 11 });
    update();
  };
  const button = op('claim');
  await Promise.all([click(button), click(button)]);
  assert.deepEqual(posts, [{ session_id: 'fixture', player_country_id: 3, scope: 'B',
    country_id: 0, operation: 'claim', claim_sequence: null }]);
  assert.ok(page.el.textContent.includes(ctx.t('managed.state.active')));
  assert.ok(op('pause') && op('release'));
  assert.ok(!picker());
  const meeting = (delegated, autonomy_enabled) => ctx.store.set('overview', slice({
    diplomacy: { available: true }, governance: { delegated, autonomy_enabled },
  }));
  meeting(false, false);
  assert.ok(page.el.textContent.includes(ctx.t('managed.correspondence')));
  assert.equal(named(page.el, 'a', ctx.t('managed.autonomy')).getAttribute('href'), '#/settings/session');
  assert.equal(named(page.el, 'a', ctx.t('managed.open')).getAttribute('href'), '#/diplomacy');
  meeting(true, true);
  assert.ok(!page.el.textContent.includes(ctx.t('managed.correspondence')));
  assert.ok(!named(page.el, 'a', ctx.t('managed.autonomy')));
  unchanged(() => meeting(true, true));
  const requests = [];
  ctx.api.post = async (path, body) => { requests.push([path, body]); return { ok: true, data: {} }; };
  ai.execution = { session_id: 'fixture', country_id: 0, granted_actions: [],
    actions: [{ action_type: 'start_research', role: 'economy', supported: true, granted: false }],
    automatic_pause: { supported: true, enabled: false, campaign_id: 'actor-0' } };
  update();
  const checkbox = name => page.el.querySelectorAll('input').find(el => el.getAttribute('name') === name);
  const enable = async el => {
    el.checked = true;
    await el.listeners.get('change')[0]({ target: el });
  };
  const turn = () => checkbox('managed-auto-0');
  assert.ok(turn().disabled);
  await enable(checkbox('managed-action-0-start_research'));
  ai.execution.actions[0].granted = true;
  ai.execution.granted_actions = ['start_research'];
  update();
  assert.ok(!turn().disabled);
  unchanged(update);
  const staleTurn = turn();
  await enable(staleTurn);
  assert.deepEqual(requests, [
    ['bridge/execution-grants', { session_id: 'fixture', country_id: 0, action_type: 'start_research', enabled: true }],
    ['bridge/automatic-pause', { session_id: 'fixture', country_id: 0, campaign_id: 'actor-0', enabled: true }],
  ]);
  // Revocation and unrelated polls may land between pointerdown and pointerup.
  ai.name = null;
  update();
  ai.execution.automatic_pause.external_pause = { event_popup: true, game_date: '2203.05.02' };
  update();
  assert.ok(page.el.textContent.includes(ctx.t('managed.event_pause', { date: '2203.05.02' })));
  const release = op('release');
  ai.execution.granted_actions = [];
  ai.execution.actions[0].granted = false;
  update();
  assert.equal(op('release'), release);
  assert.equal(Boolean(checkbox('managed-action-0-start_research').checked), false);
  meeting(false, false);
  ctx.store.set('health', slice({ state: 'ok' }));
  assert.equal(op('release'), release);
  assert.ok(page.el.contains(release));
  await click(release);
  assert.ok(!page.el.textContent.includes('{name}'));
  assert.ok(page.el.textContent.includes(ctx.t('game.unnamed_empire') + ' (#0) · '));
  assert.deepEqual(requests.pop(), ['bridge/managed-empires', { operation: 'release', country_id: 0,
    session_id: 'fixture', player_country_id: 3, scope: 'B', claim_sequence: 11 }]);
  const oldRelease = op('release');
  ai.claim_sequence++;
  update();
  assert.notEqual(op('release'), oldRelease);
  await click(oldRelease);
  await enable(staleTurn);
  assert.equal(requests.length, 2);
  view.paused = false;
  ai.operations = ['pause'];
  update();
  assert.ok(op('pause') && !op('release'));
  assert.ok(page.el.textContent.includes(ctx.t('managed.pause_game')));
  view.paused = true;
  Object.assign(ai, { state: 'decision_paused', operations: ['resume', 'release'] });
  update();
  const resume = op('resume');
  assert.ok(resume && !op('pause'));
  assert.ok(!named(page.el, 'a', ctx.t('managed.open')));
  ctx.store.set('status', slice({ session: { sticky_locked: true } }));
  await click(resume);
  assert.equal(posts.length, 1);
  assert.ok(page.el.textContent.includes(ctx.t('execution.grant.multiplayer_locked')));
  assert.ok(!op('resume') && !op('release') && !picker());
  assert.doesNotMatch(page.el.textContent, /managed\.(op|reason|state)\./);
});

for (const locale of ['zh-CN', 'en']) test(`military merge drafts use a live pair and report the game's survivor (${locale})`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale);
  ctx.t = ctx.i18n.t;
  const pause = paused => ctx.store.set('status', slice({ session: { desktop_execution: {
    paused, actions: [{ action_type: 'merge_fleets' }],
  } } }));
  pause(true);
  const fleet = (fleet_id, name, system_id = 0, owner_country_id = 3) => ({
    fleet_id, name, system_id, owner_country_id, movement: 'move_idle', ship_class: 'shipclass_military', ships: 10,
  });
  const update = (name, system = 0) => {
    ctx.galaxy.ingest({ geometry_key: 'g', geometry: { systems: [], hyperlanes: [] }, dynamic: { fleets: [
      fleet(0, 'Sol'), fleet(1362, name, system), fleet(10, 'Foreign', 0, 9), fleet(9, 'Far', 8),
    ] } });
    ctx.store.set('galaxy', { revision: 1 });
  };
  update('Vega');
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['military']);
  const field = key => page.el.querySelectorAll('select').find(x => x.getAttribute('aria-label') === ctx.t(key));
  const one = field('merge.first'), two = field('merge.second');
  const insert = named(page.el, 'button', ctx.t('merge.insert'));
  const area = page.el.querySelector('textarea');
  area.value = 'Plan A';
  area.dispatch('input');
  assert.ok(insert.disabled);
  one.value = '0'; one.dispatch('change');
  assert.match(two.textContent, /Vega/);
  assert.doesNotMatch(two.textContent, /Far|Foreign|Sol/);
  two.value = '1362'; two.dispatch('change');
  assert.equal(insert.disabled, false);
  pause(false); // a running game does not take the draft aid away
  assert.equal(insert.disabled, false);
  pause(true);
  assert.equal(insert.disabled, false);
  unchanged(() => update('Vega'));
  update('Vega', 9);
  assert.ok(insert.disabled);
  assert.equal(two.value, '');
  update('Polaris');
  assert.equal(field('merge.second'), two);
  assert.ok(insert.disabled);
  two.value = '1362'; two.dispatch('change');
  await click(insert);
  assert.match(area.value, /^Plan A\n.*Sol.*#0.*Polaris.*#1362/);
  assert.doesNotMatch(area.value, /目标舰队|源舰队|target fleet|source fleet/i);
  const observed = (a, b) => ({ fleets: { 0: { ships: Array(a).fill(0) }, 1362: { ships: Array(b).fill(0) } } });
  const confirm = survivor => ctx.store.set('executions', slice({ executions: [{
    request_id: 'merge', action_type: 'merge_fleets', raw_state: 'confirmed_by_save', phase: 'verified', origin: 'native',
    save_evidence: { verified: true, expected: { fleet_id: 0, other_fleet_id: 1362 }, surviving_fleet_id: survivor,
      observed: { before: observed(10, 12), after: survivor === 0 ? observed(22, 0) : observed(0, 22) } },
  }] }));
  confirm(0);
  await click(named(page.el, 'button', ctx.t('command.tab.evidence')));
  const row = () => page.el.querySelector('.exec-wrap').textContent;
  assert.match(row(), /Sol \(#0\).*Sol.*10.*22.*Polaris.*12.*0/);
  unchanged(() => confirm(0));
  confirm(1362);
  assert.match(row(), /Polaris \(#1362\).*Sol.*10.*0.*Polaris.*12.*22/);
  update('Rigel');
  assert.match(row(), /Rigel/);
  assert.doesNotMatch(row(), /Polaris|目标舰队|源舰队|target fleet|source fleet/i);
});

for (const locale of ['zh-CN', 'en']) test(`receipts distinguish queued work, progress and terminal orders (${locale})`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale);
  ctx.t = ctx.i18n.t;
  const change = (action_type, effect_stage, done = false) => ctx.store.set('executions', slice({ executions: [{
    request_id: 'task', action_type, plan_id: 'plan', raw_state: done ? 'confirmed_by_save' : 'provisional_pending_save',
    phase: done ? 'verified' : 'accepted', origin: 'native', created_at: '2026-12-11T18:00:00Z',
    save_evidence: { verified: true, effect_stage, save_date: '2261.01.05' },
  }] }));
  change('build_district', 'order_recorded');
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  await click(named(page.el, 'button', ctx.t('command.tab.evidence')));
  const row = () => page.el.querySelector('.exec-wrap').textContent;
  const has = key => row().includes(ctx.t('execution.receipt.' + key));
  for (const action of ['build_district', 'build_zone']) {
    change(action, 'order_recorded');
    assert.ok(has('queued') && has('check_completion') && !has('pending_save') && !has('confirmed_by_save'));
    unchanged(() => change(action, 'order_recorded'));
    change(action, 'construction_in_progress');
    assert.ok(has('building') && has('check_completion') && !has('queued') && !has('pending_save'));
    change(action, 'construction_completed', true);
    assert.ok(has('confirmed_by_save') && has('construction_completed') && !has('check_completion'));
  }
  change('repair_fleet', 'order_recorded', true);
  assert.ok(has('confirmed_by_save') && has('repair_order_recorded') && !has('check_completion'));
});

for (const [locale, pending, confirmed, choice] of [
  ['zh-CN', '等待下一份存档核对', '存档已确认选择', '2261.01.05 的存档记录了第 1 个选项'],
  ['en', 'Waiting for the next save', 'Choice confirmed by save', 'The save from 2261.01.05 records option 1'],
]) test(`manual event receipt follows the new save without a plan id (${locale})`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale);
  ctx.t = ctx.i18n.t;
  const update = (raw_state, phase) => ctx.store.set('executions', slice({ executions: [{
    request_id: 'manual-event', action_type: 'select_event_option', raw_state, phase,
    created_at: '2026-12-11T18:00:00Z', origin: 'native', arguments: { option_index: 0 },
    save_evidence: phase === 'verified' ? { verified: true, save_date: '2261.01.05' } : { verified: null },
  }] }));
  update('provisional_pending_save', 'accepted');
  const page = createCommandPage(ctx);
  t.after(() => page.destroy());
  await click(named(page.el, 'button', ctx.t('command.tab.evidence')));
  assert.ok(page.el.textContent.includes(pending));
  const refresh = () => update('confirmed_by_save', 'verified');
  refresh();
  assert.ok(page.el.textContent.includes(confirmed));
  assert.ok(page.el.textContent.includes(choice));
  assert.ok(!page.el.textContent.includes(pending));
  unchanged(refresh);
});

test('a permission save that times out keeps the edits and is not sent twice', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  const grant = { country_id: 3, session_id: 'new-save', granted_actions: [], actions: [
    { action_type: 'start_research', role: 'economy', supported: true, granted: false },
    { action_type: 'build_building', role: 'economy', supported: true, granted: false },
  ] };
  const calls = [];
  ctx.data.refresh = () => {};
  ctx.api.post = async (path, body, options) => {
    calls.push([path, body, options]);
    return { ok: false, error: { kind: 'transport' } };
  };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  ctx.store.set('status', slice({ session: { desktop_execution: grant } }));
  const page = createSettingsPage(ctx); t.after(() => page.destroy()); page.onShow(['empires']);
  const input = name => page.el.querySelectorAll('input').find(n => n.getAttribute('name') === name);
  const button = name => page.el.querySelectorAll('button').find(n => n.getAttribute('name') === name);
  assert.equal(button('grants-save').disabled, true);
  for (const action of ['start_research', 'build_building']) {
    const element = input(`execution-action-${action}`);
    element.checked = true;
    for (const handler of element.listeners.get('change')) await handler({ target: element });
  }
  // Two switches changed and nothing has been sent: the page is saved as a whole.
  assert.equal(calls.length, 0);
  assert.match(page.el.textContent, /grants.dirty\{"n":2\}/);
  await click(button('grants-save'));
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].slice(0, 2), ['bridge/execution-grants',
    { session_id: 'new-save', country_id: 3, grants: { actions: ['build_building', 'start_research'] } }]);
  assert.equal(calls[0][2].timeoutMs, 20000);
  assert.match(page.el.textContent, /set.grant_unconfirmed/);
  assert.notEqual(input('execution-action-start_research').getAttribute('checked'), null);
  assert.equal(button('grants-save').disabled, false);
  await click(button('grants-discard'));
  assert.equal(input('execution-action-start_research').getAttribute('checked'), null);
  assert.equal(calls.length, 1);
});

test('department, all-on and all-off switches change many permissions in one save', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  const execution = { country_id: 3, session_id: 'campaign', granted_actions: ['move_fleet'], actions: [
    { action_type: 'start_research', role: 'economy', supported: true, granted: false },
    { action_type: 'build_building', role: 'economy', supported: true, granted: false },
    { action_type: 'move_fleet', role: 'military', supported: true, granted: true },
    { action_type: 'merge_fleets', role: 'military', supported: false, granted: false },
  ] };
  const sent = [];
  ctx.data.refresh = () => {};
  ctx.api.post = async (route, body) => {
    sent.push(body.grants.actions);
    return { ok: true, data: { ...execution, granted_actions: body.grants.actions } };
  };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  ctx.store.set('status', slice({ session: { desktop_execution: execution } }));
  const page = createSettingsPage(ctx); t.after(() => page.destroy()); page.onShow(['empires']);
  const input = name => page.el.querySelectorAll('input').find(n => n.getAttribute('name') === name);
  const button = name => page.el.querySelectorAll('button').find(n => n.getAttribute('name') === name);
  const department = input('grants-department-economy');
  department.checked = true;
  for (const handler of department.listeners.get('change')) await handler({ target: department });
  await click(button('grants-save'));
  await click(button('grants-all-off'));
  await click(button('grants-save'));
  await click(button('grants-all-on'));
  await click(button('grants-save'));
  // An action this version does not support is never switched on by a bulk control.
  assert.deepEqual(sent, [['build_building', 'move_fleet', 'start_research'], [], ['build_building', 'move_fleet', 'start_research']]);
  assert.match(page.el.textContent, /grants.saved/);
});

test('event permissions are part of the same save and the irreversible one stays separate', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  ctx.data.refresh = () => {};
  const execution = {
    session_id: 'campaign', country_id: 3, actions: [], granted_actions: [],
    player_event_selection_supported: true,
    player_event_categories: [{ category: 'colony', label: 'Colony events', granted: false }],
    player_event_irreversible: { granted: false },
  };
  execution.actions.push({ action_type: 'select_event_option', role: 'diplomacy',
    capability: { qualification: 'read_only' }, granted: false });
  const show = () => ctx.store.set('status', slice({ session: { desktop_execution: structuredClone(execution) } }));
  const sent = [];
  ctx.api.post = async (route, body) => {
    sent.push([route, body]);
    execution.player_event_categories[0].granted = body.grants.event_categories.includes('colony');
    return { ok: true, data: structuredClone(execution) };
  };
  show();
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['empires']);
  const eventInput = name => page.el.querySelectorAll('input').find(element => element.getAttribute('name') === `execution-event-${name}`);
  const button = name => page.el.querySelectorAll('button').find(n => n.getAttribute('name') === name);
  assert.equal(page.el.querySelectorAll('input').some(el => el.getAttribute('name') === 'execution-action-select_event_option'), false);
  assert.equal(eventInput('colony').getAttribute('checked'), null);
  // "Turn all on" takes the categories but never the irreversible switch.
  await click(button('grants-all-on'));
  assert.notEqual(eventInput('colony').getAttribute('checked'), null);
  assert.equal(eventInput('irreversible').getAttribute('checked'), null);
  await click(button('grants-save'));
  assert.deepEqual(sent, [['bridge/execution-grants', {
    session_id: 'campaign', country_id: 3, grants: { actions: [], event_categories: ['colony'], event_irreversible: false },
  }]]);
  assert.notEqual(eventInput('colony').getAttribute('checked'), null);
  show();
  unchanged(show);
  execution.reason = 'multiplayer_locked';
  show();
  assert.equal(eventInput('irreversible').disabled, true);
  assert.equal(eventInput('colony').disabled, false);
});

test('event permissions can be drafted during verification and checked again at save', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  const execution = {
    session_id: 'fixture', country_id: 3, reason: 'campaign_identity_required',
    actions: [{ action_type: 'merge_fleets', role: 'military', supported: false, granted: false }],
    granted_actions: [], player_event_selection_supported: true,
    player_event_categories: [{ category: 'colony', label: 'Colony', granted: true }],
    player_event_irreversible: { granted: false },
  };
  const show = () => ctx.store.set('status', slice({ session: { desktop_execution: structuredClone(execution) } }));
  const sent = [];
  ctx.api.post = async (route, body) => {
    sent.push([route, body]);
    if (execution.reason) return { ok: false, error: { message: execution.reason } };
    execution.player_event_irreversible.granted = body.grants.event_irreversible;
    return { ok: true, data: structuredClone(execution) };
  };
  show();
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['empires']);
  const checkbox = () => page.el.querySelectorAll('input').find(n => n.getAttribute('name') === 'execution-event-irreversible');
  const save = () => click(page.el.querySelectorAll('button').find(n => n.getAttribute('name') === 'grants-save'));
  assert.doesNotMatch(page.el.textContent, /grants.unsupported/);
  assert.match(page.el.textContent, /grants.verify_events/);
  assert.equal(checkbox().disabled, false);
  checkbox().checked = true;
  await checkbox().listeners.get('change')[0]({ target: checkbox() });
  assert.equal(sent.length, 0);
  await save();
  assert.equal(sent[0][1].grants.event_irreversible, true);
  assert.notEqual(checkbox().getAttribute('checked'), null);
  assert.ok(page.el.querySelector('.grants-error'));
  execution.reason = null;
  show();
  assert.notEqual(checkbox().getAttribute('checked'), null);
  await save();
  assert.equal(execution.player_event_irreversible.granted, true);
  assert.match(page.el.textContent, /grants.saved/);
});

test('pause on submit saves before the first probe and follows the current campaign', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('selection', slice({ manage_player: true, player_country_id: 3 }));
  const pause = { supported: true, enabled: false, pause_on_submit: false, campaign_id: 'alpha',
    capability: { supported: false, reason: 'pause_control_status_unconfirmed' } };
  const execution = { session_id: 'fixture', country_id: 3, actions: [], automatic_pause: pause };
  const show = () => ctx.store.set('status', slice({ session: { desktop_execution: structuredClone(execution) } }));
  show();
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['empires']);
  const toggle = () => page.el.querySelectorAll('input').find(n => n.getAttribute('name') === 'pause-on-submit');
  const set = value => {
    assert.equal(toggle().disabled, false);
    toggle().checked = value;
    return toggle().listeners.get('change')[0]({ target: toggle() });
  };
  const calls = [];
  ctx.api.post = async (route, body) => {
    calls.push([route, body]);
    return { ok: true, data: { ...pause, pause_on_submit: body.pause_on_submit,
      permission_issue: 'session_control_requires_bound_session' } };
  };
  await set(true);
  assert.deepEqual(calls, [['bridge/automatic-pause', { session_id: 'fixture', country_id: 3,
    campaign_id: 'alpha', pause_on_submit: true }]]);
  assert.notEqual(toggle().getAttribute('checked'), null);
  assert.match(page.el.textContent, /pause.reason.bind/);
  show();
  assert.equal(toggle().getAttribute('checked'), null);
  pause.pause_on_submit = true;
  show();
  assert.notEqual(toggle().getAttribute('checked'), null);
  ctx.api.post = async () => ({ ok: false, error: { message: 'denied' } });
  await set(false);
  assert.match(page.el.textContent, /pause.settings.error/);
  assert.notEqual(toggle().getAttribute('checked'), null);
  let finish;
  ctx.api.post = () => new Promise(resolve => { finish = resolve; });
  const pending = set(false);
  assert.ok(toggle().disabled);
  pause.campaign_id = 'beta';
  show();
  finish({ ok: true, data: { ...pause, campaign_id: 'alpha', pause_on_submit: false } });
  await pending;
  assert.notEqual(toggle().getAttribute('checked'), null);
  pause.capability.reason = 'adapter_without_pause_control';
  show();
  assert.ok(toggle().disabled);
  assert.match(page.el.textContent, /pause.settings.adapter_unavailable/);
});

test('galaxy poll sends name-only, route-only, relationship and date changes but coalesces repeats', async t => {
  const ctx = fixture(t);
  const service = createDataService(ctx);
  t.after(() => service.stop());
  const system = { id: 1, name: 'System', x: 0, y: 0 };
  const fleet = { fleet_id: 'f1', name: 'before', owner_country_id: 3, system_id: 1, route_legs: [[1, 2]] };
  const dyn = { systems: [{ id: 1, owner_country_id: 8 }], countries: [{ country_id: 8, relation: 'neutral' }], fleets: [fleet] };
  let result = { geometry_key: 'g', geometry: { systems: [system], hyperlanes: [] }, dynamic: dyn, game_date: '2200.01.01' };
  ctx.api.get = async () => ({ ok: true, data: structuredClone(result) });
  await service.refreshGalaxy();
  const seen = [];
  ctx.store.on('galaxy', v => { if (!v.loading) seen.push(v.changes); });
  delete result.geometry;
  const changes = [
    { ...dyn, fleets: [{ ...fleet, name: 'after' }] },
    { ...dyn, fleets: [{ ...fleet, name: 'after', route_legs: [[1, 3]] }] },
    { ...dyn, fleets: [{ ...fleet, name: 'after', route_legs: [[1, 3]] }], countries: [{ country_id: 8, relation: 'at_war' }] },
  ];
  for (const dynamic of changes) { result.dynamic = dynamic; await service.refreshGalaxy(); }
  result.game_date = '2200.02.01';
  await service.refreshGalaxy();
  await service.refreshGalaxy();
  assert.equal(seen.length, 4);
  assert.ok(seen[0].fleets.has('f1'));
  assert.ok(seen[1].fleets.has('f1'));
  assert.ok(seen[2].countries);
  assert.equal(ctx.galaxy.dynamic.fleets[0].name, 'after');
});

test('overview updates the selected fleet, military link and unlocated contacts on isolated galaxy changes', async t => {
  const ctx = fixture(t);
  const service = createDataService(ctx);
  t.after(() => service.stop());
  const geometry = { systems: [{ id: 1, x: 0, y: 0, name: 'Sol' }], hyperlanes: [] };
  const fleet = { fleet_id: '7', system_id: 1, owner_country_id: 3, name: 'First', kind: 'military' };
  const contact = { country_id: 88, name: 'Old contact' };
  const response = { geometry_key: 'g', geometry, dynamic: { fleets: [fleet], systems: [], countries: [] },
    chart: { geometry, countries: [contact] } };
  ctx.api.get = async () => ({ ok: true, data: structuredClone(response) });
  await service.refreshGalaxy();
  delete response.geometry;
  delete response.chart.geometry;

  const original = globalThis.ResizeObserver;
  globalThis.ResizeObserver = class {
    constructor(resize) { this.resize = resize; }
    observe() { this.resize(); }
    disconnect() {}
  };
  t.after(() => { globalThis.ResizeObserver = original; });
  const page = createOverviewPage(ctx);
  t.after(() => page.destroy());
  const map = page.el.querySelector('.map-wrap');
  const detail = page.el.querySelector('.ov-map-detail');
  const point = { button: 0, pointerId: 1, clientX: 200, clientY: 150, target: { closest: () => null } };
  map.dispatch('pointerdown', point);
  map.dispatch('pointerup', point);
  assert.match(detail.textContent, /First.*map\.view_fleets/);
  fleet.name = 'Renamed';
  await service.refreshGalaxy();
  assert.match(detail.textContent, /Renamed.*map\.view_fleets/);
  fleet.kind = 'civilian';
  await service.refreshGalaxy();
  assert.match(detail.textContent, /Renamed/);
  assert.doesNotMatch(detail.textContent, /map\.view_fleets/);
  fleet.kind = 'military';
  fleet.stationary_installation = true;
  await service.refreshGalaxy();
  assert.match(detail.textContent, /map\.stations.*Renamed/);
  assert.doesNotMatch(detail.textContent, /map\.view_fleets/);
  fleet.stationary_installation = false;
  await service.refreshGalaxy();
  assert.match(detail.textContent, /Renamed.*map\.view_fleets/);
  assert.doesNotMatch(detail.textContent, /map\.stations/);

  await click(map.querySelectorAll('button').find(node => node.getAttribute('aria-label') === 'map.chart_toggle'));
  const contacts = page.el.querySelector('.ov-chart-contacts');
  assert.match(contacts.textContent, /Old contact/);
  contact.name = 'New contact';
  await service.refreshGalaxy();
  assert.match(contacts.textContent, /New contact/);
  const row = contacts.querySelector('li');
  await service.refreshGalaxy();
  assert.equal(contacts.querySelector('li'), row);
});

test('zoom reuses lane paths and text widths until ownership or theme changes', t => {
  const ctx = fixture(t);
  const geometry = { systems: [{ id: 1, x: 0, y: 0, name: 'Sol' }, { id: 2, x: 10, y: 10, name: 'Vega' }],
    hyperlanes: [[1, 2]] };
  const dynamic = { systems: [{ id: 1, owner_country_id: 3, owned_by_player: true, colonies: 1 }, { id: 2, owner_country_id: 3, owned_by_player: true, colonies: 1 }], fleets: [] };
  ctx.galaxy.ingest({ geometry_key: 'g1', geometry, dynamic });
  let paths = 0, widths = 0, theme;
  const frames = [];
  ctx.onTheme = fn => { theme = fn; };
  const original = ElementShim.prototype.getContext;
  const saved = { Path2D, ResizeObserver, requestAnimationFrame };
  t.after(() => { Object.assign(globalThis, saved); ElementShim.prototype.getContext = original; });
  globalThis.Path2D = class extends saved.Path2D { constructor() { super(); paths++; } };
  globalThis.ResizeObserver = class { constructor(fn) { this.observe = fn; } disconnect() {} };
  globalThis.requestAnimationFrame = fn => frames.push(fn);
  ElementShim.prototype.getContext = function () {
    return new Proxy(original.call(this), { get(target, prop) {
      return prop === 'measureText' ? () => { widths++; return { width: 8 }; } : target[prop];
    } });
  };
  const map = createGalaxyMap(ctx);
  t.after(() => map.destroy());
  const drain = () => frames.splice(0).forEach(fn => fn());
  drain();
  const before = paths;
  assert.ok(before > 0);
  assert.equal(widths, 2);
  map.el.dispatch('wheel', { deltaY: 30, clientX: 200, clientY: 150 });
  drain();
  assert.equal(paths, before);
  assert.equal(widths, 2);
  theme();
  drain();
  assert.equal(widths, 4);
  const military = createGalaxyMap(ctx, { emphasizeMilitary: true });
  t.after(() => military.destroy());
  drain();
  assert.equal(paths, before, 'a second view reuses the same territory and lanes');
  const changed = ctx.galaxy.ingest({ geometry_key: 'g1', dynamic: {
    ...dynamic, systems: [dynamic.systems[0], { id: 2, owner_country_id: 8 }],
  } });
  ctx.store.set('galaxy', { changes: changed.changes });
  drain();
  assert.equal(paths, before + 6, 'both views share the two updated territories and lanes');
});

test('a relationship-only map poll repaints the static layer while keeping its labels and elements', t => {
  const ctx = fixture(t);
  const dynamic = { systems: [{ id: 1, owner_country_id: 8 }], countries: [{ country_id: 8, relation: 'neutral' }], fleets: [] };
  ctx.galaxy.ingest({ geometry_key: 'g1', geometry: { systems: [{ id: 1, x: 0, y: 0 }], hyperlanes: [] }, dynamic });
  const saved = { frame: globalThis.requestAnimationFrame, get: ElementShim.prototype.getContext };
  let frames = [], staticClears = 0, staticCanvas;
  globalThis.requestAnimationFrame = fn => { frames.push(fn); return frames.length; };
  ElementShim.prototype.getContext = function () {
    staticCanvas ||= this;
    const real = saved.get.call(this);
    return this === staticCanvas ? new Proxy(real, { get: (target, prop) => prop === 'clearRect' ? () => { staticClears++; } : target[prop] }) : real;
  };
  const map = createGalaxyMap(ctx);
  t.after(() => { map.destroy(); globalThis.requestAnimationFrame = saved.frame; ElementShim.prototype.getContext = saved.get; });
  const drain = () => { const pending = frames; frames = []; pending.forEach(fn => fn()); };
  drain();
  const initial = staticClears;
  assert.ok(initial > 0);
  const r = ctx.galaxy.ingest({ geometry_key: 'g1', dynamic: { ...dynamic, countries: [{ country_id: 8, relation: 'at_war' }] } });
  unchanged(() => { ctx.store.set('galaxy', { changes: r.changes }); drain(); });
  assert.equal(staticClears, initial + 1);
});

test('BYOA issuing a token enables on valid input and retains a draft across a status redraw', t => {
  const ctx = fixture(t);
  const byoa = createByoaSettings(ctx, { block, visible: () => true, rerender() {} });
  const root = h('div', null, byoa.render());
  const label = root.querySelectorAll('input').find(node => node.getAttribute('type') === 'text');
  const action = named(root, 'button', 'byoa.issue');
  assert.equal(action.disabled, true);
  unchanged(() => { label.value = 'Local agent'; label.dispatch('input'); });
  assert.equal(action.disabled, false);
  const rerendered = h('div', null, byoa.render());
  assert.equal(rerendered.querySelectorAll('input').find(node => node.getAttribute('type') === 'text').value, 'Local agent');
});

test('a managed token requires the active claim and never defaults back to the player', async t => {
  const ctx = fixture(t);
  const ai = { country_id: 0, state: 'active', selected: true, name: 'Other', claim_sequence: 7,
    execution: { country_id: 0, granted_actions: [], actions: [] } };
  const publish = () => ctx.store.set('managedEmpires', slice({ available: true, player_country_id: 3,
    scope: 'campaign', session_id: 'fixture', empires: [ai] }));
  publish();
  const sends = [];
  ctx.api.request = async (path, args) => { sends.push([path, args.body]); return { ok: false, error: { message: 'fixture' } }; };
  const ui = createByoaSettings(ctx, { block, visible: () => true, rerender() {} });
  const root = () => h('div', null, ui.render());
  const picker = root().querySelector('select');
  picker.value = JSON.stringify(['campaign', 0, 7]); picker.dispatch('change');
  const form = root().querySelector('form');
  const label = form.querySelector('input');
  label.value = 'AI'; label.dispatch('input');
  const [mode, profile] = form.querySelectorAll('select').filter(el => el.disabled);
  mode.value = 'empire_governor'; profile.value = 'submit_actions';
  const submit = () => form.listeners.get('submit')[0]({ preventDefault() {} });
  submit(); await flush();
  assert.equal(sends[0][1].country_id, 0);
  assert.equal(sends[0][1].mode, 'empire_governor');
  assert.equal(sends[0][1].profile, 'submit_actions');
  ai.claim_sequence++;
  publish();
  submit(); await flush();
  assert.equal(sends.length, 1);
  assert.ok(named(root(), 'button', 'byoa.issue').disabled);
});

for (const locale of ['zh-CN', 'en']) test(`developer inspection is opt-in, read only and cleared on lock in ${locale}`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale); ctx.t = ctx.i18n.t;
  ctx.packs = { current: { themes: [], cinematics: [] } }; ctx.themeEngine = { current: null };
  const prefs = ctx.prefs.get();
  prefs.developer.enabled = false;
  ctx.prefs.get = () => prefs;
  const page = createSettingsPage(ctx); t.after(() => page.destroy());
  const read = () => named(page.el, 'button', ctx.t('dev.managed_read'));
  page.onShow(['advanced']);
  assert.ok(page.el.textContent.includes(ctx.t('dev.managed_warning')));
  assert.ok(!read());
  prefs.developer.enabled = true;
  page.onShow(['developer']);
  assert.ok(page.el.textContent.includes(ctx.t('dev.managed_warning')));
  const paths = [];
  ctx.api.get = async path => {
    paths.push(path);
    return { ok: true, data: { session_id: 'fixture', read_only: true, empires: [{
      country_id: 0, name: 'AI-0', chat: ['private-note'], plans: ['private-plan'], state: { control: 'active' },
    }] } };
  };
  await click(read());
  assert.deepEqual(paths, ['developer/empires']);
  assert.match(page.el.textContent, /private-note.*private-plan/s);
  ctx.store.set('status', slice({ session: { sticky_locked: true } }));
  assert.doesNotMatch(page.el.textContent, /private-note|private-plan/);
  assert.ok(!read());
});

test('session follows native loss and recovery without replacing its controls', async t => {
  const ctx = fixture(t);
  ctx.packs = { current: { themes: [], cinematics: [] } };
  ctx.themeEngine = { current: null };
  ctx.store.set('identity', slice({ identity: ctx.identity }));
  ctx.store.set('backend', { phase: 'ready' });
  const page = createSettingsPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['session']);
  const row = page.el.querySelector('.session-runtime');
  const button = named(page.el, 'button', 'set.connect');
  const lost = () => ctx.store.set('status', slice({ session: { reason: 'Current native authority unavailable' } }));
  lost();
  assert.equal(row.textContent, 'set.native_recovery');
  assert.equal(button, named(page.el, 'button', 'set.reconnect'));
  unchanged(lost);
  ctx.store.set('status', slice({ session: { write_allowed: true } }));
  assert.equal(row.textContent, 'set.native_confirmed');
  assert.equal(page.el.querySelector('.session-runtime'), row);
  assert.equal(button, named(page.el, 'button', 'set.connect'));
});

test('locale reload retries identity only, then exposes reconnect and resumes the verified empire', async t => {
  const ctx = fixture(t);
  document.removeEventListener ||= () => {};
  ctx.desktop = { backend: { state: async () => ({ phase: 'ready' }), logs: async () => [] } };
  let calls = 0;
  ctx.api.get = async (path, { timeoutMs }) => {
    assert.equal(path, 'identity');
    assert.equal(timeoutMs, 10000);
    if (++calls <= 2) return { ok: false, error: { kind: 'transport', message: 'timeout' } };
    return { ok: true, data: { identity: { ...ctx.identity, verified: true } } };
  };
  const resumed = runLogin(ctx, { resumeVerified: true });
  await flush();
  const terminal = document.body.querySelector('.term');
  assert.equal(calls, 2);
  assert.match(terminal.textContent, /login.identity_recovery/);
  await click(terminal.querySelectorAll('button').find(b => b.textContent.includes('login.retry_identity')));
  assert.equal((await resumed).identity.country_id, 3);
  assert.equal(calls, 3);
  terminal.remove();
});

for (const locale of ['zh-CN', 'en']) test(`campaign switch explains prior work and continues in place in ${locale}`, async t => {
  const ctx = fixture(t);
  ctx.i18n = await createAppI18n(locale); ctx.t = ctx.i18n.t;
  document.removeEventListener ||= () => {};
  ctx.desktop = { backend: { state: async () => ({ phase: 'ready' }), logs: async () => [] } };
  const file = { path: 'campaign/test.sav', empire_name: 'Synthetic' };
  const jobs = [
    { state: 'failed', error: 'WAIT FOR ACTIVE EMPIRE WORK TO FINISH BEFORE CHANGING GAME SESSIONS' },
    { state: 'failed', error: 'session_switch_timeout' },
    { state: 'running', job_id: 'last', switch_wait: { remaining_seconds: 42, active_jobs: 2 } },
  ];
  let posts = 0;
  ctx.api.post = async (route, body) => {
    if (route === 'identity/confirm') return { ok: true, data: { identity: { name: 'New campaign', country_id: body.country_id, verified: true } } };
    assert.equal(route, 'identity/inspect'); assert.equal(body.save_path, file.path);
    return { ok: true, data: { job: { job_id: 'inspection', ...jobs[posts++] } } };
  };
  ctx.api.get = async path => ({ ok: true, data: path === 'identity' ? {} : path === 'jobs/last'
    ? { state: 'completed', result: { player_candidates: [{ name: 'New campaign', country_id: 0 }] } }
    : { saves: [file], roots: [] } });
  const entered = runLogin(ctx);
  await flush();
  const terminal = document.body.querySelector('.term');
  t.after(() => terminal.remove());
  const named = name => terminal.querySelectorAll('button').find(el => el.getAttribute('name') === name);
  // The newest save is already selected; one press opens it.
  assert.ok(terminal.textContent.includes('Synthetic'));
  await click(named('open-save'));
  for (let i = 0; i < 2; i++) {
    assert.ok(terminal.textContent.includes(ctx.t('login.switch_timeout')));
    assert.ok(!terminal.textContent.includes(ctx.t('login.inspect_failed')));
    assert.doesNotMatch(terminal.textContent, /WAIT FOR ACTIVE|session_switch_timeout/);
    const retry = terminal.querySelectorAll('button').find(el => el.textContent.includes(ctx.t('login.switch_retry')));
    const pending = click(retry);
    await flush();
    if (i === 1) assert.ok(terminal.textContent.includes(ctx.t('login.switch_wait', { seconds: 42, count: 2 })));
    await pending;
  }
  // A save with one playable empire needs no extra choice.
  assert.equal((await entered).identity.name, 'New campaign');
  assert.equal(posts, 3);
});

test('login redraws a backend error only when its visible state changes', async t => {
  const ctx = fixture(t);
  let onBackend;
  ctx.desktop = { backend: {
    state: async () => ({ phase: 'error', message: 'first failure' }),
    onStateChanged(handler) { onBackend = handler; return () => {}; },
    logs: async () => [],
  } };
  const before = globalThis.setInterval;
  globalThis.setInterval = () => 0;
  try {
    runLogin(ctx);
    await flush();
    const terminal = document.body.querySelector('.term');
    assert.match(terminal.textContent, /first failure/);
    unchanged(() => onBackend({ phase: 'error', message: 'first failure' }));
    onBackend({ phase: 'error', message: 'new failure' });
    assert.match(terminal.textContent, /new failure/);
    terminal.remove();
  } finally { globalThis.setInterval = before; }
});

test('diplomatic room changes same-length messages and closes live sending without losing draft', async t => {
  const ctx = fixture(t);
  const room = { room_id: 'room-1', kind: 'private', members: ['player', 'other'] };
  const message = { room_id: room.room_id, seq: 3, sender: 'other', content: { body: 'Original' } };
  const v = { country: { country_id: 3, mxid: 'player' }, identities: [], rooms: [room], meetings: [], drafts: [],
    political_context: { messages: [message] } };
  ctx.store.set('diplomacy', slice(v));
  const page = createDiplomacyPage(ctx);
  t.after(() => page.destroy());
  page.onShow(['rooms']);
  await click(page.el.querySelector('.dip-room'));
  const area = page.el.querySelector('textarea');
  area.value = 'Player draft';
  area.dispatch('input');
  assert.equal(named(page.el, 'button', 'chat.send').disabled, false);
  const newMessage = { ...message, content: { body: 'Corrected' } };
  ctx.store.set('diplomacy', slice({ ...v, political_context: { messages: [newMessage] } }));
  assert.equal(page.el.querySelector('textarea'), area);
  assert.match(page.el.querySelector('.room-msgs').textContent, /Corrected/);
  unchanged(() => ctx.store.set('diplomacy', structuredClone(ctx.store.get('diplomacy'))));
  ctx.store.set('diplomacy', slice({ ...v, rooms: [{ ...room, closing: true }] }));
  assert.ok(named(page.el, 'button', 'chat.send').disabled);
  assert.equal(page.el.querySelector('textarea').value, 'Player draft');
});

test('import drawer updates the same button when its last playset selection changes', async t => {
  const ctx = fixture(t);
  const restoreModal = ElementShim.prototype.showModal;
  ElementShim.prototype.showModal = function () {};
  t.after(() => { ElementShim.prototype.showModal = restoreModal; });
  ctx.store.set('playsets', slice({ playsets: [] }));
  ctx.api.get = async path => ({ ok: true, data: path === 'playsets/launcher'
    ? { playsets: [{ launcher_playset_id: 'la-1', name: 'One', mod_count: 0, enabled_count: 0 }] } : { backups: [] } });
  const ui = createLaunchSettings(ctx, { block, rerender() {}, visible: () => false });
  const root = h('div', null, ui.playsets());
  await click(named(root, 'button', 'playset.import'));
  const dialog = document.body.querySelector('dialog');
  const choice = dialog.querySelector('.recip input');
  const action = named(dialog, 'button', 'playset.import_go');
  assert.equal(action.disabled, false);
  unchanged(() => { choice.checked = false; choice.dispatch('change'); });
  assert.ok(action.disabled);
  unchanged(() => { choice.checked = true; choice.dispatch('change'); });
  assert.equal(named(dialog, 'button', 'playset.import_go'), action);
  assert.equal(action.disabled, false);
  dialog.remove();
});
