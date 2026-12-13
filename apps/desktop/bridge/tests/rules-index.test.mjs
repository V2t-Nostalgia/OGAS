import assert from 'node:assert/strict';
import test from 'node:test';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';
import { chatReadiness } from '../js/logic/conversation.js';
import { jobExecutionHoldKey } from '../js/logic/execution.js';
import { rulesIndexBlocksPlans, rulesIndexPresentation } from '../js/logic/rules-index.js';

const stages = ['queued', 'scanning', 'checking_cache', 'loading_prebuilt', 'building', 'indexing', 'writing', 'failed', 'degraded'];
const t = (key, data = {}) => {
  assert.ok(en[key], key);
  assert.ok(zh[key], key);
  return key + (Object.keys(data).length ? ':' + Object.values(data).join('/') : '');
};

test('rules progress localizes every phase and shows measured file work and ETA', () => {
  for (const stage of stages) assert.ok(rulesIndexPresentation(t, { stage }).title);
  assert.deepEqual(rulesIndexPresentation(t, { stage: 'building', processed_files: 12, total_files: 24, eta_seconds: 3 }), {
    title: 'rules.index.building', counts: 'rules.index.files:12/24', eta: 'rules.index.eta:3',
    fraction: .5, detail: 'rules.index.available', recovery: null,
  });
  assert.equal(rulesIndexPresentation(t, { stage: 'checking_cache' }).fraction, null);
  assert.equal(rulesIndexPresentation(t, { stage: 'ready' }), null);
  assert.equal(rulesIndexBlocksPlans({ stage: 'degraded' }), false);
});

test('the department composer resumes on ready and preserves the pause gate', () => {
  const base = { countryId: 0, role: 'economy', selection: { manage_player: true } };
  const rulesIndex = { stage: 'building' };
  assert.equal(chatReadiness({ ...base, rulesIndex }).code, 'rules_pending');
  assert.equal(chatReadiness({ ...base, rulesIndex: { stage: 'ready' } }).ok, true);
  const session = { desktop_execution: { paused: false } };
  assert.equal(chatReadiness({ ...base, rulesIndex, session }).code, 'pause_game');
  assert.equal(jobExecutionHoldKey({ result: { state: 'rules_pending', reason: 'failed' } }), t('chat.job.rules_deferred_failed'));
  assert.equal(jobExecutionHoldKey({ result: { state: 'rules_pending', reason: 'scanning' } }), t('chat.job.rules_deferred'));
});

test('parser startup failure distinguishes each form of recovery from linked content', () => {
  for (const [code, key] of Object.entries({
    rules_parser_build_timeout: 'timeout', rules_parser_build_failed: 'failed',
    rules_parser_start_failed: 'start', rules_parser_unavailable: 'missing',
  })) {
    assert.equal(rulesIndexPresentation(t, { stage: 'failed', error_code: code }).recovery,
      t(`rules.index.recovery_parser_${key}`));
  }
});
