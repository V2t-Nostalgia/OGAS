import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, domStats } from './helpers/dom-shim.mjs';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
const { createIntentQuote } = await import('../js/views/intent-quote.js');
const clone = (value) => JSON.parse(JSON.stringify(value));
const view = {
  schema: 'iag.intent_quote_view.v1', mode: 'quote_only', write_enabled: false,
  availability: { available: true, status: 'available', reason: null },
  frame_id: 'frame-1', decision_game_day: '2200.01.01', money_scale: 100000,
  resources: [
    { key: 'alloys', label: 'Alloys', generation: 1, quantity_per_lot_fixed: '2500000', quantity_source: 'rules', currency_key: null },
    { key: 'food', generation: 1, quantity_per_lot_fixed: '10000000', quantity_source: 'runtime', currency_key: 'catalog_currency' },
  ],
};
function makeResult(body, patch = {}) {
  const sell = body.action_type === 'market_sell_resource';
  const money = { [body.limit.currency_key]: '9007199254740993' };
  return {
    schema: 'iag.intent_quote_result.v1', intent_id: `intent-${body.client_message_id}`, request_id: 'request-1',
    mode: 'quote_only', write_enabled: false, phase: 'quoted', status: 'quoted', reason: 'conditional_submit_unqualified',
    decision_frame_id: body.frame_id, decision_game_day: '2200.01.01', current_game_day: '2200.01.01',
    action_type: body.action_type,
    target: { resource_key: body.resource_key, lots: body.lots, quantity_fixed: String(BigInt(body.lots) * 2500000n), quantity_per_lot_fixed: '2500000', unit: body.resource_key },
    bounds: { max_debits: sell ? {} : { [body.limit.currency_key]: body.limit.amount_fixed }, min_credits: sell ? { [body.limit.currency_key]: body.limit.amount_fixed } : {} },
    quote: { quote_id: 'q1', observed_at: '2026-12-09T12:00:00Z', game_day: '2200.01.01', source: 'synthetic_unit_test_only', money_scale: 100000,
      debits_fixed: null, credits_fixed: null, monthly_upkeep_fixed: null, cost_status: 'unknown', immediate_price_status: 'current_engine',
      immediate_debits_fixed: sell ? {} : money, immediate_credits_fixed: sell ? money : {},
    },
    comparison: { within_price_bound: true, checks: [], full_eligibility: null, budget_status: 'unknown', reason: 'complete_cost_unknown' },
    quote_count: 1, send_right_reserved: false, receipt_stage: null, ...patch,
  };
}
function setup(api = {}, locale = 'en') {
  const calls = [];
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const ctx = { identity: { country_id: 3 }, i18n, t: i18n.t,
    store: { get: () => ({ data: { economy: { resources: [{ key: 'trade' }] } } }) },
    api: {
      async get(path) { calls.push(['GET', path]); return api.get ? api.get(path) : { ok: true, data: clone(view) }; },
      async post(path, body) { calls.push(['POST', path, body]); return api.post ? api.post(path, body) : { ok: true, data: makeResult(body) }; },
    },
  };
  const component = createIntentQuote(ctx);
  return { component, ctx, calls };
}
const flush = async () => { for (let i = 0; i < 16; i++) await Promise.resolve(); };
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
function change(component, key, value, event = 'input') {
  const node = component.el.querySelector(`.intent-quote-${key}`);
  node.value = value; node.dispatch(event);
  return node;
}
function fill(component) {
  change(component, 'resource_key', 'alloys', 'change');
  change(component, 'currency', 'trade', 'change');
  change(component, 'lots', '3');
  change(component, 'amount', '90071992547.40993');
}
function submit(component) { component.el.querySelector('form').dispatch('submit'); }

test('standalone lifecycle uses only explicit view/preview/record endpoints and keeps display-only visible', async () => {
  let saved;
  const s = setup({ post: async (_path, body) => ({ ok: true, data: saved = makeResult(body) }), get: async (path) => ({ ok: true, data: path.includes('/records/') ? clone(saved) : clone(view) }) });
  assert.deepEqual(Object.keys(s.component).sort(), ['banner', 'destroy', 'el', 'refresh', 'update']);
  assert.equal(s.component.banner, s.component.el.querySelector('.intent-quote-display-only'));
  assert.equal(s.calls.length, 0, 'constructor does not request or poll');
  assert.match(s.component.el.textContent, /Display only/);
  assert.doesNotMatch(s.component.el.textContent, /此版本仅展示/);
  await s.component.refresh(); fill(s.component); submit(s.component); await flush();
  assert.match(s.component.el.textContent, /90071992547\.40993/);
  assert.match(s.component.el.textContent, /within your limit/);
  assert.match(s.component.el.textContent, /This version cannot determine complete upfront cost, monthly upkeep, target eligibility, available budget, and full execution eligibility/);
  const details = s.component.el.querySelector('.intent-quote-result-diagnostics');
  assert.equal(details.hasAttribute('open'), false);
  assert.match(details.textContent, /synthetic_unit_test_only/);
  assert.match(details.textContent, /2026-12-09T12:00:00Z/);
  assert.match(details.textContent, /conditional_submit_unqualified/);
  assert.doesNotMatch(s.component.el.querySelector('.intent-quote-result dl').textContent, /conditional_submit_unqualified|synthetic_unit_test_only/);
  await s.component.refresh({ intentId: saved.intent_id });
  assert.deepEqual(s.calls.map(([method, path]) => [method, path]), [
    ['GET', 'bridge/intent-quotes/3'], ['POST', 'bridge/intent-quotes/3/preview'],
    ['GET', `bridge/intent-quotes/3/records/${saved.intent_id}`],
  ]);
  assert.equal(s.calls.filter(([method]) => method === 'POST').length, 1);
  s.component.destroy();
});

test('identical updates have zero mutations and preserve inputs, draft and focus across reference updates', async () => {
  const { component } = setup();
  await component.refresh(); fill(component); submit(component); await flush();
  const inputs = component.el.querySelectorAll('input, select');
  const amount = component.el.querySelector('.intent-quote-amount');
  amount.focus = () => { document.activeElement = amount; }; amount.focus();
  amount.selectionStart = 4; amount.selectionEnd = 8;
  domStats.reset();
  for (let i = 0; i < 6; i++) component.update({ ...clone(view), fetched_at: `unrendered-${i}` });
  assert.equal(domStats.structural(), 0);
  assert.equal(domStats.textWrites, 0);
  assert.deepEqual(component.el.querySelectorAll('input, select'), inputs);
  assert.equal(document.activeElement, amount);
  assert.equal(amount.selectionStart, 4); assert.equal(amount.selectionEnd, 8);
  component.update({ ...clone(view), frame_id: 'frame-2', decision_game_day: '2200.01.02' });
  assert.equal(component.el.querySelector('.intent-quote-amount'), amount);
  assert.equal(amount.value, '90071992547.40993');
  assert.match(component.el.querySelector('.intent-quote-stale').textContent, /earlier order/);
  assert.equal(component.el.querySelector('.intent-quote-stale').hidden, false);
  component.destroy();
});

test('concurrent clicks send one immutable request and edits allocate a new ID without relabeling old results', async () => {
  const pending = deferred();
  const s = setup({ post: async (_path, body) => { await pending.promise; return { ok: true, data: makeResult(body) }; } });
  await s.component.refresh(); fill(s.component);
  submit(s.component); submit(s.component); submit(s.component); await flush();
  assert.equal(s.calls.filter(([m]) => m === 'POST').length, 1);
  assert.equal(s.component.el.querySelector('.intent-quote-preview').disabled, true);
  const original = s.calls.find(([m]) => m === 'POST')[2];
  change(s.component, 'lots', '4'); change(s.component, 'amount', '1');
  pending.resolve(); await flush();
  const resultText = s.component.el.querySelector('.intent-quote-result').textContent;
  assert.match(resultText, /Buy 3 lot\(s\) of Alloys/); assert.match(resultText, /90071992547\.40993/);
  assert.equal(s.component.el.querySelector('.intent-quote-lots').value, '4');
  assert.equal(s.component.el.querySelector('.intent-quote-amount').value, '1');
  assert.equal(s.component.el.querySelector('.intent-quote-stale').hidden, false);
  submit(s.component); await flush();
  const next = s.calls.filter(([m]) => m === 'POST')[1][2];
  assert.notEqual(next.client_message_id, original.client_message_id);
  assert.equal(next.limit.amount_fixed, '100000'); assert.equal(next.lots, 4);
  assert.equal(original.limit.amount_fixed, '9007199254740993'); assert.equal(original.lots, 3);
  assert.match(s.component.el.querySelector('.intent-quote-result').textContent, /does not meet your limit/);
  s.component.destroy();
});

test('unchanged retry uses one client ID; edit-and-revert still creates a new explicit intent', async () => {
  const s = setup({ post: async () => ({ ok: false, error: { message: 'transport lost' } }) });
  await s.component.refresh(); fill(s.component);
  submit(s.component); await flush(); submit(s.component); await flush();
  const posted = () => s.calls.filter(([m]) => m === 'POST').map(([, , body]) => body);
  assert.equal(posted()[0].client_message_id, posted()[1].client_message_id);
  change(s.component, 'amount', '2'); change(s.component, 'amount', '90071992547.40993');
  submit(s.component); await flush();
  assert.notEqual(posted()[2].client_message_id, posted()[0].client_message_id);
  s.component.destroy();
});

test('unknown currency is blank, known catalog currency is explicit, invalid fields never POST', async () => {
  const s = setup(); await s.component.refresh();
  change(s.component, 'resource_key', 'alloys', 'change');
  assert.equal(s.component.el.querySelector('.intent-quote-currency').value, '');
  assert.equal(s.component.el.querySelector('.intent-quote-currency_key').disabled, true);
  submit(s.component); await flush(); assert.equal(s.calls.length, 1);
  change(s.component, 'amount', '2'); submit(s.component); await flush(); assert.equal(s.calls.length, 1);
  assert.match(s.component.el.querySelector('.intent-quote-error').textContent, /currency/);
  change(s.component, 'resource_key', 'food', 'change');
  assert.equal(s.component.el.querySelector('.intent-quote-currency').value, 'catalog_currency');
  assert.equal(s.component.el.querySelector('.intent-quote-currency').disabled, true);
  change(s.component, 'resource_key', 'alloys', 'change');
  assert.equal(s.component.el.querySelector('.intent-quote-currency').value, '');
  fill(s.component); change(s.component, 'lots', '1e2'); submit(s.component); await flush();
  assert.equal(s.calls.length, 1);
  assert.match(s.component.el.querySelector('.intent-quote-units').textContent, /Lots must/);
  s.component.destroy();
});

test('latest host frame wins against stale GET; reading a record wins against an older preview', async () => {
  const pendingView = deferred(), pendingPost = deferred();
  let saved;
  const s = setup({
    get: async (path) => path.includes('/records/') ? { ok: true, data: { ...saved, intent_id: 'stored-latest' } } : pendingView.promise,
    post: async (_path, body) => { saved = makeResult(body); return pendingPost.promise; },
  });
  const read1 = s.component.refresh(), read2 = s.component.refresh();
  assert.equal(read1, read2);
  s.component.update({ ...clone(view), frame_id: 'host-newer' });
  fill(s.component);
  pendingView.resolve({ ok: true, data: clone(view) }); await read1;
  assert.doesNotMatch(s.component.el.querySelector('.intent-quote-reference').textContent, /host-newer/);
  submit(s.component); await flush();
  await s.component.refresh({ intentId: 'stored-latest' });
  pendingPost.resolve({ ok: true, data: saved }); await flush();
  assert.match(s.component.el.querySelector('.intent-quote-result').textContent, /stored-latest/);
  assert.doesNotMatch(s.component.el.querySelector('.intent-quote-result').textContent, /Intentintent-intent-quote-/);
  assert.equal(s.calls.filter(([m]) => m === 'POST').length, 1);
  s.component.destroy();
});

test('destroy ignores pending view/quote responses and removes handlers without timers or requotes', async () => {
  const pending = deferred();
  const s = setup({ post: async (_path, body) => { await pending.promise; return { ok: true, data: makeResult(body) }; } });
  await s.component.refresh(); fill(s.component); submit(s.component); await flush();
  s.component.destroy(); s.component.destroy();
  domStats.reset();
  const before = s.component.el.textContent;
  pending.resolve(); await flush();
  s.component.update({ ...clone(view), frame_id: 'never' }); submit(s.component);
  await s.component.refresh(); await flush();
  assert.equal(s.component.el.textContent, before);
  assert.equal(domStats.structural(), 0); assert.equal(domStats.textWrites, 0);
  assert.equal(s.calls.length, 2);
  const viewWait = deferred(); const v = setup({ get: () => viewWait.promise });
  const read = v.component.refresh(); v.component.destroy(); const textBefore = v.component.el.textContent;
  viewWait.resolve({ ok: true, data: clone(view) }); await read;
  assert.equal(v.component.el.textContent, textBefore);
});

test('Chinese strings remain readable and locale updates retain input nodes', async () => {
  const s = setup({}, 'zh-CN'); await s.component.refresh(); fill(s.component);
  const amount = s.component.el.querySelector('.intent-quote-amount');
  assert.match(s.component.el.textContent, /整单实际借记上限/);
  assert.match(s.component.el.textContent, /每手 25 单位/);
  assert.match(s.component.el.querySelector('.intent-quote-currency').textContent, /贸易额/);
  change(s.component, 'action_type', 'market_sell_resource', 'change');
  assert.match(s.component.el.textContent, /整单实际入账下限/);
  submit(s.component); await flush();
  assert.match(s.component.el.textContent, /当前整单实际入账/);
  s.ctx.i18n.setLocale('en'); s.component.update();
  assert.match(s.component.el.textContent, /Whole-order minimum credit/);
  assert.doesNotMatch(s.component.el.textContent, /此版本仅展示/);
  assert.equal(s.component.el.querySelector('.intent-quote-amount'), amount);
  s.component.destroy();
});

test('unavailable frames and transport failures show actual reasons, never a fake success', async () => {
  const s = setup({ get: async () => ({ ok: true, data: { ...clone(view), availability: { available: false, status: 'unavailable', reason: 'existing_decision_permit_required' }, frame_id: null } }) });
  await s.component.refresh();
  assert.match(s.component.el.querySelector('.intent-quote-reference').textContent, /trusted decision window/);
  assert.doesNotMatch(s.component.el.querySelector('.intent-quote-reference').textContent, /existing_decision_permit_required/);
  assert.equal(s.component.el.querySelector('.intent-quote-preview').disabled, true);
  submit(s.component); await flush(); assert.equal(s.calls.length, 1);
  const failed = setup({ get: async () => { throw new Error('local transport disconnected'); } });
  assert.equal((await failed.component.refresh()).ok, false);
  assert.match(failed.component.el.querySelector('.intent-quote-reference').textContent, /Preview unavailable now/);
  assert.doesNotMatch(failed.component.el.querySelector('.intent-quote-reference').textContent, /local transport disconnected/);
  s.component.destroy(); failed.component.destroy();
});

test('reference refresh and host updates never requote; wrong result scale retains prior quote', async () => {
  let valid = true;
  const s = setup({ post: async (_path, body) => {
    const data = makeResult(body);
    if (!valid) data.quote.money_scale = 1000;
    return { ok: true, data };
  } });
  await s.component.refresh(); fill(s.component); submit(s.component); await flush();
  const resultBefore = s.component.el.querySelector('.intent-quote-result').textContent;
  for (let i = 0; i < 3; i++) { await s.component.refresh(); s.component.update(); }
  assert.equal(s.calls.filter(([m]) => m === 'POST').length, 1);
  valid = false; change(s.component, 'amount', '5'); submit(s.component); await flush();
  assert.equal(s.component.el.querySelector('.intent-quote-result').textContent, resultBefore);
  assert.match(s.component.el.querySelector('.intent-quote-error').textContent, /unsupported format/);
  s.component.destroy();
});

test('disposing before the microtask prevents unsent API work', async () => {
  const read = setup(); const pendingRead = read.component.refresh(); read.component.destroy(); await pendingRead;
  assert.equal(read.calls.length, 0);
  const post = setup(); post.component.update(clone(view)); fill(post.component);
  submit(post.component); post.component.destroy(); await flush();
  assert.equal(post.calls.length, 0);
});

test('an unlisted currency requires explicit selection and cannot duplicate a catalog key', async () => {
  const s = setup();
  await s.component.refresh();
  fill(s.component);
  change(s.component, 'currency', 'unlisted:', 'change');
  assert.equal(s.component.el.querySelector('.intent-quote-currency_key').disabled, false);
  change(s.component, 'currency_key', 'trade');
  submit(s.component); await flush();
  assert.equal(s.calls.filter(([method]) => method === 'POST').length, 0);
  change(s.component, 'currency_key', 'custom_currency');
  submit(s.component); await flush();
  const [, , body] = s.calls.find(([method]) => method === 'POST');
  assert.equal(body.limit.currency_key, 'custom_currency');
  s.component.destroy();
});

test('a rejected preview explains scope even with a known inside amount', async () => {
  const s = setup({ post: async (_path, body) => ({ ok: true,
    data: makeResult(body, { phase: 'rejected', status: 'scope_denied', reason: 'scope_denied' }) }) }, 'zh-CN');
  await s.component.refresh(); fill(s.component); submit(s.component); await flush();
  assert.match(s.component.el.querySelector('.intent-quote-headline').textContent, /不在你当前帝国的控制范围内/);
  const prices = s.component.el.querySelector('.intent-quote-result dl').textContent;
  assert.match(prices, /不能证明订单可成交/);
  assert.doesNotMatch(prices, /scope_denied|报价金额在你的界限内/);
  assert.match(s.component.el.querySelector('.intent-quote-result-diagnostics').textContent, /scope_denied/);
  s.component.destroy();
});

test('an out-of-bound quote has a localized headline above the comparison', async () => {
  for (const [locale, headline] of [['en', /Quote outside your price limit/], ['zh-CN', /整单报价超出你的价格界限/]]) {
    const s = setup({ post: async (_path, body) => ({ ok: true,
      data: makeResult(body, { status: 'price_out_of_bounds', comparison: { within_price_bound: false } }) }) }, locale);
    await s.component.refresh(); fill(s.component); submit(s.component); await flush();
    const result = s.component.el.querySelector('.intent-quote-result');
    assert.match(result.firstChild.textContent, headline);
    assert.equal(result.firstChild.className.includes('alert'), true);
    s.component.destroy();
  }
});
