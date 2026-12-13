import { test } from 'node:test';
import assert from 'node:assert/strict';
import { archiveTargetText, canChangeDesktopGrant, classifyExecution, desktopActionLabel, desktopGrantGroups, desktopGrantText,
  mergeMismatchText, quoteCostRows, saveEffectStageKey, summarizeTick } from '../js/logic/execution.js';
import { createAppI18n } from '../js/locales/index.js';
import { chatReadiness } from '../js/logic/conversation.js';
import { planCards } from '../js/logic/plans.js';
import { waitForJob } from '../js/core/api.js';
import { mergeResult } from '../js/views/merge-draft.js';

test('family diagnostics leave the quoted amount or unknown state intact', () => {
  for (const [action, extra] of [
    ['rename_fleet', { identity_quote_reason: 'internal evaluator' }],
    ['set_colony_automation', { governance_local_quote: { unavailable_reason: 'internal evaluator' } }],
    ['embark_armies', { time_status: 'unknown' }],
    ['reinforce_selected_fleet', { reinforcement_quote_diagnostic: { stage: 'resource_cost' } }],
  ]) {
    const unknown = quoteCostRows({ ...extra, price_status: 'unknown', price: null }, action);
    assert.deepEqual(unknown, [{ label: 'execution.cost.label', key: 'execution.cost.unknown', entries: [] }]);
    const priced = quoteCostRows({ ...extra, price_status: 'current_engine', price: { energy: 1.25 } }, action);
    assert.deepEqual(priced, [{ label: 'execution.cost.label', key: null, entries: [['energy', 1.25]] }]);
  }
});

test('archive sale proceeds use the explicit scale and never replace debit or refund', async () => {
  const price = { price_status: 'unknown', price: null, credit_status: 'current_engine',
    credit_scale: 100000, credit_native_fixed: { energy: 25000000 } };
  const [cost, sale] = quoteCostRows(price, 'sell_specimen');
  assert.equal(cost.key, 'execution.cost.unknown');
  assert.deepEqual(sale, { label: 'execution.cost.sale', key: null, entries: [['energy', 250]] });
  assert.equal(quoteCostRows({ ...price, credit_native_fixed: {} })[1].key, 'execution.cost.sale_none');
  for (const uncertain of [undefined, { ...price, credit_scale: 0 }, { ...price, credit_status: 'unknown' }]) {
    assert.equal(quoteCostRows(uncertain, 'sell_specimen')[1].key, 'execution.cost.sale_unknown');
  }
  const target = { exhibit_id: 0, expected_specimen_key: 'poster', enabled: false };
  for (const locale of ['zh-CN', 'en']) {
    const { t } = await createAppI18n(locale);
    assert.equal(t(sale.label), locale === 'zh-CN' ? '出售收入' : 'Sale proceeds');
    const item = { exhibit_id: 0, specimen_key: 'poster', location: 'storage' };
    const text = archiveTargetText(t, target, { item });
    assert.match(text, locale === 'zh-CN' ? /标本 #0.*库房.*停用/ : /Specimen #0.*storage.*Deactivate/);
    assert.doesNotMatch(archiveTargetText(t, target, { item: { ...item, exhibit_id: 2 } }), /库房|storage/);
  }
});

test('a scoped receipt reads participant counts without a ship manifest or an inferred survivor', async () => {
  const saved = { verified: true, expected: { fleet_id: 668, other_fleet_id: 1362 },
    participant_ship_counts: { 668: { before: 10, after: 22 }, 1362: { before: 12, after: 0 } } };
  for (const locale of ['zh-CN', 'en']) {
    const { t } = await createAppI18n(locale);
    assert.equal(mergeResult({ t }, saved), null);
    const witnessed = { ...saved, surviving_fleet_id: 668, consumed_fleet_ids: [1362] };
    assert.match(mergeResult({ t }, witnessed), /#668.*#668.*10.*22.*#1362.*12.*0/);
    assert.equal(mergeResult({ t }, { ...witnessed, verified: false }), null);
  }
});

test('a reversed merge shows the observed recipient and ship counts, even on the same day', async () => {
  const evidence = { verified: false, reason: 'fleet_merge_reversed',
    expected: { fleet_id: 668, target_fleet_id: 1362 },
    observed: { after: { source: Array.from({ length: 22 }, (_, i) => i), destination: [] } } };
  for (const locale of ['zh-CN', 'en']) {
    const { t } = await createAppI18n(locale);
    const message = mergeMismatchText(t, evidence);
    assert.match(message, locale === 'zh-CN' ? /方向相反.*#1362.*#668 有 22 艘.*#1362 有 0 艘/
      : /opposite direction.*#1362.*22 ships.*#668.*0 in target fleet #1362/);
    assert.equal(mergeMismatchText(t, { ...evidence, verified: null }), null);
    assert.equal(mergeMismatchText(t, { ...evidence, reason: 'later_save_refutes_department_effect' }), null);
  }
});

test('a new department grant requires the open gate, while an existing one can be revoked', () => {
  const ungranted = { supported: true, granted: false };
  assert.ok(canChangeDesktopGrant({ reason: null }, ungranted, true));
  assert.ok(!canChangeDesktopGrant({ reason: null }, { ...ungranted, supported: false }, true));
  for (const reason of ['adapter_required', 'campaign_identity_required', 'multiplayer_locked']) {
    assert.ok(!canChangeDesktopGrant({ reason }, ungranted, true));
    assert.ok(canChangeDesktopGrant({ reason }, { ...ungranted, granted: true }, false));
  }
});

test('authorization rows use descriptor grouping, language, qualification and risk', async () => {
  const action = {
    action_type: 'future_action',
    name_key: 'actions.future_action.name',
    description_key: 'actions.future_action.description',
    text: { en: { name: 'A future action', description: 'A description.' },
      'zh-CN': { name: '未来动作', description: '动作说明。' } },
    role: 'economy',
    risk_class: 'destructive_state_change',
    capability: { qualification: 'test_instance_save_confirmed', price_evidence_pending: true },
    supported: false, granted: false,
  };
  const group = { department: 'military', actions: [action] };
  assert.deepEqual(desktopGrantGroups({ groups: [group, { actions: [] }] }), [group]);
  const zh = await createAppI18n('zh-CN');
  const en = await createAppI18n('en');
  const zhRow = desktopGrantText(zh.t, action, zh.locale);
  assert.equal(zhRow.label, '未来动作');
  assert.match(zhRow.help, /动作说明.*可能移除游戏对象.*普通模式待验/);
  const enRow = desktopGrantText(en.t, action, en.locale);
  assert.equal(enRow.label, 'A future action');
  assert.match(enRow.help, /description.*remove game objects.*Ordinary mode/);
  assert.match(enRow.help, /in-game cost has not been verified/);
  assert.doesNotMatch(enRow.help, /number of stations/);
  assert.match(zhRow.help, /仍待核对当前游戏内花费/);
  assert.equal(desktopActionLabel(zh.t, { actions: [action] }, action.action_type, zh.locale, 'Future Action'), '未来动作');
  assert.equal(desktopActionLabel(en.t, { actions: [action] }, action.action_type, en.locale, 'Future Action'), 'A future action');
  assert.ok(!canChangeDesktopGrant({ reason: null }, action, true));
  const readOnly = { ...action, supported: true, capability: { qualification: 'read_only' } };
  assert.ok(!canChangeDesktopGrant({ reason: null }, readOnly, true));
});

test('a department decision window uses the reported runtime pause', () => {
  const fields = { countryId: 0, role: 'economy', selection: { manage_player: true } };
  for (const paused of [false, null]) {
    assert.deepEqual(chatReadiness({ ...fields, session: { desktop_execution: { paused } } }),
      { ok: false, code: 'pause_game', messageKey: 'dept.state.waiting_pause' });
  }
  assert.equal(chatReadiness({ ...fields, session: { desktop_execution: { paused: null, reason: 'multiplayer_locked' } } }).code, 'multiplayer_locked');
  assert.ok(!chatReadiness({ ...fields, session: { write_allowed: false, desktop_execution: { paused: true } } }).ok);
  assert.ok(chatReadiness({ ...fields, session: { desktop_execution: { paused: true } } }).ok);
  assert.ok(chatReadiness({ ...fields, session: { read_only_planning: true, desktop_execution: { paused: null } } }).ok);
});

test('costs distinguish unknown, explicitly free and numeric offers in both locales', async () => {
  const [unknown] = quoteCostRows({ price_status: 'unknown', price: null });
  const [free] = quoteCostRows({ price_status: 'engine_no_cost', price: {} });
  const [upfront, monthly] = quoteCostRows({
    price_status: 'current_engine', price: { unity: 10.8 },
    monthly_upkeep_status: 'quoted', monthly_upkeep: { unity: 2.1, energy: 0 },
  });
  assert.deepEqual(upfront, { label: 'execution.cost.upfront', key: null, entries: [['unity', 10.8]] });
  assert.deepEqual(monthly, { label: 'execution.cost.monthly', key: null, entries: [['unity', 2.1], ['energy', 0]] });
  assert.equal(quoteCostRows({ price_status: 'quoted', price: {} })[0].key, unknown.key);
  assert.equal(quoteCostRows({ price_status: 'quoted', price: { unity: null } })[0].key, unknown.key);
  assert.equal(quoteCostRows({ price_status: 'current_engine', price: { unity: 2 }, monthly_upkeep: null })[1].key, unknown.key);
  assert.deepEqual(quoteCostRows({ price_status: 'not_quoted' }), []);
  for (const [locale, strings] of [['en', ['Cost unknown', 'No cost']], ['zh-CN', ['花费未知', '无花费']]]) {
    const { t } = await createAppI18n(locale);
    assert.deepEqual([t(unknown.key), t(free.key)], strings);
  }
  assert.equal(saveEffectStageKey({ effect_stage: 'order_recorded' }), 'execution.receipt.order_recorded');
  assert.equal(saveEffectStageKey({ effect_stage: 'order_recorded' }, 'repair_fleet'), 'execution.receipt.repair_order_recorded');
  assert.equal(saveEffectStageKey(null, 'repair_fleet'), undefined);
  assert.equal(saveEffectStageKey({ effect_stage: 'construction_in_progress' }), 'execution.receipt.construction_in_progress');
  assert.equal(saveEffectStageKey({ effect_stage: 'construction_completed' }), 'execution.receipt.construction_completed');
});

test('the job keeps its own intent and picks up the observed save outcome with its action name', () => {
  const result = { submitted: [{ intent_id: 'build', accepted: true }] };
  const intents = [{ intent_id: 'build', request: { action_type: 'build_building' } }];
  assert.equal(summarizeTick(result, [], intents)[0].items[0].actionType, 'build_building');
  for (const [raw_state, tier, labelKey] of [
    ['provisional_pending_save', 'accepted', 'execution.receipt.pending_save'],
    ['confirmed_by_save', 'verified', 'execution.receipt.confirmed_by_save'],
    ['effect_refuted_by_save', 'failed', 'execution.receipt.effect_refuted_by_save'],
    ['uncertain', 'uncertain', 'tier.uncertain'],
  ]) {
    const row = { request_id: 'build', plan_id: 'p', node_id: 'n', action_type: 'build_building', raw_state };
    const [outcome, extra] = summarizeTick(result, [{ ...row, request_id: 'other' }, row], intents);
    assert.equal(extra, undefined);
    assert.deepEqual([outcome.tier, outcome.labelKey, outcome.items[0].actionType], [tier, labelKey, 'build_building']);
  }
});

test('plan progress follows matching receipts without counting a stale attempt for the same node', () => {
  const plan = { plan_id: 'p', plan: { tasks: [{ node_id: 'n', state: 'accepted', action: { action_type: 'build_building' } }] } };
  const row = { plan_id: 'p', node_id: 'n', request_id: 'first', raw_state: 'confirmed_by_save' };
  const intents = [
    { plan_id: 'p', node_id: 'n', intent_id: 'first', created_at: '2026-11-21', updated_at: '2026-11-24' },
    { plan_id: 'p', node_id: 'n', intent_id: 'second', created_at: '2026-11-22', updated_at: '2026-11-23' },
  ];
  assert.equal(planCards({ plans: [plan], intents }, [row])[0].progress.done, 0);
  for (const [raw_state, counter] of [['confirmed_by_save', 'done'], ['effect_refuted_by_save', 'failed'], ['uncertain', 'uncertain']]) {
    const card = planCards({ plans: [plan], intents }, [row, { ...row, request_id: 'second', raw_state }])[0];
    assert.equal(card.progress.total, 1);
    assert.equal(card.progress[counter], 1);
  }
});

test('desktop PlanBook receipts retain distinct submission and save outcomes', () => {
  const rows = [
    ['provisional_pending_save', 'accepted', false],
    ['confirmed_by_save', 'verified', true],
    ['effect_refuted_by_save', 'failed', false],
    ['rejected_before_post', 'rejected', false],
  ];
  for (const [raw_state, phase, effect] of rows) {
    const outcome = classifyExecution({ plan_id: 'p', raw_state });
    assert.deepEqual([outcome.phase, outcome.effect], [phase, effect]);
    assert.match(outcome.labelKey, /^execution\.receipt\./);
  }
  assert.ok(classifyExecution({ plan_id: 'p', raw_state: 'uncertain' }).needsInspection);
});

test('a job cancelled by the multiplayer latch finishes polling and retains its reason', async () => {
  const job = { job_id: 'fixture', state: 'cancelled', error: 'fixture_multiplayer' };
  const result = await waitForJob({ get: () => assert.fail('terminal job was polled') }, job);
  assert.equal(result.ok, false);
  assert.equal(result.error.message, job.error);
});

test('an absent player grant displays a pre-submission rejection without inventing a Native receipt', () => {
  const rows = summarizeTick({ deferred: [{
    action_type: 'move_fleet',
    reason: 'Autonomous domain action requires an explicit execution grant.',
  }] });
  assert.deepEqual(rows, [{
    tier: 'rejected', kind: 'pre_submission_grant', count: 1,
    items: [{ label: 'move_fleet', detailKey: 'execution.grant.player_required' }],
  }]);
});

for (const locale of ['zh-CN', 'en']) test('localized grant and receipt names share descriptor keys ' + locale, async () => {
  const { t } = await createAppI18n(locale);
  for (const action_type of ['rename_fleet', 'change_civics', 'follow_fleet', 'use_bypass', 'rename_species']) {
    const row = { action_type, name_key: 'actions.' + action_type + '.name', name: action_type,
      description_key: 'actions.' + action_type + '.description', description: action_type, supported: true };
    const { label, help } = desktopGrantText(t, row, locale);
    assert.equal(desktopActionLabel(t, { actions: [row] }, action_type, locale), label);
    for (const text of [label, help]) {
      assert.ok(text && !text.includes(action_type));
      assert.equal(/\p{Script=Han}/u.test(text), locale === 'zh-CN');
    }
  }
});
