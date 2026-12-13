import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, domStats, ElementShim } from './helpers/dom-shim.mjs';
import { createGalaxyCache } from '../js/logic/galaxy.js';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';

installDom();
const replaceChildren = ElementShim.prototype.replaceChildren;
ElementShim.prototype.replaceChildren = function (...nodes) {
  return replaceChildren.call(this, ...nodes.map((node) => node instanceof Node ? node : document.createTextNode(String(node))));
};
globalThis.window = { devicePixelRatio: 1 };
globalThis.ResizeObserver = class {
  constructor(cb) { this.cb = cb; }
  observe() { this.cb(); }
  disconnect() {}
};
// Track focus in this test only; the shared shim deliberately does not emulate it.
ElementShim.prototype.focus = function () { document.activeElement = this; };
const { createMilitaryPage } = await import('../js/views/military.js');

function setup() {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const listeners = new Map(), posts = [];
  const military = { operations: [], groups: [
    { group_id: 'g1', name: 'First group', role: 'ASSAULT', flagship_fleet_id: 90, member_fleet_ids: [] },
    { group_id: 'g2', name: 'Second group', role: 'FOLLOW_ON', flagship_fleet_id: 91, member_fleet_ids: [] },
  ] };
  const galaxy = createGalaxyCache();
  const geometry = { systems: [0, 1, 2, 3, 4, 5, 6, 9].map((id) => ({ id, name: `System ${id}`, x: id * 20, y: id % 2 * 30 })), hyperlanes: [[0, 1], [1, 2], [2, 3], [3, 4], [2, 5], [5, 4], [3, 6]] };
  const dynamic = { systems: [], countries: [], fleets: [10, 11, 12, 90, 91].map((id) => ({ fleet_id: id, name: `Fleet ${id}`, system_id: 1, power: id * 100, owner_country_id: 3, kind: 'military', ship_class: 'shipclass_military' })) };
  military.fleets = dynamic.fleets;
  galaxy.ingest({ geometry_key: 'T324', geometry, dynamic });
  const slices = { military: { data: military }, overview: { data: {} }, galaxy: { revision: 1 }, link: { state: 'live' } };
  let gate = { ok: true };
  const ctx = {
    i18n, t: i18n.t, identity: { country_id: 3 }, galaxy,
    sound: { play() {} }, prefs: { get: () => ({ developer: { enabled: false } }) },
    can: () => gate, data: { refresh() {} },
    api: { async post(path, payload) { posts.push({ path, payload: structuredClone(payload) }); return { ok: false, error: { message: 'T324 backend refused' } }; } },
    store: {
      get: (key) => slices[key] || {},
      on(key, fn) { if (!listeners.has(key)) listeners.set(key, new Set()); listeners.get(key).add(fn); return () => listeners.get(key).delete(fn); },
      emit(key) { for (const fn of [...listeners.get(key) || []]) fn(); },
    },
  };
  const page = createMilitaryPage(ctx);
  const inspector = () => page.el.querySelector('.mil-inspector .console-body');
  const step = (n) => inspector().querySelectorAll('.step').find((el) => el.getAttribute('data-n') === String(n));
  const button = (key, root = page.el) => {
    const el = root.querySelectorAll('button').find((b) => b.textContent === ctx.t(key) || (b.getAttribute('role') === 'tab' && b.firstChild.textContent === ctx.t(key)));
    assert.ok(el, `button ${key} exists`); return el;
  };
  const click = async (el) => { assert.ok(el); for (const fn of el.listeners.get('click') || []) await fn({ target: el, currentTarget: el, preventDefault() {} }); };
  const input = (el, value, event = 'input') => { assert.ok(el); el.value = value; el.dispatch(event); };
  const pick = (id) => {
    const point = ctx.maps.military.screenPoint(id); assert.ok(point, `map point ${id}`);
    const ev = { button: 0, pointerId: 1, clientX: point.x, clientY: point.y, target: { closest: () => null } };
    ctx.maps.military.el.dispatch('pointerdown', ev); ctx.maps.military.el.dispatch('pointerup', ev);
  };
  const start = () => click(button('mil.new_operation'));
  const finishRoute = () => { pick(1); pick(4); };
  const fill = (name = 'Current operation', power = '2300') => { input(step(1).querySelector('input'), name); input(step(6).querySelector('input'), power); };
  const quiet = () => {
    for (let i = 0; i < 4; i++) {
      slices.military.data = structuredClone({ ...military, observed_at: `tick-${i}` });
      for (const key of ['military', 'galaxy', 'overview', 'link']) ctx.store.emit(key);
    }
  };
  return { ctx, page, inspector, step, button, click, input, pick, start, finishRoute, fill, quiet, military, slices, posts, geometry, dynamic, setGate: (g) => { gate = g; } };
}

test('T324 map picks refresh actual planner start, endpoint, route, waypoints and flanks', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  await s.start();
  s.pick(1);
  assert.match(s.step(2).textContent, /System 1/, 'start tag must refresh after a real map pointer pick');
  assert.equal(s.step(3).querySelector('button').getAttribute('aria-pressed'), 'true');
  s.pick(4);
  assert.match(s.step(3).textContent, /System 4/);
  assert.match(s.step(4).textContent, /System 1.*System 2.*System 3.*System 4/);
  await s.click(s.button('mil.add_waypoint')); s.pick(5);
  assert.match(s.step(4).textContent, /System 5/);
  await s.click(s.button('mil.left')); s.pick(3);
  assert.match(s.step(5).textContent, /System 3/);
  await s.click(s.step(5).querySelector('.sys-tag button'));
  assert.equal(s.step(5).querySelector('.sys-tag'), null);
  await s.click(s.step(4).querySelector('.sys-tag button'));
  assert.match(s.step(4).textContent, /System 1.*System 2.*System 3.*System 4/);
  await s.click(s.button('mil.right')); s.pick(6); assert.match(s.step(5).textContent, /System 6/);
  await s.click(s.button('mil.flank')); s.pick(5); assert.match(s.step(5).textContent, /System 5/);
  s.pick(9); assert.ok(s.step(5).textContent.includes(s.ctx.t('mil.err.flank_not_adjacent')));
  s.pick(3); assert.ok(s.step(5).textContent.includes(s.ctx.t('mil.err.flank_on_trunk')));
});

test('T324 create posts latest typed fields, weights and selected group at click', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute();
  s.fill();
  const group = s.step(7).querySelector('select'); s.input(group, 'g2', 'change');
  s.input(s.step(6).querySelectorAll('input')[1], '1700');
  s.input(s.step(6).querySelector('details input'), '2.5', 'change');
  // A weight edit replaces the draft object; later handlers must use that new object.
  s.input(s.step(1).querySelector('input'), 'Latest name');
  s.input(s.step(6).querySelector('input'), '3100');
  const submit = s.button('mil.create_operation');
  assert.equal(submit.disabled, false, 'valid input enables submission without a blur');
  await s.click(submit);
  assert.deepEqual(s.posts, [{ path: 'military/3', payload: { operation: 'create_operation', name: 'Latest name', start_system_id: 1, endpoint_system_id: 4, attack_line: [1, 2, 3, 4], required_power: 3100, direction: 'advance', flank_required_power: 1700, weights: { 4: 2.5 }, group_id: 'g2' } }]);
  assert.match(s.inspector().textContent, /T324 backend refused/, 'keep the actual backend refusal visible');
});

test('T324 rendered valid create submits the group and fields selected after render', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.fill(); s.finishRoute();
  // A visible group rename forces a legitimate redraw even in the defective view,
  // isolating the stale-submit defect from the missing-map-redraw defect.
  s.military.groups[0].name = 'First group renamed'; s.page.onShow();
  s.input(s.step(7).querySelector('select'), 'g2', 'change');
  s.input(s.step(1).querySelector('input'), 'Clicked latest');
  s.input(s.step(6).querySelector('input'), '7300');
  await s.click(s.button('mil.create_operation'));
  assert.equal(s.posts.length, 1); assert.equal(s.posts[0].payload.group_id, 'g2');
  assert.equal(s.posts[0].payload.name, 'Clicked latest'); assert.equal(s.posts[0].payload.required_power, 7300);
  assert.match(s.inspector().textContent, /T324 backend refused/);
});

test('T324 quiet polls and onShow preserve operation node identities, focus, typed fields and group', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute(); s.fill();
  const group = s.step(7).querySelector('select'); s.input(group, 'g1', 'change');
  const name = s.step(1).querySelector('input'), power = s.step(6).querySelector('input'); name.focus();
  const body = s.inspector().firstChild; domStats.reset(); s.quiet(); s.page.onShow();
  assert.equal(domStats.structural(), 0, 'quiet refresh must not mount or remove elements after typing');
  assert.equal(s.inspector().firstChild, body); assert.equal(s.step(1).querySelector('input'), name);
  assert.equal(s.step(6).querySelector('input'), power); assert.equal(s.step(7).querySelector('select'), group);
  assert.equal(name.value, 'Current operation'); assert.equal(power.value, '2300'); assert.equal(group.value, 'g1');
  assert.equal(document.activeElement, name);
});

test('T324 latest invalid values and current live gate block posting', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute(); s.fill();
  s.input(s.step(6).querySelectorAll('input')[1], '-1');
  await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 0);
  assert.match(s.inspector().textContent, new RegExp(s.ctx.t('mil.err.flank_power').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  s.input(s.step(6).querySelectorAll('input')[1], '');
  s.setGate({ ok: false, reason: 'T324 live authority lost' }); s.ctx.store.emit('link');
  const submit = s.button('mil.create_operation'); assert.equal(submit.disabled, true);
  assert.equal(submit.title, 'T324 live authority lost'); await s.click(submit); assert.equal(s.posts.length, 0);
});

test('T324 edit selection and latest edit payload survive unchanged polls', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-edit', name: 'Original', required_power: 2000, plan: { trunk: [1, 2, 3, 4], tasks: [] } });
  s.ctx.store.emit('military'); s.page.onShow(['op-edit']); await s.click(s.button('mil.edit'));
  const submit = s.button('mil.save_changes'); assert.equal(submit.disabled, true, 'unchanged edit remains disabled');
  s.fill('Edited latest', '4100'); const name = s.step(1).querySelector('input'); domStats.reset(); s.quiet();
  assert.equal(domStats.structural(), 0); assert.equal(s.step(1).querySelector('input'), name);
  await s.click(s.button('mil.save_changes'));
  assert.deepEqual(s.posts[0].payload, { operation: 'edit_operation', operation_id: 'op-edit', name: 'Edited latest', required_power: 4100 });
  assert.match(s.inspector().textContent, /T324 backend refused/);
});

test('T324 form refresh follows names, graph, fleets, groups, and readiness changes without discarding draft', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute(); s.fill();
  s.input(s.step(7).querySelector('select'), 'g2', 'change');
  s.geometry.systems.find((x) => x.id === 4).name = 'Renamed objective';
  s.ctx.galaxy.ingest({ geometry_key: 'T324-next', geometry: s.geometry, dynamic: s.dynamic }); s.ctx.store.emit('galaxy');
  assert.match(s.step(3).textContent, /Renamed objective/); assert.equal(s.step(1).querySelector('input').value, 'Current operation');
  assert.ok(s.step(7).querySelectorAll('option').find((x) => x.value === 'g2').hasAttribute('selected'));
  s.geometry.hyperlanes = [[0, 1], [1, 2], [3, 4]];
  s.ctx.galaxy.ingest({ geometry_key: 'T324-disconnected', geometry: s.geometry, dynamic: s.dynamic }); s.ctx.store.emit('galaxy');
  assert.ok(s.step(4).textContent.includes(s.ctx.t('mil.err.no_route'))); assert.equal(s.button('mil.create_operation').disabled, true);
});

test('T324 group form refreshes role, flagship members, formation and picked anchor including system zero', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  const field = (key) => s.inspector().querySelectorAll('.field').find((el) => el.firstChild.textContent === s.ctx.t(key));
  s.input(field('mil.group_name').querySelector('input'), 'Typed group');
  await s.click(s.button('mil.role.FOLLOW_ON')); assert.equal(s.button('mil.role.FOLLOW_ON').getAttribute('aria-pressed'), 'true');
  s.input(field('mil.flagship').querySelector('select'), '10', 'change');
  assert.equal(field('mil.members').querySelectorAll('input').length, 2, 'flagship is excluded from member choices');
  const member = field('mil.members').querySelector('input'); member.checked = true; member.dispatch('change');
  await s.click(s.button('mil.formation_2')); assert.equal(s.button('mil.formation_2').getAttribute('aria-pressed'), 'true');
  await s.click(s.button('mil.pick_on_map', field('mil.anchor'))); s.pick(0);
  assert.match(field('mil.anchor').textContent, /System 0/);
  const name = field('mil.group_name').querySelector('input'); name.focus(); const body = s.inspector().firstChild;
  domStats.reset(); s.quiet(); s.page.onShow(); assert.equal(domStats.structural(), 0); assert.equal(s.inspector().firstChild, body); assert.equal(document.activeElement, name);
  await s.click(s.button('mil.create_group')); assert.equal(s.posts.length, 1);
  assert.equal(s.posts[0].payload.role, 'FOLLOW_ON'); assert.equal(s.posts[0].payload.flagship_fleet_id, 10);
  assert.deepEqual(s.posts[0].payload.member_fleet_ids, [11]); assert.equal(s.posts[0].payload.formation_level, 2);
  assert.equal(s.posts[0].payload.anchor_system_id, 0); assert.match(s.posts[0].payload.group_id, /^ag-typed-group-/);
  assert.match(s.inspector().textContent, /T324 backend refused/);
  await s.click(field('mil.anchor').querySelector('.sys-tag button'));
  assert.equal(field('mil.anchor').querySelector('.sys-tag'), null);
});

test('a changed fleet roster retains eligible choices and explains loss of the flagship', async t => {
  const s = setup(); t.after(() => s.page.destroy()); await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  s.input(s.inspector().querySelector('select'), '10', 'change');
  s.military.groups.push({ group_id: 'taken', flagship_fleet_id: 11 });
  s.ctx.store.emit('military');
  assert.ok(s.inspector().querySelector('select').querySelectorAll('option').some(o => o.hasAttribute('selected') && o.value === '10'));
  s.military.groups.at(-1).flagship_fleet_id = 10;
  s.ctx.store.emit('military');
  assert.match(s.inspector().textContent, /selected fleet or operation is no longer available/);
  await s.click(s.button('mil.create_group')); assert.equal(s.posts.length, 0);
});

test('T324 group validates fleet availability at click from current status', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  s.input(s.inspector().querySelector('select'), '10', 'change');
  s.slices.military.data = { ...s.military, groups: [...s.military.groups, { group_id: 'taken', flagship_fleet_id: 10 }] };
  // No render/event between the current status update and this click.
  await s.click(s.button('mil.create_group')); assert.equal(s.posts.length, 0);
  assert.ok(s.inspector().textContent.includes(s.ctx.t('mil.err.fleet_in_use')));
});

test('T324 group input audit: emergency reserve, operation, name, candidates and unchanged retry polls', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-attach', name: 'Attach operation', plan: { trunk: [1, 2] } }); s.ctx.store.emit('military');
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  const field = (key) => s.inspector().querySelectorAll('.field').find((el) => el.firstChild.textContent === s.ctx.t(key));
  s.input(field('mil.group_name').querySelector('input'), 'Latest reserve');
  s.input(field('mil.flagship').querySelector('select'), '12', 'change');
  s.input(field('mil.attach_operation').querySelector('select'), 'op-attach', 'change');
  const reserve = s.inspector().querySelectorAll('label.check').find((el) => el.textContent.includes(s.ctx.t('mil.emergency_reserve'))).querySelector('input');
  reserve.checked = true; reserve.dispatch('change');
  const name = field('mil.group_name').querySelector('input'); domStats.reset(); s.quiet(); assert.equal(domStats.structural(), 0); assert.equal(field('mil.group_name').querySelector('input'), name);
  s.dynamic.fleets[0].name = 'Renamed fleet'; s.dynamic.fleets[0].power = 9876;
  s.slices.military.data = structuredClone(s.military); s.ctx.store.emit('military');
  assert.match(field('mil.members').textContent, /Renamed fleet/); assert.match(field('mil.members').textContent, /9,876/);
  assert.equal(field('mil.group_name').querySelector('input').value, 'Latest reserve');
  assert.ok(field('mil.attach_operation').querySelectorAll('option').find((el) => el.value === 'op-attach').hasAttribute('selected'));
  await s.click(s.button('mil.create_group'));
  assert.equal(s.posts[0].payload.allow_emergency_reserve, true); assert.equal(s.posts[0].payload.operation_id, 'op-attach'); assert.equal(s.posts[0].payload.flagship_fleet_id, 12);
  assert.match(s.inspector().textContent, /T324 backend refused/);
  domStats.reset(); s.quiet(); assert.equal(domStats.structural(), 0, 'generated group ID and refusal must not trigger remount on retry polls');
});

test('T324 overview display fallback refreshes without inventing group candidates or discarding typed fields', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.ctx.galaxy.ingest({ geometry_key: 'T324', dynamic: null });
  s.military.fleets = null;
  s.slices.overview.data = { military: { fleets: [{ fleet_id: 41, name: 'Fallback fleet', power: 1000, system_id: 1, ship_class: 'shipclass_military' }] } };
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  s.input(s.inspector().querySelector('input'), 'Fallback group');
  s.slices.overview.data.military.fleets.push({ fleet_id: 42, name: 'New fallback fleet', power: 2000, system_id: 2, ship_class: 'shipclass_military' }); s.ctx.store.emit('overview');
  assert.match(s.inspector().textContent, /New fallback fleet/); assert.equal(s.inspector().querySelector('select'), null, 'display fallback cannot establish current group eligibility'); assert.equal(s.inspector().querySelector('input').value, 'Fallback group');
});

test('T324 cancel clears map picking and disposes form link listeners', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start();
  assert.equal(s.page.el.querySelector('.mil-pickbar').hidden, false);
  await s.click(s.button('common.cancel'));
  assert.equal(s.page.el.querySelector('.mil-pickbar').hidden, true); assert.equal(s.ctx.maps.military.el.classList.contains('pick'), false);
  assert.doesNotThrow(() => s.ctx.store.emit('link'), 'detached action must not inspect a cleared draft');
});

test('T324 invalid current name, power, graph and deleted edit operation never post', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute(); s.fill();
  s.input(s.step(1).querySelector('input'), ''); await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 0);
  s.fill(); s.input(s.step(6).querySelector('input'), '0'); await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 0);
  await s.click(s.button('common.cancel'));
  s.military.operations.push({ operation_id: 'op-gone', name: 'Existing', required_power: 500, plan: { trunk: [1, 2] } }); s.ctx.store.emit('military'); s.page.onShow(['op-gone']); await s.click(s.button('mil.edit'));
  s.input(s.step(1).querySelector('input'), 'Changed'); s.slices.military.data = { operations: [], groups: [] };
  await s.click(s.button('mil.save_changes')); assert.equal(s.posts.length, 0, 'a removed edit target cannot become a create');
  s.ctx.store.emit('military'); assert.ok(s.button('mil.save_changes').disabled, 'deleted edit retains its edit identity');
});

test('T324 system entry picks the complementary endpoint and explicit navigation clears the draft', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.page.onShow(['system', '1']); await s.click(s.button('mil.start_here'));
  assert.match(s.step(2).textContent, /System 1/); assert.equal(s.step(3).querySelector('button').getAttribute('aria-pressed'), 'true');
  s.pick(4); assert.match(s.step(3).textContent, /System 4/);
  s.page.onShow(['system', '2']); assert.equal(s.ctx.maps.military.el.classList.contains('pick'), false);
  await s.click(s.button('mil.target_here')); assert.match(s.step(3).textContent, /System 2/);
  s.pick(0); assert.match(s.step(2).textContent, /System 0/); assert.match(s.step(3).textContent, /System 2/);
});

test('T324 whole UI: category evidence excludes installations and category-less power from group choices', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  Object.assign(s.dynamic.fleets[0], { ship_class: 'shipclass_military', can_move: null });
  Object.assign(s.dynamic.fleets[1], { ship_class: 'shipclass_starbase', mobile: false, power: 999999 });
  Object.assign(s.dynamic.fleets[2], { ship_class: null, power: 999999 });
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  const options = s.inspector().querySelectorAll('option').map((el) => el.value);
  assert.ok(options.includes('10'), 'observed combat with unknown callability can be planned');
  assert.ok(!options.includes('11'), 'starbase is not a combat-group candidate');
  assert.ok(!options.includes('12'), 'power/kind cannot establish missing category');
  assert.ok(s.inspector().textContent.includes(s.ctx.t('common.unknown')));
  s.input(s.inspector().querySelector('select'), '11', 'change');
  await s.click(s.button('mil.create_group')); assert.equal(s.posts.length, 0);
});

test('T324 whole UI: operation UNKNOWN eligibility is visible without developer mode', (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-unknown', name: 'Unknown capability', plan: { trunk: [1, 2], fleet_eligibility: { 10: { status: 'UNKNOWN', planning_allowed: true, reasons: ['move_callability_unknown'] } } } });
  s.ctx.store.emit('military'); s.page.onShow(['op-unknown']);
  assert.ok(s.inspector().textContent.includes(s.ctx.t('common.unknown')));
  assert.ok(s.inspector().textContent.includes(s.ctx.t('mil.planning_only')));
  assert.match(s.inspector().textContent, /move_callability_unknown/);
});

test('T324 whole UI: observing planning uses platform permission independently of live permission', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.slices.link.state = 'observing';
  s.ctx.can = (kind) => kind === 'platform' ? { ok: true } : { ok: false, reason: 'No Native connection' }; s.ctx.store.emit('link');
  assert.equal(s.button('mil.new_operation').disabled, false); await s.start(); s.finishRoute(); s.fill();
  assert.equal(s.button('mil.create_operation').disabled, false); await s.click(s.button('mil.create_operation'));
  assert.equal(s.posts.length, 1); assert.match(s.inspector().textContent, /T324 backend refused/);
});

test('T324 whole UI: command-only progress updates refresh order ladder', (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-progress', name: 'Progress', plan: { trunk: [1, 2] }, commands: [{ state: 'DESIRED', fleet_id: 10, destination_system_id: 2 }] }); s.ctx.store.emit('military');
  const order = s.page.el.querySelector('.mil-order');
  assert.equal(order.querySelector('.t-accepted b').textContent, '0');
  s.military.operations[0].commands[0].state = 'ACCEPTED'; s.ctx.store.emit('military');
  assert.equal(order.querySelector('.t-accepted b').textContent, '1');
});

test('T324 whole UI: quiet bookkeeping ticks do not rebuild or erase release reason', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-release', name: 'Release', plan: { trunk: [1, 2] }, progress: { updated_at: 'before' } }); s.ctx.store.emit('military'); s.page.onShow(['op-release']);
  const input = s.inspector().querySelector('input'); s.input(input, 'My latest reason'); input.focus(); domStats.reset();
  s.military.operations[0].progress.updated_at = 'after'; s.ctx.store.emit('military');
  assert.equal(domStats.structural(), 0); assert.equal(s.inspector().querySelector('input'), input);
  assert.equal(s.inspector().querySelector('input').value, 'My latest reason');
});

test('T324 whole UI: group inspector shows anchor system zero', (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.military.groups[0].anchor_system_id = 0;
  s.ctx.store.emit('military'); s.page.onShow();
  const tab = s.button('mil.tab.groups'); tab.dispatch('click');
  const card = s.page.el.querySelector('.mil-order .op-card'); card.dispatch('click');
  assert.match(s.inspector().textContent, /System 0/);
});

test('T324 whole UI: late successful create cannot clear a replacement draft', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  const originalTimeout = globalThis.setTimeout, originalClear = globalThis.clearTimeout;
  const timers = []; globalThis.setTimeout = (fn, delay) => { timers.push({ fn, delay }); return timers.length; }; globalThis.clearTimeout = () => {};
  t.after(() => { globalThis.setTimeout = originalTimeout; globalThis.clearTimeout = originalClear; });
  let finish;
  s.ctx.api.post = () => new Promise((resolve) => { finish = resolve; });
  await s.start(); s.finishRoute(); s.fill(); const request = s.click(s.button('mil.create_operation'));
  await s.click(s.button('common.cancel')); await s.start(); s.fill('Replacement draft');
  finish({ ok: true, data: { operation_id: 'old-operation' } }); await request;
  for (const timer of timers.filter((x) => x.delay === 1400)) timer.fn();
  assert.equal(s.step(1).querySelector('input').value, 'Replacement draft');
});

test('T324 whole UI: in-flight form remains blocked through a real data poll', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); let finish; let calls = 0;
  s.ctx.api.post = () => { calls++; return new Promise((resolve) => { finish = resolve; }); };
  await s.start(); s.finishRoute(); s.fill(); const pending = s.click(s.button('mil.create_operation'));
  s.military.groups[0].name = 'Refreshed candidate'; s.ctx.store.emit('military');
  const next = s.button('mil.create_operation'); const stillBlocked = next.disabled;
  finish({ ok: false, error: { message: 'T324 actual failure' } }); await pending;
  assert.equal(stillBlocked, true, 'a remount must not enable a duplicate submission'); assert.equal(calls, 1);
  assert.match(s.inspector().textContent, /T324 actual failure/, 'current remounted form must retain actual response error');
});

test('T324 whole UI: operation release task confirms then posts the latest persisted reason', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-release', name: 'Release', plan: { trunk: [1, 2] } }); s.ctx.store.emit('military'); s.page.onShow(['op-release']);
  s.input(s.inspector().querySelector('input'), 'Before poll');
  s.military.operations[0].status = 'IDLE'; s.ctx.store.emit('military'); assert.equal(s.inspector().querySelector('input').value, 'Before poll');
  const button = s.button('mil.release_task'); await s.click(button); assert.equal(s.posts.length, 0);
  s.input(s.inspector().querySelector('input'), '  Current reason  '); await s.click(button);
  assert.deepEqual(s.posts[0].payload, { operation: 'release_task', operation_id: 'op-release', reason: 'Current reason' }); assert.match(s.inspector().textContent, /T324 backend refused/);
});

test('T324 whole UI: group release control rejects empty reason and preserves target after polling', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.click(s.button('mil.tab.groups')); await s.click(s.page.el.querySelector('.mil-order .op-card'));
  const button = s.button('mil.release_control'); await s.click(button); await s.click(button); assert.equal(s.posts.length, 0); assert.ok(s.inspector().textContent.includes(s.ctx.t('mil.err.reason')));
  s.input(s.inspector().querySelector('input'), 'Group reason'); s.quiet();
  await s.click(button); await s.click(button);
  assert.deepEqual(s.posts[0].payload, { operation: 'release_control', group_id: 'g1', reason: 'Group reason' });
  assert.match(s.inspector().textContent, /T324 backend refused/);
});

test('T324 whole UI: fleet tabs, system filtering and map selection preserve polling state', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.page.onShow(['system', '1', 'fleets']);
  assert.equal(s.page.el.querySelectorAll('.fleet-pick').length, 5); await s.click(s.page.el.querySelector('.fleet-pick'));
  const row = s.page.el.querySelector('.fleet-pick'); domStats.reset(); s.ctx.store.emit('military'); s.ctx.store.emit('galaxy'); assert.equal(domStats.structural(), 0); assert.equal(s.page.el.querySelector('.fleet-pick'), row);
  s.page.onShow(['system', '2', 'fleets']); assert.equal(s.page.el.querySelectorAll('.fleet-pick').length, 0);
  s.pick(3); assert.match(s.inspector().textContent, /System 3/);
  await s.click(s.button('mil.tab.operations')); assert.ok(s.button('mil.new_operation'));
});

test('T324 whole UI: a selected group cannot silently become unavailable or a facility group', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.start(); s.finishRoute(); s.fill(); s.input(s.step(7).querySelector('select'), 'g1', 'change');
  assert.ok(s.step(7).textContent.includes(s.ctx.t('common.unknown'))); assert.ok(s.step(7).textContent.includes(s.ctx.t('mil.planning_only')));
  s.military.groups[0].operation_id = 'another-operation'; s.ctx.store.emit('military');
  assert.ok(s.step(7).querySelectorAll('option').find((el) => el.hasAttribute('selected')).textContent.includes('g1'));
  assert.equal(s.step(7).querySelectorAll('option').some((el) => el.value === 'g1'), false);
  await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 0);
  s.military.groups[0].operation_id = null; s.dynamic.fleets.find((f) => f.fleet_id === 90).ship_class = 'shipclass_starbase'; s.ctx.store.emit('galaxy');
  await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 0);
});

test('T324 whole UI: successful create, edit and group submissions finish at the current selected record', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  const originalTimeout = globalThis.setTimeout, originalClear = globalThis.clearTimeout;
  const timers = []; globalThis.setTimeout = (fn, delay) => { timers.push({ fn, delay }); return timers.length; }; globalThis.clearTimeout = () => {};
  t.after(() => { globalThis.setTimeout = originalTimeout; globalThis.clearTimeout = originalClear; });
  const complete = () => { const timer = timers.findLast((timer) => timer.delay === 1400); assert.ok(timer); timer.fn(); };
  s.ctx.api.post = async (path, payload) => {
    s.posts.push({ path, payload: structuredClone(payload) });
    if (payload.operation === 'create_operation') { s.military.operations.push({ operation_id: 'created', name: payload.name, required_power: payload.required_power, plan: { trunk: payload.attack_line } }); return { ok: true, data: { operation_id: 'created' } }; }
    if (payload.operation === 'edit_operation') { Object.assign(s.military.operations[0], { name: payload.name }); return { ok: true, data: {} }; }
    s.military.groups.push({ ...payload, name: 'Created group' }); return { ok: true, data: {} };
  };
  await s.start(); s.finishRoute(); s.fill('Created operation'); await s.click(s.button('mil.create_operation')); complete();
  assert.match(s.inspector().textContent, /Created operation/); assert.ok(s.button('mil.edit'));
  await s.click(s.button('mil.edit')); assert.equal(s.step(2).querySelector('button'), null, 'backend edit contract fixes the original start');
  s.fill('Edited operation'); await s.click(s.button('mil.save_changes')); complete(); assert.match(s.inspector().textContent, /Edited operation/);
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group')); s.input(s.inspector().querySelector('select'), '10', 'change');
  await s.click(s.button('mil.create_group')); complete();
  assert.match(s.inspector().textContent, /Created group/); assert.equal(s.ctx.maps.military.el.classList.contains('pick'), false);
  assert.deepEqual(s.posts.map((post) => post.payload.operation), ['create_operation', 'edit_operation', 'create_group']);
});

test('T324 whole UI: an explicitly empty current API never resurrects old overview fleets', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.slices.overview.data = { military: { fleets: [{ fleet_id: 10, name: 'Old fleet', ship_class: 'shipclass_military', power: 1000 }] } };
  s.ctx.galaxy.ingest({ geometry_key: 'T324', dynamic: { ...s.dynamic, fleets: [] } }); s.ctx.store.emit('galaxy');
  s.military.fleets = [];
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  assert.equal(s.inspector().querySelector('select'), null, 'current zero is evidence, not an unavailable map');
});

test('T324 whole UI: equal control counts still refresh individual spearhead state and real stale errors', (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.operations.push({ operation_id: 'op-control', name: 'Control', plan: { trunk: [1, 2] }, progress: { controlled_systems: [1] } }); s.ctx.store.emit('military'); s.page.onShow(['op-control']);
  assert.match(s.inspector().querySelector('.mil-sec .sys-tag').className, /st-controlled/);
  s.military.operations[0].progress.controlled_systems = [2]; s.ctx.store.emit('military');
  assert.match(s.inspector().querySelector('.mil-sec .sys-tag').className, /st-planned/);
  s.slices.military.error = { message: 'T324 poll failed' }; s.ctx.store.emit('military');
  assert.match(s.page.el.querySelector('.mil-order').textContent, /T324 poll failed/);
});

function fleetState(fleet_id, patch = {}) {
  return { fleet_id, name: `Current fleet ${fleet_id}`, system_id: 1, power: 1200,
    ship_class: 'shipclass_military', can_move: null, can_attack: null, mobile: true, valid_for_combat: true,
    stationary_installation: false, availability_reasons: ['move_callability_unknown'],
    combat_group_eligibility: { status: 'UNKNOWN', planning_allowed: true, reasons: ['move_callability_unknown'] }, ...patch };
}

test('T324.8 public authorized FleetState list supplies choices and independent UNKNOWN callability', async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.fleets = [fleetState(800), fleetState(801, { ship_class: 'shipclass_starbase', mobile: false, stationary_installation: true, combat_group_eligibility: { status: 'INELIGIBLE', planning_allowed: false, reasons: ['stationary_installation'] } }),
    fleetState(802, { ship_class: null, power: 999999, combat_group_eligibility: { status: 'UNKNOWN', planning_allowed: false, reasons: ['ship_class_not_observed'] } })];
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  assert.deepEqual(s.inspector().querySelectorAll('option').map((el) => el.value), ['', '800']);
  assert.match(s.inspector().textContent, /Current fleet 800/); assert.match(s.inspector().textContent, /move_callability_unknown/);
  assert.match(s.inspector().textContent, /MoveUnknownAttackUnknown/);
  assert.equal(s.inspector().textContent.includes('Fleet 10'), false, 'map display cannot override authorized current roster');
  s.input(s.inspector().querySelector('select'), '800', 'change');
  const name = s.inspector().querySelector('input'); s.input(name, 'Current group'); name.focus(); domStats.reset(); s.quiet();
  assert.equal(domStats.structural(), 0); assert.equal(s.inspector().querySelector('input'), name); assert.equal(document.activeElement, name);
  await s.click(s.button('mil.create_group')); assert.equal(s.posts[0].payload.flagship_fleet_id, 800);
  assert.equal(s.posts[0].payload.allow_emergency_reserve, false, 'normal selected flagship planning does not force emergency');
});

test('T324.8 current empty differs from unavailable and display metadata cannot create permission', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.military.fleets = [];
  await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  assert.equal(s.inspector().querySelector('select'), null); assert.equal(s.inspector().textContent.includes('Fleet 10'), false);
  s.input(s.inspector().querySelector('input'), 'Preserved name');
  Object.assign(s.dynamic.fleets[0], { can_move: true, can_attack: true, combat_group_eligibility: { status: 'ELIGIBLE', planning_allowed: true, reasons: [] } });
  s.military.fleets = null; s.ctx.store.emit('military');
  assert.match(s.inspector().textContent, /Fleet 10/); assert.match(s.inspector().textContent, /current_military_world_unavailable/);
  assert.match(s.inspector().textContent, /MoveUnknownAttackUnknown/); assert.equal(s.inspector().querySelector('select'), null);
  assert.equal(s.inspector().querySelector('input').value, 'Preserved name');
  s.military.fleets = [fleetState(800)]; s.ctx.store.emit('military');
  assert.ok(s.inspector().querySelectorAll('option').some((el) => el.value === '800'));
  assert.equal(s.inspector().querySelector('input').value, 'Preserved name');
});

test('T324.8 group anchor and segmented buttons have native grouping instead of accidental label controls', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); await s.click(s.button('mil.tab.groups')); await s.click(s.button('mil.new_group'));
  const field = (key) => s.inspector().querySelectorAll('.field').find((el) => el.firstChild.textContent === s.ctx.t(key));
  for (const key of ['mil.role_label', 'mil.formation', 'mil.anchor']) {
    const container = field(key); assert.notEqual(container.tagName.toLowerCase(), 'label');
    for (const button of container.querySelectorAll('button')) {
      for (let node = button.parentNode; node; node = node.parentNode) assert.notEqual(node.tagName?.toLowerCase(), 'label', 'button name must not come from a wrapping label');
    }
  }
  assert.equal(field('mil.anchor').getAttribute('role'), 'group'); assert.equal(field('mil.anchor').getAttribute('aria-label'), s.ctx.t('mil.anchor'));
  await s.click(s.button('mil.role.FOLLOW_ON')); await s.click(s.button('mil.role.ASSAULT')); assert.equal(s.button('mil.role.ASSAULT').getAttribute('aria-pressed'), 'true');
  await s.click(s.button('mil.formation_2')); await s.click(s.button('mil.formation_1')); assert.equal(s.button('mil.formation_1').getAttribute('aria-pressed'), 'true');
  await s.click(s.button('mil.pick_on_map', field('mil.anchor'))); s.pick(0); assert.match(field('mil.anchor').textContent, /System 0/);
  const name = s.inspector().querySelector('input'); s.input(name, 'Anchor stable'); domStats.reset(); s.quiet(); assert.equal(domStats.structural(), 0); assert.equal(s.inspector().querySelector('input'), name);
});

for (const transition of ['removed', 'attached', 'ineligible']) test(`T324.8 previously valid g2 becomes ${transition}: no stale or automatic POST`, async (t) => {
  const s = setup(); t.after(() => s.page.destroy());
  s.military.fleets = [fleetState(90), fleetState(91)]; await s.start(); s.finishRoute(); s.fill(); s.input(s.step(7).querySelector('select'), 'g2', 'change');
  assert.equal(s.button('mil.create_operation').disabled, false, 'selection must be valid before the poll invalidates it');
  if (transition === 'removed') s.military.groups = s.military.groups.filter((g) => g.group_id !== 'g2');
  if (transition === 'attached') s.military.groups[1].operation_id = 'another-operation';
  if (transition === 'ineligible') Object.assign(s.military.fleets[1], { can_move: false, combat_group_eligibility: { status: 'INELIGIBLE', planning_allowed: false, reasons: ['move_not_callable'] } });
  s.ctx.store.emit('military'); assert.equal(s.step(7).querySelectorAll('option').some((el) => el.value === 'g2'), false);
  const invalid = s.step(7).querySelectorAll('option').find((el) => el.hasAttribute('selected'));
  assert.match(invalid.textContent, /g2/); assert.equal(invalid.disabled, true);
  await s.click(s.button('mil.create_operation')); assert.deepEqual(s.posts, [], 'do not silently submit auto allocation either');
  s.input(s.step(7).querySelector('select'), '', 'change'); await s.click(s.button('mil.create_operation'));
  assert.equal(s.posts.length, 1); assert.equal(s.posts[0].payload.group_id, undefined, 'auto allocation needs the explicit new user choice');
});

test('T324.8 record gates follow actual read_only planning semantics while Native absence alone allows planning', async (t) => {
  const s = setup(); t.after(() => s.page.destroy()); s.slices.link.state = 'observing';
  s.ctx.can = (kind) => kind === 'platform' ? { ok: true } : { ok: false, reason: 'Read-only planning blocks military records' };
  s.ctx.store.emit('link'); await s.start(); s.finishRoute(); s.fill(); assert.equal(s.button('mil.create_operation').disabled, false);
  s.slices.status = { data: { session: { planning_mode: { mode: 'read_only_planning' } } } }; s.ctx.store.emit('status');
  assert.equal(s.button('mil.create_operation').disabled, true); await s.click(s.button('mil.create_operation')); assert.deepEqual(s.posts, []);
  s.slices.status = { data: { session: {} } }; s.ctx.store.emit('status'); assert.equal(s.button('mil.create_operation').disabled, false);
  await s.click(s.button('mil.create_operation')); assert.equal(s.posts.length, 1); assert.match(s.inspector().textContent, /T324 backend refused/);
});
