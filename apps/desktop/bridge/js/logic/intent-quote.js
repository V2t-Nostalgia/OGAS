// Quote-only presentation. Money never passes through a binary floating point number.
export const MONEY_SCALE = 100000;
export const MAX_FIXED = (1n << 63n) - 1n;

function invalid(code) { throw new Error(code); }

export function parseFixed(value) {
  if (typeof value !== 'string' || !/^(0|[1-9][0-9]*)$/.test(value)) invalid('invalid_fixed');
  const fixed = BigInt(value);
  if (fixed > MAX_FIXED) invalid('amount_overflow');
  return fixed;
}

export function decimalToFixed(value) {
  if (typeof value !== 'string' || !/^[0-9]+(?:\.[0-9]{1,5})?$/.test(value)) invalid('invalid_amount');
  const [whole, fraction = ''] = value.split('.');
  const fixed = BigInt(whole) * BigInt(MONEY_SCALE) + BigInt(fraction.padEnd(5, '0'));
  if (fixed > MAX_FIXED) invalid('amount_overflow');
  return String(fixed);
}

export function fixedToDecimal(value) {
  const fixed = parseFixed(value);
  const whole = fixed / BigInt(MONEY_SCALE);
  const fraction = String(fixed % BigInt(MONEY_SCALE)).padStart(5, '0').replace(/0+$/, '');
  return `${whole}${fraction ? `.${fraction}` : ''}`;
}

export function parseLots(value) {
  if (typeof value !== 'string' || !/^[1-9][0-9]*$/.test(value)) invalid('invalid_lots');
  const lots = BigInt(value);
  if (lots > BigInt(Number.MAX_SAFE_INTEGER)) invalid('lots_overflow');
  return Number(lots);
}

export function orderQuantity(resource, lotsText) {
  const lots = parseLots(lotsText);
  const perLot = parseFixed(resource.quantity_per_lot_fixed);
  if (perLot === 0n) invalid('invalid_quantity');
  const total = perLot * BigInt(lots);
  if (total > MAX_FIXED) invalid('amount_overflow');
  return String(total);
}

// Only explicit player bounds: an empty field never silently becomes a reference price.
export function buildPreviewRequest(view, draft, clientMessageId) {
  if (view?.schema !== 'iag.intent_quote_view.v1' || view.mode !== 'quote_only'
      || view.write_enabled !== false || view.money_scale !== MONEY_SCALE) invalid('invalid_view');
  if (!view.availability?.available || typeof view.frame_id !== 'string' || !view.frame_id) invalid('frame_unavailable');
  if (!['market_buy_resource', 'market_sell_resource'].includes(draft.action_type)) invalid('invalid_action');
  const resource = view.resources.find((r) => r.key === draft.resource_key);
  if (!resource) invalid('missing_resource');
  const lots = parseLots(draft.lots);
  orderQuantity(resource, draft.lots);
  if (draft.amount === '' || draft.amount === null || draft.amount === undefined) invalid('missing_decision_bound');
  const amount = decimalToFixed(draft.amount);
  const currency = resource.currency_key ?? draft.currency_key;
  if (typeof currency !== 'string' || !currency.trim()) invalid('missing_currency');
  if (typeof clientMessageId !== 'string' || !clientMessageId) invalid('missing_client_message_id');
  return Object.freeze({
    frame_id: view.frame_id, client_message_id: clientMessageId,
    action_type: draft.action_type, resource_key: resource.key, lots,
    limit: Object.freeze({ currency_key: currency.trim(), amount_fixed: amount, scale: MONEY_SCALE }),
  });
}

// Compare only the witnessed whole-order immediate price, never full Native eligibility.
// In particular a seller's actual credit is not an exact-before-floor proceeds estimate.
export function quoteComparison(result) {
  const sell = result?.action_type === 'market_sell_resource';
  const quote = result?.quote;
  const amounts = (sell ? quote?.immediate_credits_fixed : quote?.immediate_debits_fixed)
    ?? (['current_engine', 'engine_no_cost'].includes(quote?.cost_status)
      ? (sell ? quote.credits_fixed : quote.debits_fixed) : null);
  const bounds = (sell ? result?.bounds?.min_credits : result?.bounds?.max_debits) ?? {};
  const checks = Object.entries(bounds).map(([currency, bound]) => {
    const actual = amounts?.[currency] ?? null;
    return {
      currency_key: currency, actual_fixed: actual, bound_fixed: bound,
      operator: sell ? '>=' : '<=',
      within: actual === null ? null : sell ? parseFixed(actual) >= parseFixed(bound) : parseFixed(actual) <= parseFixed(bound),
    };
  });
  // An additional debit currency without an upper bound cannot be called in bounds.
  const extraDebit = !sell && amounts && Object.keys(amounts).some((c) => !(c in bounds) && parseFixed(amounts[c]) > 0n);
  const within = extraDebit || checks.some((c) => c.within === false) ? false
    : !checks.length || checks.some((c) => c.within === null) ? null : true;
  return { amounts, bounds, checks, within_price_bound: within };
}

export function classifyQuoteResult(result) {
  const comparison = quoteComparison(result);
  if (['failed', 'rejected', 'cancelled', 'expired', 'conflict',
    'scope_denied', 'multiplayer_locked', 'build_unqualified', 'target_gone',
    'ownership_changed', 'route_invalid', 'existing_order_conflict', 'missing_decision_bound',
    'quote_unavailable', 'budget_exceeded', 'intent_expired',
    'window_unavailable', 'quote_refresh_exhausted'].includes(result?.status)
      || result?.comparison?.full_eligibility === false) return 'failed';
  if (result?.status === 'price_out_of_bounds') return 'out_of_bound';
  if (['failed', 'rejected'].includes(result?.phase)) return 'failed';
  if (comparison.within_price_bound === false || result?.comparison?.within_price_bound === false) return 'out_of_bound';
  // Even quoted and in-bounds is neutral, never submitted/accepted/verified.
  return comparison.within_price_bound === true ? 'quote_only' : 'unknown';
}

const REASONS = {
  window_unavailable: 'window', existing_decision_permit_required: 'window',
  existing_decision_permit_changed: 'window', existing_decision_permit_expired: 'window',
  existing_permit_pause_unavailable: 'pause', game_not_paused: 'pause',
  scope_denied: 'scope', ownership_changed: 'scope', invalid_country: 'scope',
  session_gate_held: 'binding', current_native_identity_changed: 'binding',
  current_controller_changed: 'binding', existing_permit_actor_or_timeline_changed: 'binding',
  execution_scope_or_timeline_changed: 'binding', current_execution_scope_changed: 'binding',
  action_authority_revoked: 'authority', actor_not_authorized: 'authority',
  multiplayer_locked: 'multiplayer', current_session_not_single_player: 'multiplayer',
  build_unqualified: 'runtime', current_build_or_sdk_unavailable: 'runtime',
  native_market_owner_unavailable: 'runtime', existing_native_window_required: 'runtime',
  trusted_capture_unavailable: 'runtime',
  same_date_same_country_supported_department_snapshot_required: 'snapshot',
  bound_market_rules_unavailable: 'rules', bound_market_lot_catalog_unavailable: 'rules',
  target_gone: 'target', resource_not_in_server_frame: 'target',
  intent_expired: 'expired', expired: 'expired',
  whole_order_debit_currency_unbounded: 'unbounded',
  intent_conflict: 'conflict', server_frame_not_found: 'conflict',
};
const FORM_REASONS = new Set([
  'missing_decision_bound', 'missing_currency', 'missing_resource', 'invalid_amount', 'amount_overflow',
  'invalid_lots', 'lots_overflow', 'frame_unavailable', 'invalid_quantity', 'invalid_view', 'invalid_result',
  'invalid_intent', 'chooseCurrency',
]);

export function intentQuoteReason(...codes) {
  for (const code of codes) {
    if (Object.hasOwn(REASONS, code)) return 'unavailable_' + REASONS[code];
    if (FORM_REASONS.has(code)) return code;
  }
  return null;
}

// Stable over object-key ordering. Callers sign only the fields they actually display.
export function intentQuoteSignature(value) {
  return JSON.stringify(value, (_key, item) => item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map((key) => [key, item[key]])) : item);
}
