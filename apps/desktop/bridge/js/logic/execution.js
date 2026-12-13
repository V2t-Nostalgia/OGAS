// Execution-phase classification across truth tiers (contract §1.2, §5.3, §5.6–5.8). DOM-free.

// Visual tiers used throughout the bridge.
export const TIER = Object.freeze({
  RESPONSE: 'response', PROPOSAL: 'proposal', SUBMITTED: 'submitted', ACCEPTED: 'accepted',
  VERIFIED: 'verified', RECORDED: 'recorded', UNCERTAIN: 'uncertain', FAILED: 'failed',
  REJECTED: 'rejected', CANCELLED: 'cancelled', DEFERRED: 'deferred', PLANNED: 'planned', UNGROUNDED: 'ungrounded', UNKNOWN: 'unknown',
});

export const TIER_TONE = Object.freeze({
  response: 'neutral', proposal: 'plan', planned: 'plan', submitted: 'pending', accepted: 'pending',
  verified: 'ok', recorded: 'recorded', uncertain: 'uncertain', failed: 'alert', rejected: 'alert',
  cancelled: 'muted', deferred: 'caution', ungrounded: 'caution', unknown: 'muted',
});

export const TIER_GLYPH = Object.freeze({
  response: '◇', proposal: '▣', planned: '▢', submitted: '↗', accepted: '◐', verified: '●', recorded: '◆',
  uncertain: '?', failed: '✕', rejected: '✕', cancelled: '–', deferred: '…', ungrounded: '!', unknown: '·',
});

const HOLD_KEYS = new Map([
  ['game_not_paused', 'dept.state.waiting_pause'],
  ['decision_window_unavailable', 'platform.error.decision_window'],
  ['multiplayer_autonomy_unavailable', 'platform.error.decision_window'],
  ['multiplayer_locked', 'execution.grant.multiplayer_locked'],
  ['multiplayer_autonomy_revoked', 'execution.grant.multiplayer_locked'],
  ['campaign_mismatch', 'execution.hold.campaign_mismatch'],
  ['campaign_identity_required', 'execution.grant.campaign_identity_required'],
  ['Autonomous domain action requires an explicit execution grant.', 'execution.grant.player_required'],
  ['edition_action_unavailable', 'execution.grant.edition_action_unavailable'],
  ['adapter_required', 'execution.grant.adapter_required'],
  ['read_only', 'execution.grant.read_only'],
  ['governance_required', 'execution.grant.governance_required'],
  ['single_player_required', 'execution.grant.single_player_required'],
]);

// Room evidence is descriptive only. It cannot authorize a write.
export function roomLockText(t, guard, revoked) {
  if (!['controlled', 'uncontrolled', 'unknown'].includes(guard?.room_state)) return null;
  const key = 'launch.room.';
  const why = guard.room_state === 'controlled' ? null
    : t(key + guard.room_reason, { default: t(key + 'incomplete') });
  const waiting = guard.room_state === 'controlled' && !guard.write_allowed && !guard.sticky_locked && !revoked;
  return [t(key + (waiting ? 'waiting' : guard.room_state)), why,
    (guard.sticky_locked || revoked) && t(key + 'sticky'),
    guard.room_state !== 'controlled' && t(key + 'help')].filter(Boolean).join(' ');
}

// The game may have restarted since this OGAS process lost autonomy.
export function revocationText(t, reason) {
  if (!reason) return null;
  const key = reason === 'multiplayer_host_attempt' ? 'host'
    : ['multiplayer_join_attempt', 'multiplayer_connect_attempt', 'multiplayer_matchmaking_connect'].includes(reason) ? 'join' : 'other';
  return t('execution.revoked.locked', { reason: t(`execution.revoked.${key}`) });
}

export function revokedFailureText(t, error, current) {
  if (typeof error !== 'string') return null;
  const [code, detail] = error.split(':', 2);
  if (code === 'multiplayer_autonomy_revoked') return revocationText(t, detail?.trim() || current || code);
  return current && [current, 'multiplayer_locked', 'multiplayer_autonomy_unavailable'].includes(code)
    ? revocationText(t, current) : null;
}

export function executionHoldKey(reason) {
  return HOLD_KEYS.get(typeof reason === 'string' ? reason.split(':', 1)[0] : null) || null;
}

export function jobExecutionHoldKey(job) {
  if (job.result?.state === 'rules_pending') {
    return job.result.reason === 'failed' ? 'chat.job.rules_deferred_failed' : 'chat.job.rules_deferred';
  }
  if (job.result?.state === 'autonomy_blocked') {
    return executionHoldKey(job.result.reason) || 'platform.error.decision_window';
  }
  return executionHoldKey(job.error);
}

const RAW_TO_PHASE = {
  dispatching: 'submitted', submitted: 'submitted', pending: 'submitted',
  provisional_pending_save: 'accepted', execution_observed: 'accepted', pending_save: 'accepted', accepted: 'accepted',
  confirmed_by_live_read: 'verified', confirmed_by_packet: 'verified', confirmed_by_save: 'verified', confirmed_domain_state: 'verified',
  effect_refuted_by_save: 'failed', rejected_before_post: 'rejected',
  discarded_after_revalidation: 'cancelled',
  uncertain: 'uncertain', rejected: 'rejected', failed: 'failed', cancelled: 'cancelled',
};
const RAW_TO_VTIER = { confirmed_by_live_read: 'live_read', confirmed_by_packet: 'packet', confirmed_by_save: 'save', effect_refuted_by_save: 'save', confirmed_domain_state: 'domain_state' };

export function phaseFromRaw(raw) { return RAW_TO_PHASE[raw] || null; }

export function mergeMismatchText(t, evidence) {
  if (evidence?.verified !== false || evidence.reason !== 'fleet_merge_reversed') return null;
  const { expected, observed: { after } } = evidence;
  return t('execution.receipt.fleet_merge_reversed', {
    source: expected.fleet_id, target: expected.target_fleet_id,
    sourceCount: after.source.length, targetCount: after.destination.length,
  });
}

// Classify a bridge/executions record.
export function classifyExecution(rec) {
  if (!rec) return { phase: 'unknown', tier: TIER.UNKNOWN, terminal: false, effect: false, labelKey: 'tier.unknown' };
  let phase = rec.phase || phaseFromRaw(rec.raw_state) || 'unknown';
  if (!['submitted', 'accepted', 'verified', 'uncertain', 'failed', 'rejected', 'cancelled'].includes(phase)) phase = 'unknown';
  const vtier = rec.verification_tier || RAW_TO_VTIER[rec.raw_state] || null;
  let tier = phase;
  let labelKey = `tier.${phase}`;
  if (phase === 'verified') {
    if (vtier === 'domain_state') { tier = TIER.RECORDED; labelKey = 'tier.recorded'; }
    else if (vtier === 'live_read') labelKey = 'execution.receipt.confirmed_by_live_read';
    else if (vtier === 'packet') labelKey = 'tier.verified_packet';
    else if (vtier === 'save') labelKey = 'tier.verified_save';
  }
  const saveLabel = {
    provisional_pending_save: 'execution.receipt.pending_save',
    confirmed_by_save: 'execution.receipt.confirmed_by_save',
    effect_refuted_by_save: 'execution.receipt.effect_refuted_by_save',
    rejected_before_post: 'execution.receipt.rejected_before_post',
    discarded_after_revalidation: 'execution.receipt.discarded_after_revalidation',
  }[rec.raw_state];
  if ((rec.plan_id || rec.save_evidence) && saveLabel) labelKey = saveLabel;
  const progress = phase === 'accepted' && rec.save_evidence?.verified !== false &&
    ({ order_recorded: 'queued', construction_in_progress: 'building' })[rec.save_evidence?.effect_stage];
  if (progress) labelKey = `execution.receipt.${progress}`;
  if (rec.action_type === 'select_event_option' && rec.raw_state === 'confirmed_by_save') {
    labelKey = 'execution.receipt.event_choice_saved';
  }
  const response = vtier !== 'live_read' && rec.save_evidence?.response_status;
  if (['sent', 'accepted', 'consumed', 'rejected'].includes(response)) labelKey = `gdip.receipt_status.${response}`;
  return {
    phase, tier, vtier, labelKey,
    ...(progress && { progressNote: 'execution.receipt.check_completion' }),
    terminal: ['verified', 'failed', 'rejected', 'cancelled'].includes(phase),
    effect: phase === 'verified' && ['packet', 'save', 'live_read'].includes(vtier)
      && rec.native_effect_verified !== false && rec.effect_scope !== 'galaxy_meeting',
    needsInspection: phase === 'uncertain',
    tone: TIER_TONE[tier],
  };
}

// Revocation remains available after a gate closes. The backend validates scope again.
export function canChangeDesktopGrant(execution, action, online) {
  if (action.capability?.qualification === 'read_only') return false;
  return action.granted || (online && !execution.reason && action.supported);
}

export function desktopGrantGroups(execution) {
  if (execution.groups) return execution.groups.filter(group => group.actions.length);
  const groups = new Map();
  for (const action of execution.actions) {
    if (!groups.has(action.role)) {
      groups.set(action.role, { department: action.role, name_key: `role.${action.role}`, actions: [] });
    }
    groups.get(action.role).actions.push(action);
  }
  return [...groups.values()];
}

export function desktopGrantText(t, action, locale) {
  const localized = action.text?.[locale];
  const qualification = action.capability?.qualification || (action.supported ? 'edition' : 'adapter_unsupported');
  const description = t(action.description_key || '', { default: localized?.description || action.description || '' });
  const risk = action.risk_class && t(`execution.grant.risk.${action.risk_class}`);
  return {
    label: t(action.name_key || `execution.action.${action.action_type}`, {
      default: localized?.name || action.name || action.label || t('execution.grant.unnamed_action'),
    }),
    help: [description, risk, t(`execution.grant.qualification.${qualification}`),
      action.capability?.price_evidence_pending && t('execution.grant.price_evidence_pending'),
      action.capability?.quote_totals_pending && t('execution.grant.quote_totals_pending')].filter(Boolean).join(' · '),
  };
}

export function desktopActionLabel(t, execution, actionType, locale, fallback) {
  const row = execution?.actions?.find(action => action.action_type === actionType);
  const label = row?.text?.[locale]?.name || row?.name || row?.label;
  const catalogName = row?.name_key && label ? t(row.name_key, { default: label }) : label;
  return t(`execution.action.${actionType}`, { default: catalogName || fallback });
}

const QUOTED = new Set(['quoted', 'current_engine', 'current_engine_total']);

function costState(status, amounts) {
  const entries = amounts && !Array.isArray(amounts) && typeof amounts === 'object' ? Object.entries(amounts) : [];
  if (status === 'engine_no_cost') return { key: 'execution.cost.none', entries: [] };
  if (QUOTED.has(status) && entries.length && entries.every(([, value]) => Number.isFinite(value))) {
    return { key: null, entries };
  }
  return { key: 'execution.cost.unknown', entries: [] };
}

export function archiveTargetText(t, target, before) {
  if (!Number.isInteger(target?.exhibit_id) || !target.expected_specimen_key) return '';
  const item = before?.item;
  const parts = [t('execution.archive.specimen', { id: target.exhibit_id })];
  if (item?.exhibit_id === target.exhibit_id && item.specimen_key === target.expected_specimen_key
      && ['displayed', 'storage'].includes(item.location)) {
    parts.push(t(`execution.archive.${item.location}`));
  }
  if (typeof target.enabled === 'boolean') parts.push(t(target.enabled ? 'execution.archive.enable' : 'execution.archive.disable'));
  return parts.join(' · ');
}

export function quoteCostRows(source, actionType) {
  if (actionType === 'sell_specimen' || source?.credit_status != null) {
    const credit = source?.credit_native_fixed;
    const scale = source?.credit_scale;
    const known = source?.credit_status === 'current_engine' && Number.isSafeInteger(scale) && scale > 0
      && credit && typeof credit === 'object' && !Array.isArray(credit)
      && Object.values(credit).every(value => Number.isSafeInteger(value) && value >= 0);
    const sale = { label: 'execution.cost.sale', key: known ? null : 'execution.cost.sale_unknown',
      entries: known ? Object.entries(credit).map(([resource, value]) => [resource, value / scale]) : [] };
    if (known && !sale.entries.length) sale.key = 'execution.cost.sale_none';
    return [{ label: 'execution.cost.label', ...costState(source?.price_status, source?.price) }, sale];
  }
  if (!source) return [];
  const monthly = Object.hasOwn(source, 'monthly_upkeep') || Object.hasOwn(source, 'monthly_upkeep_status');
  if (Object.hasOwn(source, 'refund') || Object.hasOwn(source, 'refund_status')) {
    const knownEmpty = (status, value) => QUOTED.has(status) && value && typeof value === 'object'
      && !Array.isArray(value) && !Object.keys(value).length;
    const upfront = knownEmpty(source.price_status, source.price) ? 'engine_no_cost' : source.price_status;
    const refund = costState(source.refund_status, source.refund);
    if (knownEmpty(source.refund_status, source.refund)) refund.key = 'execution.cost.refund_none';
    else if (refund.key) refund.key = 'execution.cost.refund_unknown';
    return [
      { label: 'execution.cost.upfront', ...costState(upfront, source.price) },
      { label: 'execution.cost.refund', ...refund },
    ];
  }
  if (!monthly && (!source.price_status || source.price_status === 'not_quoted')) return [];
  if (source.price_basis === 'per_ship_expected_debit') {
    const expected = costState(source.price_status, source.price);
    const rows = [{ label: 'execution.cost.expected_debit', ...expected }];
    if (source.price_differs_from_game_ui && !expected.key) {
      const displayed = costState('current_engine', source.engine_display_price);
      if (!displayed.key) rows.push({ label: 'execution.cost.game_aggregate', ...displayed });
    }
    return rows;
  }
  const schedule = source.price_schedule;
  const singleDueNow = schedule?.order_count === 1 && schedule.queued_count === 0;
  const priceRows = schedule ? [
    { label: singleDueNow ? 'execution.cost.total_due_now' : 'execution.cost.total',
      ...costState(source.price_status, source.price) },
    ...(schedule.order_count > 1 ? [{ label: 'execution.cost.unit',
      ...costState('current_engine', schedule.unit) }] : []),
    ...(!singleDueNow ? [{ label: 'execution.cost.due_now',
      ...costState('current_engine', schedule.due_now) }] : []),
    ...(schedule.queued_count > 0 ? [{ label: 'execution.cost.due_on_start',
      ...costState('current_engine', schedule.due_on_start) }] : []),
  ] : [
    { label: monthly ? 'execution.cost.upfront' : 'execution.cost.label',
      ...costState(source.price_status, source.price) },
  ];
  return [
    ...priceRows,
    ...(monthly ? [{ label: 'execution.cost.monthly',
      ...costState(source.monthly_upkeep_status, source.monthly_upkeep) }] : []),
  ];
}

export function saveEffectStageKey(evidence, actionType) {
  if (actionType === 'repair_fleet' && evidence?.effect_stage === 'order_recorded') {
    return 'execution.receipt.repair_order_recorded';
  }
  return {
    order_recorded: 'execution.receipt.order_recorded',
    construction_in_progress: 'execution.receipt.construction_in_progress',
    construction_completed: 'execution.receipt.construction_completed',
  }[evidence?.effect_stage];
}

// PlanBook intent states.
export function classifyIntent(state) {
  const map = { prepared: 'planned', submitting: 'submitted', accepted: 'accepted', verified: 'verified', rejected: 'rejected', failed: 'failed', uncertain: 'uncertain', deferred: 'deferred' };
  return map[state] || 'unknown';
}

// Plan task states.
export function classifyTask(state) {
  const map = { planned: 'planned', claimed: 'submitted', accepted: 'accepted', verified: 'verified', rejected: 'rejected', failed: 'failed', uncertain: 'uncertain', correction_required: 'deferred', cancelled: 'cancelled', ungrounded: 'ungrounded' };
  return map[state] || 'unknown';
}

export function taskProgress(tasks) {
  const list = Array.isArray(tasks) ? tasks : [];
  const counted = list.filter((t) => !['cancelled', 'suggested', 'ungrounded'].includes(t.state));
  const done = counted.filter((t) => t.state === 'verified').length;
  const accepted = counted.filter((t) => t.state === 'accepted').length;
  const failed = counted.filter((t) => ['failed', 'rejected'].includes(t.state)).length;
  const uncertain = counted.filter((t) => t.state === 'uncertain').length;
  return { total: counted.length, done, accepted, failed, uncertain };
}

// Military command states → ladder tier ("accepted is not arrived; arrival is not control").
export function classifyCommand(state) {
  switch (state) {
    case 'DESIRED': case 'RESERVED': return 'planned';
    case 'ACCEPTED': case 'ACCEPTED_PENDING': return 'accepted';
    case 'ARRIVED': return 'arrived';
    case 'REJECTED': return 'rejected';
    case 'FAILED': return 'failed';
    case 'UNKNOWN': return 'uncertain';
    case 'CANCELLED': case 'ORPHANED': return 'cancelled';
    default: return 'unknown';
  }
}

// Turn a chat job's tick result into tiered outcome rows. Each row:
// {tier, role?, text?, count?, items?}
export function summarizeTick(result, receipts = [], intents = []) {
  const rows = [];
  if (!result || typeof result !== 'object') return rows;
  for (const r of arr(result.role_responses)) {
    if (r && (r.message || r.text)) rows.push({ tier: TIER.RESPONSE, role: r.role || null, text: String(r.message || r.text) });
  }
  const planned = arr(result.planned_roles);
  if (planned.length) rows.push({ tier: TIER.PROPOSAL, roles: planned, count: planned.length });
  const byId = new Map(receipts.map(receipt => [receipt.request_id, receipt]));
  const actionByIntent = new Map(intents.map(intent => [intent.intent_id, intent.request?.action_type]));
  const groups = new Map();
  const isPolitical = v => v?.evidence?.effect_scope === 'galaxy_meeting' || v?.effect_scope === 'galaxy_meeting';
  const work = new Map();
  for (const row of arr(result.submitted)) work.set(row?.intent_id || row?.request_id || Symbol(), {
    row, tier: row?.accepted === true ? TIER.ACCEPTED : TIER.SUBMITTED,
  });
  for (const row of arr(result.verified)) work.set(row?.intent_id || row?.request_id || Symbol(), {
    row, tier: row?.verified === true ? (isPolitical(row) ? TIER.RECORDED : TIER.VERIFIED) : TIER.UNCERTAIN,
  });
  for (const [id, { row, tier: original }] of work) {
    const receipt = byId.get(id);
    const view = classifyExecution(receipt);
    const useReceipt = view.tier !== TIER.UNKNOWN && !isPolitical(row);
    const tier = useReceipt ? view.tier : original;
    const labelKey = useReceipt ? view.labelKey : null;
    const key = labelKey || tier;
    if (!groups.has(key)) groups.set(key, { tier, ...(labelKey && { labelKey }),
      ...(useReceipt && view.progressNote && { progressNote: view.progressNote }), count: 0, items: [] });
    const group = groups.get(key);
    const source = describeItem(row);
    const actionType = receipt?.action_type || actionByIntent.get(id) || row?.action_type;
    group.items.push({ ...source, ...(actionType && { actionType }), ...(useReceipt && { detail: null }) });
    group.count++;
  }
  const order = [TIER.SUBMITTED, TIER.ACCEPTED, TIER.RECORDED, TIER.VERIFIED, TIER.UNCERTAIN, TIER.REJECTED, TIER.FAILED, TIER.CANCELLED];
  rows.push(...[...groups.values()].sort((a, b) => order.indexOf(a.tier) - order.indexOf(b.tier)));
  const deferred = arr(result.deferred);
  const noGrant = 'Autonomous domain action requires an explicit execution grant.';
  const denied = deferred.filter((d) => d?.reason === noGrant);
  if (denied.length) rows.push({ tier: TIER.REJECTED, kind: 'pre_submission_grant',
    count: denied.length, items: denied.map((d) => ({ label: d.action_type, detailKey: 'execution.grant.player_required' })) });
  const waiting = deferred.filter((d) => d?.reason !== noGrant);
  if (waiting.length) rows.push({ tier: TIER.DEFERRED, count: waiting.length,
    items: waiting.map((d) => {
      const reason = d?.reason || d?.code;
      const detailKey = executionHoldKey(reason);
      return detailKey ? { label: d.action_type, detailKey } : { label: reason || 'deferred', detail: d?.detail ? String(d.detail) : null };
    }) });
  const corrections = arr(result.corrections);
  if (corrections.length) rows.push({ tier: TIER.DEFERRED, kind: 'corrections', count: corrections.length, items: corrections.map(describeItem) });
  const errors = arr(result.errors);
  if (errors.length) rows.push({ tier: TIER.FAILED, count: errors.length, items: errors.map((e) => {
    const raw = typeof e === 'string' ? e : JSON.stringify(e);
    return /\b(?:rate limited|rate_limit(?:ed|_exceeded))\b/i.test(raw)
      ? { detailKey: 'outcome.model_rate_limited', technicalDetail: raw } : { label: raw };
  }) });
  for (const trigger of arr(result.diplomacy_triggers)) {
    const tier = trigger.status === 'held' ? TIER.FAILED : trigger.planning ? TIER.PROPOSAL : TIER.DEFERRED;
    rows.push({ tier, count: 1, items: [{ label: trigger.trigger_id, detail: trigger.error || trigger.status || null }] });
  }
  return rows;
}

function describeItem(x) {
  if (!x || typeof x !== 'object') return { label: String(x) };
  const label = x.action_type || x.action || x.kind || x.node_id;
  const detail = x.error || x.reason || x.detail || x.summary || null;
  return { label: label ? String(label) : null, detail: detail ? String(detail) : null, request_id: x.request_id || null, accepted: x.accepted };
}

function arr(v) { return Array.isArray(v) ? v : []; }
