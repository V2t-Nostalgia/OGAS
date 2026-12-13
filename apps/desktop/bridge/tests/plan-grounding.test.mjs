import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';
import { groundingText, savedReply } from '../js/logic/grounding.js';

test('saved leader answers retain their full text and render the omission count separately', () => {
  const english = 'Prioritize the engineering programme.\n\n2 sentences were omitted because they did not pass the evidence checks. See the reply audit for details.';
  const chinese = '优先处理工程学项目。\n\n有 1 句未通过证据核查，已省略。详情见本条回复的审计记录。';
  assert.deepEqual(savedReply(english, 'supreme_leader'), { text: 'Prioritize the engineering programme.', omitted: 2 });
  assert.deepEqual(savedReply(chinese, 'supreme_leader'), { text: '优先处理工程学项目。', omitted: 1 });
  assert.deepEqual(savedReply(chinese, 'economy'), { text: chinese });
  assert.deepEqual(savedReply('Previous answer.', 'supreme_leader'), { text: 'Previous answer.' });
});
import { planCards, savedResearch, scheduleTimeline } from '../js/logic/plans.js';
import { chatReadiness } from '../js/logic/conversation.js';
import { executionHoldKey, jobExecutionHoldKey, summarizeTick } from '../js/logic/execution.js';

const { t } = createI18n({ catalogs: { en, 'zh-CN': zh }, locale: 'zh-CN' });

test('ungrounded and dependent tasks cannot inherit scheduling or execution tiers', () => {
  const tasks = [
    { node_id: 'research', title: 'Check the technology', state: 'ungrounded', due: '2200.02.06' },
    { node_id: 'followup', state: 'ungrounded', depends_on: ['research'] },
    { node_id: 'ready', state: 'planned', due: '2200.02.09' },
  ];
  const plan = { plans: [{ plan_id: 'p', role: 'economy', plan: { tasks } }],
    schedule: tasks.map((task) => ({ ...task, plan_id: 'p', state: 'planned' })),
    intents: [{ plan_id: 'p', node_id: 'research', state: 'accepted', receipt: { outcome: 'accepted' } }] };
  const [card] = planCards(plan);
  assert.deepEqual(card.tasks.map((task) => task.tier), ['ungrounded', 'ungrounded', 'planned']);
  assert.equal(card.tasks[0].intent, undefined);
  assert.deepEqual(card.tasks[1].blockedBy, ['Check the technology']);
  assert.equal(card.progress.total, 1);
  assert.deepEqual(scheduleTimeline(plan, '2200.02.01').map((row) => row.node_id), ['ready']);
});

test('the save date belongs to this plan and current research is joined by snapshot', () => {
  const entry = (event, payload) => ({ event, payload });
  const state = { plans: [{ plan_id: 'p', role: 'economy', status: 'advisory' }],
    recent_audit: [
      entry('department_plan_completed', { plan_id: null, role: 'economy' }),
      entry('role_summary_recorded', { summary: { author_role: 'economy', game_date: '2210.04.02', snapshot_id: 'new' } }),
      entry('department_plan_completed', { plan_id: 'p', role: 'economy' }),
      entry('role_summary_recorded', { summary: { author_role: 'economy', game_date: '2200.02.01', snapshot_id: 'old' } }),
      entry('plan_persisted', { plan_id: 'p', role: 'economy' }),
    ] };
  const [card] = planCards(state);
  assert.deepEqual(card.observation, { date: '2200.02.01', snapshot: 'old' });
  const research = (snapshot_id) => ({ snapshot_id, domains: { research: { fields: {
    engineering: { current: { technology_id: 'tech_mining', progress: 0 }, slot_status: 'selected',
      legal_candidate_ids: ['tech_ships'] },
    physics: { slot_status: 'empty', legal_candidate_ids: [] },
  } } } });
  assert.deepEqual(savedResearch(research('old'), card.observation.snapshot, 'engineering'),
    { current: 'tech_mining', empty: false, candidates: ['tech_ships'], progress: 0 });
  assert.deepEqual(savedResearch(research('old'), card.observation.snapshot, 'physics'),
    { current: null, empty: true, candidates: [], progress: null });
  assert.deepEqual(savedResearch(research('new'), card.observation.snapshot, 'engineering'),
    { current: null, empty: false, candidates: null, progress: null });
  assert.equal(planCards({ ...state, recent_audit: state.recent_audit.slice(0, -1) })[0].observation, null);
});

test('Harness grounding reasons preserve exact values and explain failures in Chinese', () => {
  for (const [error, expected] of [
    ["references: technology 'tech_gone' was absent from this observation and its matching rules", /科技 tech_gone/],
    ["action.arguments.building_key: building 'building_gone' was absent from this observation and its matching rules", /建筑 building_gone/],
    ['action.arguments.colony_id: colony 3 is not an observed ID of that kind in this role', /3 不是有效的殖民地编号/],
    ['references: fleet 5 is not an observed ID of that kind in this role', /5 不是有效的舰队编号/],
    ['references: system 13 is not an observed ID of that kind in this role', /13 不是有效的星系编号/],
    ["references: hyperlane (2, 3) is absent from this role's observed graph", /找不到航道 \(2, 3\)/],
    ["start_research: select an instance_id returned by this role's current Native query", /本回合的有效报价/],
    ['dependency research is ungrounded', /上游任务.*research.*未落地/],
    ['claims[1]: full_employment subject 9 must use value None from /domains/economy/employment_evidence/9', /就业.*观测来源.*未知/],
    ['neighboring_country subject 8 has no corresponding observation in this role', /缺少对应观测.*国家 8/],
  ]) assert.match(groundingText(t, error), expected, error);
});

test('recorded assistant replies separate backend diagnostics from the department text', () => {
  const claim = 'agreement_presence subject None has no corresponding observation in this role';
  assert.deepEqual(savedReply('Review summary.\n\n未落地 · ' + claim, 'supreme_leader'),
    { text: 'Review summary.', claims: [{ errors: [claim] }] });
  assert.deepEqual(savedReply('Summary.\n\n未落地 · Research — first | second', 'economy'),
    { text: 'Summary.', tasks: [{ title: 'Research', errors: ['first', 'second'] }] });
  assert.deepEqual(savedReply('Department execution is paused. campaign_mismatch: live', 'economy'),
    { text: '', hold: 'campaign_mismatch: live' });
  assert.deepEqual(savedReply('The rules say to wait.\n\n未落地 · The model’s own note', 'economy'),
    { text: 'The rules say to wait.\n\n未落地 · The model’s own note' });
});

test('command holds and per-action denials keep their distinct localized reasons', () => {
  const cases = [
    ['game_not_paused', '等待暂停'],
    ['campaign_mismatch: galaxy_uuid_mismatch', '游戏中的对局与已确认的存档不一致。'],
    ['edition_action_unavailable: action is outside support', '该适配包未支持此动作。'],
    ['multiplayer_locked', '多人保护已锁定全部游戏写入。'],
    ['Autonomous domain action requires an explicit execution grant.', '玩家尚未授权此动作。'],
  ];
  const fields = { countryId: 0, role: 'economy', selection: { manage_player: true } };
  for (const [reason, message] of cases) {
    const key = executionHoldKey(reason);
    assert.equal(t(key), message);
    assert.equal(jobExecutionHoldKey({ result: { state: 'autonomy_blocked', reason } }), key);
    assert.equal(jobExecutionHoldKey({ state: 'cancelled', error: reason }), key);
    assert.equal(chatReadiness({ ...fields, session: { desktop_execution: { reason } } }).messageKey, key);
  }
  assert.equal(executionHoldKey('multiplayer_autonomy_unavailable'), 'platform.error.decision_window');
  assert.equal(executionHoldKey('unrelated backend error'), null);
  const [row] = summarizeTick({ deferred: [{ action_type: 'build_building', reason: cases[2][0] }] });
  assert.deepEqual(row.items, [{ label: 'build_building', detailKey: 'execution.grant.edition_action_unavailable' }]);
});
