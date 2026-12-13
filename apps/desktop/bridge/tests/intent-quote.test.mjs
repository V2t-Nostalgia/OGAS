import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  MAX_FIXED, MONEY_SCALE, parseFixed, decimalToFixed, fixedToDecimal, parseLots,
  orderQuantity, buildPreviewRequest, quoteComparison, classifyQuoteResult, intentQuoteSignature,
} from '../js/logic/intent-quote.js';

const view = {
  schema: 'iag.intent_quote_view.v1', mode: 'quote_only', write_enabled: false,
  availability: { available: true }, frame_id: 'frame-1', money_scale: MONEY_SCALE,
  resources: [{ key: 'alloys', currency_key: null, quantity_per_lot_fixed: '2500000', quantity_source: 'rules' }],
};
const draft = { action_type: 'market_buy_resource', resource_key: 'alloys', lots: '3', amount: '90071992547.40993', currency_key: 'witnessed_currency' };
function result({ sell = false, actual = '9007199254740993', bound = '9007199254740993', ...rest } = {}) {
  const currency = 'witnessed_currency';
  return {
    action_type: sell ? 'market_sell_resource' : 'market_buy_resource', status: 'quoted', phase: 'quoted',
    bounds: sell ? { min_credits: { [currency]: bound } } : { max_debits: { [currency]: bound } },
    quote: { cost_status: 'unknown', immediate_price_status: 'current_engine',
      immediate_debits_fixed: sell ? {} : { [currency]: actual },
      immediate_credits_fixed: sell ? { [currency]: actual } : {},
    },
    comparison: { full_eligibility: null, budget_status: 'unknown' }, ...rest,
  };
}

test('decimal conversion is exact beyond 2^53 through the signed-64 maximum', () => {
  assert.equal(decimalToFixed('90071992547.40993'), '9007199254740993');
  assert.equal(fixedToDecimal('9007199254740993'), '90071992547.40993');
  assert.equal(decimalToFixed('92233720368547.75807'), String(MAX_FIXED));
  assert.equal(fixedToDecimal(String(MAX_FIXED)), '92233720368547.75807');
  assert.equal(decimalToFixed('00001.00001'), '100001');
  assert.equal(decimalToFixed('0.00000'), '0');
  assert.equal(fixedToDecimal('100000'), '1');
  assert.equal(fixedToDecimal('0'), '0');
  assert.equal(fixedToDecimal('1'), '0.00001');
});

test('invalid text, float coercion, exponent, sign, excess precision and overflow are rejected', () => {
  for (const value of ['', ' ', '.5', '1.', 'NaN', 'Infinity', '1e2', '-1', '+1', '1.000001', '1,000', true, false, 1, null, undefined, ' 1']) {
    assert.throws(() => decimalToFixed(value), /invalid_amount/, String(value));
  }
  assert.throws(() => decimalToFixed('92233720368547.75808'), /amount_overflow/);
  for (const value of ['01', '-1', '1.0', true, 9007199254740993, '1e5']) assert.throws(() => parseFixed(value), /invalid_fixed/);
  assert.throws(() => parseFixed(String(MAX_FIXED + 1n)), /amount_overflow/);
});

test('positive lots stay separate from exact resource quantity and reject overflow', () => {
  assert.equal(parseLots('3'), 3);
  assert.equal(orderQuantity(view.resources[0], '3'), '7500000');
  for (const value of ['', '0', '-1', '1.5', '1e2', true, 2, '01']) assert.throws(() => parseLots(value), /invalid_lots/);
  assert.throws(() => parseLots('9007199254740992'), /lots_overflow/);
  assert.throws(() => orderQuantity({ quantity_per_lot_fixed: String(MAX_FIXED) }, '2'), /amount_overflow/);
  assert.throws(() => orderQuantity({ quantity_per_lot_fixed: '0' }, '1'), /invalid_quantity/);
});

test('request contains exact public fields, no origins, quote, authority or derived quantity', () => {
  const body = buildPreviewRequest(view, { ...draft, write_enabled: true, origin: 'injected', quote: {} }, 'explicit-player-1');
  assert.deepEqual(body, {
    frame_id: 'frame-1', client_message_id: 'explicit-player-1', action_type: 'market_buy_resource',
    resource_key: 'alloys', lots: 3,
    limit: { currency_key: 'witnessed_currency', amount_fixed: '9007199254740993', scale: 100000 },
  });
  assert.ok(Object.isFrozen(body)); assert.ok(Object.isFrozen(body.limit));
  const catalogCurrency = { ...view, resources: [{ ...view.resources[0], currency_key: 'catalog_currency' }] };
  assert.equal(buildPreviewRequest(catalogCurrency, draft, 'id').limit.currency_key, 'catalog_currency');
});

test('missing bound/currency/resource, invalid action/frame/mode fail before any quote', () => {
  for (const amount of ['', null, undefined]) assert.throws(() => buildPreviewRequest(view, { ...draft, amount }, 'id'), /missing_decision_bound/);
  for (const currency_key of ['', ' ', null]) assert.throws(() => buildPreviewRequest(view, { ...draft, currency_key }, 'id'), /missing_currency/);
  assert.throws(() => buildPreviewRequest(view, { ...draft, resource_key: 'unknown' }, 'id'), /missing_resource/);
  assert.throws(() => buildPreviewRequest(view, { ...draft, action_type: 'legacy_submit' }, 'id'), /invalid_action/);
  assert.throws(() => buildPreviewRequest({ ...view, availability: { available: false } }, draft, 'id'), /frame_unavailable/);
  assert.throws(() => buildPreviewRequest({ ...view, write_enabled: true }, draft, 'id'), /invalid_view/);
  assert.throws(() => buildPreviewRequest({ ...view, money_scale: 1000 }, draft, 'id'), /invalid_view/);
});

test('buy comparison is exact at a single fixed unit beyond 2^53; quoted is neutral', () => {
  assert.equal(quoteComparison(result()).within_price_bound, true);
  assert.equal(classifyQuoteResult(result()), 'quote_only');
  assert.equal(classifyQuoteResult(result({ actual: '9007199254740994' })), 'out_of_bound');
  assert.equal(classifyQuoteResult(result({ actual: '9007199254740992' })), 'quote_only');
  assert.equal(result().comparison.full_eligibility, null);
  assert.equal(classifyQuoteResult(result({ status: 'rejected', reason: 'target_generation_unknown' })), 'failed');
});

test('seller compares actual credit after flooring, never an exact-before-floor estimate', () => {
  const r = result({ sell: true, actual: '99999', bound: '100000' });
  r.quote.credits_fixed = { witnessed_currency: '100001' }; // not the actual credit
  assert.equal(classifyQuoteResult(r), 'out_of_bound');
  assert.equal(quoteComparison(r).checks[0].actual_fixed, '99999');
  assert.equal(quoteComparison(r).checks[0].operator, '>=');
  assert.equal(classifyQuoteResult(result({ sell: true, actual: '100000', bound: '100000' })), 'quote_only');
  assert.equal(classifyQuoteResult(result({ sell: true, actual: '100001', bound: '100000' })), 'quote_only');
});

test('unknown price and missing currency stay unknown; extra debit currency is out of bound', () => {
  const r = result();
  r.quote.immediate_debits_fixed = null;
  assert.equal(quoteComparison(r).within_price_bound, null);
  assert.equal(classifyQuoteResult(r), 'unknown');
  r.quote.immediate_debits_fixed = { other_currency: '1' };
  assert.equal(quoteComparison(r).within_price_bound, false);
  r.quote = null;
  assert.equal(classifyQuoteResult(r), 'unknown');
  r.quote = { cost_status: 'current_engine', debits_fixed: { witnessed_currency: '9007199254740993' } };
  assert.equal(quoteComparison(r).within_price_bound, true);
});

test('one known immediate side stays visible when the opposite side/full cost is unknown', () => {
  const r = result({ sell: true });
  r.quote.immediate_price_status = 'unknown';
  r.quote.immediate_debits_fixed = null;
  assert.equal(quoteComparison(r).amounts.witnessed_currency, '9007199254740993');
  assert.equal(quoteComparison(r).within_price_bound, true);
  for (const status of ['scope_denied', 'multiplayer_locked', 'build_unqualified', 'target_gone',
    'ownership_changed', 'route_invalid', 'existing_order_conflict', 'missing_decision_bound',
    'quote_unavailable', 'budget_exceeded', 'intent_expired', 'window_unavailable', 'quote_refresh_exhausted']) {
    assert.equal(classifyQuoteResult({ ...r, status }), 'failed', status);
  }
});

test('display signature is stable under object-key ordering and detects financial changes', () => {
  assert.equal(intentQuoteSignature({ b: { y: '2', x: '1' }, a: 1 }), intentQuoteSignature({ a: 1, b: { x: '1', y: '2' } }));
  assert.notEqual(intentQuoteSignature(result()), intentQuoteSignature(result({ actual: '9007199254740994' })));
});
