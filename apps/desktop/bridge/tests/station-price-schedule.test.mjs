import test from 'node:test';
import assert from 'node:assert/strict';
import { createAppI18n } from '../js/locales/index.js';
import { setFormatLocale } from '../js/core/format.js';
import { createStore } from '../js/core/store.js';
import { createConversation } from '../js/logic/conversation.js';
import { quoteCostRows } from '../js/logic/execution.js';
import { createCommandPage } from '../js/views/command.js';
import { domStats, installDom } from './helpers/dom-shim.mjs';

installDom();
globalThis.window = { addEventListener() {}, removeEventListener() {} };
globalThis.history = { replaceState() {} };

const slice = data => ({ data, error: null, loading: false, at: 1 });
const stationPrice = count => ({
  price_status: 'current_engine_total',
  price: { minerals: 100 * count },
  price_schedule: {
    unit: { minerals: 100 }, due_now: { minerals: 100 },
    due_on_start: count > 1 ? { minerals: 100 * (count - 1) } : {},
    order_count: count, queued_count: count - 1,
  },
});
const priceText = root => root.querySelectorAll('div')
  .filter(el => el.getAttribute('class') === 'dim').map(el => el.textContent);

async function commandFixture(t, locale, source, action = 'build_mining_station') {
  const i18n = await createAppI18n(locale);
  setFormatLocale(locale);
  const query = {
    plan_id: 'station-plan', action_type: action, status: 'native_valid',
    instances: [{ parameters: { fleet_id: 2, system_id: 24 }, parameter_sources: source }],
  };
  const result = { game_date: '2200.01.02', query_results: [query] };
  const job = { job_id: 'station-query', role: 'economy', state: 'completed', result };
  const store = createStore(Object.fromEntries(
    ['overview', 'status', 'selection', 'health', 'plans', 'executions']
      .map(key => [key, slice(null)])));
  store.set('overview', slice({ departments: [], observation: { game_date: '2200.01.02' } }));
  store.set('status', slice({ session: {}, jobs: [job] }));
  store.set('link', { state: 'live', reasons: [] });
  store.set('plans', slice({
    plans: [{ plan_id: 'station-plan', role: 'economy', status: 'active',
      plan: { title: 'Station plan', tasks: [] } }], intents: [],
  }));
  const receipt = { request_id: 'station-order', action_type: action,
    origin: 'native', raw_state: 'confirmed_by_save', created_at: '2026-12-11T18:00:00Z',
    validated_price: source, receipt: {} };
  store.set('executions', slice({ executions: [receipt] }));
  const api = { get: async () => ({ ok: true, data: {} }),
    post: async () => assert.fail('price display must not submit an action') };
  const conversation = createConversation({ api, countryId: 3 });
  const prefs = { drawer: { role: 'economy' }, command: { role: 'economy' } };
  const ctx = { i18n, t: i18n.t, plural: i18n.plural, store, api, conversation,
    identity: { country_id: 3, session_id: 'station-fixture' },
    can: () => ({ ok: true }), prefs: { get: () => prefs, set() {} },
    sound: { play() {} }, data: { refresh() {} }, navigate() {}, flash() {} };
  const page = createCommandPage(ctx);
  t.after(() => { page.destroy(); conversation.dispose(); setFormatLocale('en'); });
  await conversation.trackJob(job);
  const evidenceTab = () => page.el.querySelectorAll('button')
    .find(el => el.textContent === i18n.t('command.tab.evidence')).dispatch('click');
  const openReceipt = () => page.el.querySelector('.exec-row').dispatch('click');
  return { page, store, receipt, evidenceTab, openReceipt };
}

for (const [locale, refund, unknown, empty] of [
  ['zh-CN', '返还：1,000 矿物', '返还：未知', '返还：无'],
  ['en', 'Refund: 1,000 Minerals', 'Refund: Unknown', 'Refund: None'],
]) {
  test(`${locale}: cancelling shows upfront cost and refund independently`, async t => {
    const source = { price_status: 'current_engine', price: {}, refund_status: 'current_engine', refund: { minerals: 1000 } };
    const { page, store, receipt, evidenceTab, openReceipt } = await commandFixture(t, locale, source, 'cancel_construction');
    const lines = priceText(page.el.querySelector('.job-card'));
    assert.equal(lines.length, 2);
    assert.match(lines[0], /无花费|No cost/);
    assert.equal(lines[1], refund);
    evidenceTab();
    openReceipt();
    assert.deepEqual(priceText(page.el.querySelector('.exec-detail')), lines);
    for (const [value, status, expected] of [[null, 'unknown', unknown], [{}, 'current_engine', empty]]) {
      store.set('executions', slice({ executions: [{ ...receipt,
        validated_price: { ...source, refund: value, refund_status: status } }] }));
      assert.deepEqual(priceText(page.el.querySelector('.exec-detail')), [lines[0], expected]);
    }
  });
}

for (const [locale, lines] of [
  ['zh-CN', ['预计扣除（逐舰合计）：92.5 合金', '游戏界面总价（游戏据此判断能否支付）：113.5 合金']],
  ['en', ['Expected charge (sum per ship): 92.5 Alloys', 'Total in game (used to check affordability): 113.5 Alloys']],
]) {
  test(`${locale}: fleet upgrade separates expected debit and the in-game affordability total`, async t => {
    const source = { price_basis: 'per_ship_expected_debit', price_status: 'current_engine',
      price: { alloys: 92.5 }, engine_display_price: { alloys: 113.5 }, price_differs_from_game_ui: true };
    const { page, store, receipt, evidenceTab, openReceipt } = await commandFixture(t, locale, source, 'upgrade_fleet');
    for (const sel of ['.job-card', '.plan-card']) assert.deepEqual(priceText(page.el.querySelector(sel)), lines);
    evidenceTab();
    openReceipt();
    const detail = page.el.querySelector('.exec-detail');
    assert.deepEqual(priceText(detail), lines);
    domStats.reset();
    store.set('executions', slice({ executions: [structuredClone(receipt)] }));
    assert.equal(page.el.querySelector('.exec-detail'), detail);
    assert.equal(domStats.structural(), 0);
    const same = { ...source, engine_display_price: source.price, price_differs_from_game_ui: false };
    store.set('executions', slice({ executions: [{ ...receipt, validated_price: same }] }));
    assert.deepEqual(priceText(page.el.querySelector('.exec-detail')), lines.slice(0, 1));
    assert.equal(quoteCostRows({ ...source, price_status: 'unknown' })[0].key, 'execution.cost.unknown');
  });
}

for (const [locale, expected] of [
  ['en', {
    multiple: ['Total cost: 200 Minerals', 'Per station: 100 Minerals', 'Charged now: 100 Minerals',
      'Remaining queued stations (charged when construction starts): 100 Minerals'],
    single: ['Total cost (charged now): 100 Minerals'],
    legacy: ['Cost: 200 Minerals'],
  }],
  ['zh-CN', {
    multiple: ['总价：200 矿物', '每座：100 矿物', '现在扣：100 矿物', '其余排队开工时扣：100 矿物'],
    single: ['总价（现在扣）：100 矿物'],
    legacy: ['花费：200 矿物'],
  }],
]) {
  for (const scenario of ['multiple', 'single', 'legacy']) {
    test(`${locale}: ${scenario} prices render in the job, PlanBook and expanded receipt`, async t => {
      const source = stationPrice(scenario === 'single' ? 1 : 2);
      if (scenario === 'legacy') delete source.price_schedule;
      const { page, store, receipt, evidenceTab, openReceipt } = await commandFixture(t, locale, source);
      assert.deepEqual(priceText(page.el.querySelector('.job-card')), expected[scenario]);
      assert.deepEqual(priceText(page.el.querySelector('.plan-card')), expected[scenario]);
      assert.equal(page.el.querySelector('.exec-detail'), null);
      evidenceTab();
      assert.ok(page.el.querySelector('.exec-row'));
      assert.equal(page.el.querySelector('.exec-detail'), null);
      openReceipt();
      assert.deepEqual(priceText(page.el.querySelector('.exec-detail')), expected[scenario]);
      const detail = page.el.querySelector('.exec-detail');
      domStats.reset();
      store.set('executions', slice({ executions: [structuredClone(receipt)] }));
      assert.equal(page.el.querySelector('.exec-detail'), detail);
      assert.equal(domStats.structural(), 0);
      openReceipt();
      assert.equal(page.el.querySelector('.exec-detail'), null);
      openReceipt();
      assert.deepEqual(priceText(page.el.querySelector('.exec-detail')), expected[scenario]);
      if (scenario === 'multiple') {
        const updated = structuredClone(receipt);
        updated.validated_price.price_schedule.due_now.minerals = 0;
        updated.validated_price.price_schedule.due_on_start.minerals = 200;
        store.set('executions', slice({ executions: [updated] }));
        const lines = priceText(page.el.querySelector('.exec-detail'));
        assert.deepEqual(lines.slice(0, 2), expected.multiple.slice(0, 2));
        assert.match(lines[2], /0 /);
        assert.match(lines[3], /200 /);
      }
    });
  }
}

test('three stations retain total, unit and queued aggregate amounts for every quoted resource', () => {
  const source = stationPrice(3);
  source.price = { minerals: 300, energy: 60 };
  source.price_schedule.unit.energy = 20;
  source.price_schedule.due_now.energy = 20;
  source.price_schedule.due_on_start.energy = 40;
  assert.deepEqual(quoteCostRows(source).map(row => row.entries), [
    [['minerals', 300], ['energy', 60]],
    [['minerals', 100], ['energy', 20]],
    [['minerals', 100], ['energy', 20]],
    [['minerals', 200], ['energy', 40]],
  ]);
});

test('schedules preserve monthly upkeep and do not manufacture a missing amount', () => {
  const source = { ...stationPrice(2), monthly_upkeep: { energy: 2 }, monthly_upkeep_status: 'quoted' };
  delete source.price_schedule.due_on_start;
  const rows = quoteCostRows(source);
  assert.equal(rows[0].label, 'execution.cost.total');
  assert.equal(rows[3].key, 'execution.cost.unknown');
  assert.deepEqual(rows[4], { label: 'execution.cost.monthly', key: null, entries: [['energy', 2]] });
  assert.deepEqual(quoteCostRows({ price_status: 'current_engine', price: { minerals: 100 } }),
    [{ label: 'execution.cost.label', key: null, entries: [['minerals', 100]] }]);
  assert.deepEqual(quoteCostRows({ price_status: 'unknown', price: null }),
    [{ label: 'execution.cost.label', key: 'execution.cost.unknown', entries: [] }]);
  assert.deepEqual(quoteCostRows({ price_status: 'engine_no_cost', price: {} }),
    [{ label: 'execution.cost.label', key: 'execution.cost.none', entries: [] }]);
  assert.deepEqual(quoteCostRows({ price_status: 'not_quoted' }), []);
  assert.deepEqual(quoteCostRows(null), []);
});

for (const locale of ['zh-CN', 'en']) test(locale + ' · dated observations without a plan or write', async t => {
  const { page, store, evidenceTab } = await commandFixture(t, locale, {});
  const zh = locale === 'zh-CN';
  const rows = [
    { schema: 'ogas.diplomatic_menu.v1', target_country_id: 0, can_open: true,
      items: [{ action_key: 'form_federation', enabled: false, possible: true, reason_text: 'Need an envoy' }] },
    { schema: 'ogas.player_topbar.v1', notifications: [true, false].map(widget_attached =>
      ({ type_key: 'EVENT_MESSAGE_TYPE', widget_attached })), alerts: ['alert_negative_income'] },
    { schema: 'ogas.player_topbar.v1', status: 'unavailable' },
    { dataset: 'governance', columns: ['kind', 'details', 'provenance', 'current_engine'],
      rows: [['special_project', { timeout_days_left_recorded: 0 }, 'retained-save', null]] },
    { dataset: 'military.logistics', columns: ['kind', 'details'], rows: [['fleet_navigation',
      { fleet_id: 0, mission_key: 'passive_observation', mission_status: 'saved_selected_key' }]] },
    { dataset: 'species_megastructures', columns: ['kind'], rows: [['species_rights']] },
  ].map(r => ({ country_id: '3', game_date: '2260.05.17', ...r }));
  const job = { session_id: 'station-fixture', country_id: 3, result: { department_observations: rows } };
  const status = { session: {}, jobs: [job, { ...job, country_id: 4 }, { ...job, session_id: 'old' }] };
  store.set('status', slice(status));
  store.set('plans', slice({ plans: [], intents: [] }));
  store.set('executions', slice({ executions: [] }));
  evidenceTab();
  const root = () => page.el.querySelector('.dept-observations');
  const first = root();
  const text = first.textContent;
  for (const value of ['2260.05.17', 'Need an envoy', 'alert_negative_income', 'retained-save',
    'passive_observation', 'species_rights', zh ? '通知未关联控件' : 'Notification without widget',
    zh ? '本次未取得资料' : 'Observation unavailable', zh ? '不表示预计完工时间' : 'not a completion estimate',
    zh ? '菜单状态不计花费' : 'Menu availability ignores costs']) assert.ok(text.includes(value), value);
  assert.ok(text.includes(zh ? '舰队 · 0' : 'Fleet · 0'));
  assert.equal(text.split('EVENT_MESSAGE_TYPE').length, 3);
  assert.equal(first.querySelectorAll('button').length, 0);
  store.set('status', slice(structuredClone(status)));
  assert.equal(root(), first);
  const updated = structuredClone(status);
  updated.jobs[0].result.department_observations[0].items[0].reason_text = 'Revised reason';
  store.set('status', slice(updated));
  assert.match(root().textContent, /Revised reason/);
  store.set('status', slice({ session: {}, jobs: [] }));
  assert.equal(root(), null);
});
