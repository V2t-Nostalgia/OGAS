// Stellaris-native game diplomacy console logic (backend contract
// `ogas.desktop.game_diplomacy.v1`). DOM-free: data shaping, quote identity,
// receipt classification and keyed reconciliation decisions live here so they
// can be tested without a renderer.

import { definitionUnavailable } from './native-definitions.js';

export const GROUP_ORDER = ['proposals', 'assignments', 'responses', 'events', 'federation', 'community',
  'situation', 'claims', 'subjects', 'wars', 'espionage'];

export function quantityValue(input, raw, system) {
  if (!raw.trim()) return undefined;
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value < input.min || value > input.max) return undefined;
  if (system && value > system.level) return undefined;
  return value;
}

export function selectorField(action) {
  return action?.picker_field ?? null;
}

export function directDiplomaticAction(action) {
  return [
    'join_galactic_community', 'leave_galactic_community',
    'change_federation_association', 'change_diplomatic_relationship',
    'end_diplomatic_agreement', 'leave_federation', 'propose_federation_law',
    'freeze_galactic_proposal', 'veto_galactic_proposal', 'borrow_galactic_diplomatic_weight',
    'negotiate_subject_agreement', 'set_espionage_operation_auto_accept',
    'offer_trade_deal', 'cancel_trade_deal', 'end_senate_session',
  ].includes(action?.action_type);
}

export function candidateScoped(action) {
  return Boolean(action?.candidate_source || selectorField(action)) || directDiplomaticAction(action);
}

export function visibleOperation(action) {
  if (['leave_federation', 'propose_federation_law'].includes(action?.action_type)) {
    return Boolean(action.candidate_source && Number.isInteger(action.target?.federation_id)
      && (action.action_type === 'leave_federation' || action.inputs?.some(input => input.name === 'law'
        && input.type === 'choice')));
  }
  return action
    && (action.action_type !== 'propose_galactic_resolution' || action.target?.target === null
      || action.inputs?.some(input => input.name === 'target' && input.type === 'choice'));
}

export const RECEIPT_STATUSES = ['sent', 'accepted', 'rejected', 'pending', 'unknown', 'confirmed', 'consumed'];

// Stable bilingual grouping; unknown future groups fall through verbatim.
export function groupKey(group) {
  return GROUP_ORDER.includes(group) ? `gdip.group.${group}` : null;
}

// Preserve the engine's words and line order without displaying its color and icon escapes.
export function gameText(value) {
  return value.replace(/[\x11§][A-Za-z0-9!]/g, '')
    .replace(/[\x13£][A-Za-z_][\w.-]*(?:\|\d+)?[\x13£]?/g, '').trim();
}

export function eventOptionReason(t, option) {
  const text = option.reason_text ? gameText(option.reason_text) : '';
  return text || t(`gdip.selectors.reason.${option.reason_code}`, {
    default: t('gdip.selectors.option_unavailable'),
  });
}

// Deterministic canonical JSON (sorted keys) for identity signatures.
export function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`;
  }
  return JSON.stringify(value === undefined ? null : value);
}

// The exact identity of a quote: which operation, with which exact merged
// target. A quote is stale the moment any part of this identity is replaced
// (input edit, scope/operation switch) or the authorization state changes.
export function quoteSignature(identity) {
  return canonical(identity);
}

export function quoteStale(quote, current) {
  if (!quote) return true;
  return quote.signature !== quoteSignature(current);
}

// HUD authorization states. Write is offered only for `granted` operations of
// a qualified backend; anything else is a hard refusal with the reason shown.
export function writeDisposition(action, { writeAllowed, stale } = {}) {
  if (stale) return { ok: false, code: 'stale' };
  if (!writeAllowed) return { ok: false, code: 'write_denied' };
  if (!action) return { ok: false, code: 'no_action' };
  if (action.authorization === 'off') return { ok: false, code: 'auth_off' };
  if (action.authorization !== 'granted') return { ok: false, code: 'auth_unavailable' };
  const eventGrant = action.action_type === 'select_event_option' && action.qualification === 'read_only';
  if (!eventGrant && action.qualification && !['edition', 'test_instance_save_confirmed', 'native_validation', 'development_build'].includes(action.qualification)) {
    return { ok: false, code: 'unqualified' };
  }
  return { ok: true, code: null };
}

// Receipt truth states: preserve the backend's distinctions exactly.
export function receiptTier(status) {
  switch (status) {
    case 'confirmed': return { tier: 'verified', labelKey: 'gdip.receipt_status.confirmed' };
    case 'consumed': return { tier: 'recorded', labelKey: 'gdip.receipt_status.consumed' };
    case 'accepted': return { tier: 'accepted', labelKey: 'gdip.receipt_status.accepted' };
    case 'sent': return { tier: 'submitted', labelKey: 'gdip.receipt_status.sent' };
    case 'pending': return { tier: 'submitted', labelKey: 'gdip.receipt_status.pending' };
    case 'rejected': return { tier: 'rejected', labelKey: 'gdip.receipt_status.rejected' };
    case 'unknown': return { tier: 'uncertain', labelKey: 'gdip.receipt_status.unknown' };
    default: return { tier: 'unknown', labelKey: 'tier.unknown' };
  }
}

// Is an operation still present with the same identity in a fresh payload?
export function findAction(data, operationId) {
  const list = data && Array.isArray(data.actions) ? data.actions : [];
  return list.find((a) => visibleOperation(a) && a.id === operationId) || null;
}

// Group operations for the roster, keeping unknown future groups at the end.
export function groupActions(actions) {
  const groups = new Map();
  for (const a of Array.isArray(actions) ? actions : []) {
    if (!a || !a.id) continue;
    const g = typeof a.group === 'string' ? a.group : 'other';
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(a);
  }
  const ordered = [...groups.keys()].sort((x, y) => {
    const ix = GROUP_ORDER.indexOf(x); const iy = GROUP_ORDER.indexOf(y);
    return (ix === -1 ? 99 : ix) - (iy === -1 ? 99 : iy) || x.localeCompare(y);
  });
  return ordered.map((g) => ({ group: g, actions: groups.get(g) }));
}

// Extract the renderable quote view out of a `native_action_query.v1` result.
// Honest fallbacks: instances[0] -> rejected[0] -> native_validation reason ->
// result reason -> nothing (caller renders localized unavailable).
export function quoteView(result) {
  const instances = result && Array.isArray(result.instances) ? result.instances : [];
  const rejected = result && Array.isArray(result.rejected) ? result.rejected : [];
  const candidate = instances[0] || rejected[0];
  const validation = candidate?.native_validation || result?.native_validation;
  const unqualified = definitionUnavailable(validation?.quote_unavailable_reason, validation?.native_reason,
    validation?.detail, validation?.reason, candidate?.detail, candidate?.reason, result?.detail, result?.reason,
    candidate?.diplomatic_quote?.eligibility_reason, candidate?.parameter_sources?.diplomatic_quote?.eligibility_reason);
  if (unqualified) return { state: 'unavailable', instanceId: null, unqualified };
  if (instances.length) {
    const inst = instances[0];
    const src = inst.parameter_sources || {};
    const nv = inst.native_validation || {};
    return {
      state: 'instance',
      instanceId: inst.instance_id || null,
      quote: src.diplomatic_quote || null,
      disclosure: (src.diplomatic_quote && src.diplomatic_quote.effect_disclosure) || src.effect_disclosure || null,
      reason: nv.native_reason || null,
      parameters: inst.parameters || null,
      raw: inst,
    };
  }
  if (rejected.length) {
    const rej = rejected[0];
    const nv = rej.native_validation || {};
    const quote = rej.diplomatic_quote || null;
    return {
      state: 'rejected',
      instanceId: null,
      quote,
      disclosure: (quote && quote.effect_disclosure) || rej.effect_disclosure || null,
      reason: (nv && nv.native_reason) || (nv && nv.reason) || rej.reason || (quote && quote.eligibility_reason) || null,
      parameters: rej.target || rej.parameters || null,
      raw: rej,
    };
  }
  const topReason = result && typeof result.reason === 'string' ? result.reason : null;
  return { state: 'empty', instanceId: null, quote: null, disclosure: null, reason: topReason, parameters: null, raw: result || null };
}

// Acceptance summary: `current_engine` total + factors, `not_applicable`,
// `unknown`. Numeric zero is a real total, never treated as missing.
export function acceptanceView(quote) {
  if (!quote) return null;
  const a = quote.acceptance;
  if (!a || typeof a !== 'object') return null;
  if (a.status === 'current_engine') {
    return { status: 'current_engine', total: typeof a.total === 'number' ? a.total : null, factors: Array.isArray(a.factors) ? a.factors.filter((f) => typeof f === 'string' && f.trim()) : [] };
  }
  if (a.status === 'not_applicable') return { status: 'not_applicable', total: null, factors: [] };
  return { status: 'unknown', total: null, factors: [] };
}

// Keeping an unchanged node in place also keeps keyboard focus and CSS animations.
export function reconcileKeyed(container, items) {
  const kept = new Set();
  const previous = new Map([...container.children].map(node => [node.dataset.reconKey, node]));
  let cursor = container.firstElementChild;
  for (const { key, sig, render } of items) {
    const old = previous.get(String(key));
    const node = old?.dataset.reconSig === sig ? old : render();
    if (node !== old) {
      node.dataset.reconKey = String(key);
      node.dataset.reconSig = sig;
    }
    if (node !== cursor) container.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
    kept.add(node);
  }
  for (const old of previous.values()) if (!kept.has(old)) old.remove();
}
