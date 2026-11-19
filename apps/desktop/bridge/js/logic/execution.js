// Execution-phase classification across truth tiers (contract §1.2, §5.3, §5.6–5.8). DOM-free.

// Visual tiers used throughout the bridge.
export const TIER = Object.freeze({
  RESPONSE: 'response', PROPOSAL: 'proposal', SUBMITTED: 'submitted', ACCEPTED: 'accepted',
  VERIFIED: 'verified', RECORDED: 'recorded', UNCERTAIN: 'uncertain', FAILED: 'failed',
  REJECTED: 'rejected', CANCELLED: 'cancelled', DEFERRED: 'deferred', PLANNED: 'planned', UNKNOWN: 'unknown',
});

export const TIER_TONE = Object.freeze({
  response: 'neutral', proposal: 'plan', planned: 'plan', submitted: 'pending', accepted: 'pending',
  verified: 'ok', recorded: 'recorded', uncertain: 'uncertain', failed: 'alert', rejected: 'alert',
  cancelled: 'muted', deferred: 'caution', unknown: 'muted',
});

export const TIER_GLYPH = Object.freeze({
  response: '◇', proposal: '▣', planned: '▢', submitted: '↗', accepted: '◐', verified: '●', recorded: '◆',
  uncertain: '?', failed: '✕', rejected: '✕', cancelled: '–', deferred: '…', unknown: '·',
});

const RAW_TO_PHASE = {
  dispatching: 'submitted', submitted: 'submitted', pending: 'submitted',
  provisional_pending_save: 'accepted', execution_observed: 'accepted', pending_save: 'accepted', accepted: 'accepted',
  confirmed_by_packet: 'verified', confirmed_by_save: 'verified', confirmed_domain_state: 'verified',
  uncertain: 'uncertain', rejected: 'rejected', failed: 'failed', cancelled: 'cancelled',
};
const RAW_TO_VTIER = { confirmed_by_packet: 'packet', confirmed_by_save: 'save', confirmed_domain_state: 'domain_state' };

export function phaseFromRaw(raw) { return RAW_TO_PHASE[raw] || null; }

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
    else if (vtier === 'packet') labelKey = 'tier.verified_packet';
    else if (vtier === 'save') labelKey = 'tier.verified_save';
  }
  return {
    phase, tier, vtier, labelKey,
    terminal: ['verified', 'failed', 'rejected', 'cancelled'].includes(phase),
    effect: phase === 'verified' && ['packet', 'save'].includes(vtier)
      && rec.native_effect_verified !== false && rec.effect_scope !== 'galaxy_meeting',
    needsInspection: phase === 'uncertain',
    tone: TIER_TONE[tier],
  };
}

// PlanBook intent states.
export function classifyIntent(state) {
  const map = { prepared: 'planned', submitting: 'submitted', accepted: 'accepted', verified: 'verified', rejected: 'rejected', failed: 'failed', uncertain: 'uncertain', deferred: 'deferred' };
  return map[state] || 'unknown';
}

// Plan task states.
export function classifyTask(state) {
  const map = { planned: 'planned', claimed: 'submitted', accepted: 'accepted', verified: 'verified', rejected: 'rejected', failed: 'failed', uncertain: 'uncertain', correction_required: 'deferred', cancelled: 'cancelled' };
  return map[state] || 'unknown';
}

export function taskProgress(tasks) {
  const list = Array.isArray(tasks) ? tasks : [];
  const counted = list.filter((t) => t.state !== 'cancelled');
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
export function summarizeTick(result) {
  const rows = [];
  if (!result || typeof result !== 'object') return rows;
  for (const r of arr(result.role_responses)) {
    if (r && (r.message || r.text)) rows.push({ tier: TIER.RESPONSE, role: r.role || null, text: String(r.message || r.text) });
  }
  const planned = arr(result.planned_roles);
  if (planned.length) rows.push({ tier: TIER.PROPOSAL, roles: planned, count: planned.length });
  const submitted = arr(result.submitted);
  const accepted = submitted.filter((s) => s && s.accepted === true);
  const notAccepted = submitted.filter((s) => !s || s.accepted !== true);
  if (notAccepted.length) rows.push({ tier: TIER.SUBMITTED, count: notAccepted.length, items: notAccepted.map(describeItem) });
  if (accepted.length) rows.push({ tier: TIER.ACCEPTED, count: accepted.length, items: accepted.map(describeItem) });
  const verified = arr(result.verified);
  const isPolitical = v => v?.evidence?.effect_scope === 'galaxy_meeting' || v?.effect_scope === 'galaxy_meeting';
  const political = verified.filter(v => v?.verified === true && isPolitical(v));
  if (political.length) rows.push({ tier: TIER.RECORDED, count: political.length, items: political.map(describeItem) });
  const vOk = verified.filter((v) => v?.verified === true && !isPolitical(v));
  const vFail = verified.filter((v) => v?.verified !== true);
  if (vOk.length) rows.push({ tier: TIER.VERIFIED, count: vOk.length, items: vOk.map(describeItem) });
  if (vFail.length) rows.push({ tier: TIER.UNCERTAIN, count: vFail.length, items: vFail.map(describeItem) });
  const deferred = arr(result.deferred);
  if (deferred.length) rows.push({ tier: TIER.DEFERRED, count: deferred.length, items: deferred.map((d) => ({ label: (d && (d.reason || d.code)) || 'deferred', detail: d && d.detail ? String(d.detail) : null })) });
  const corrections = arr(result.corrections);
  if (corrections.length) rows.push({ tier: TIER.DEFERRED, kind: 'corrections', count: corrections.length, items: corrections.map(describeItem) });
  const errors = arr(result.errors);
  if (errors.length) rows.push({ tier: TIER.FAILED, count: errors.length, items: errors.map((e) => ({ label: typeof e === 'string' ? e : JSON.stringify(e) })) });
  for (const trigger of arr(result.diplomacy_triggers)) {
    const tier = trigger.status === 'held' ? TIER.FAILED : trigger.planning ? TIER.PROPOSAL : TIER.DEFERRED;
    rows.push({ tier, count: 1, items: [{ label: trigger.trigger_id, detail: trigger.error || trigger.status || null }] });
  }
  return rows;
}

function describeItem(x) {
  if (!x || typeof x !== 'object') return { label: String(x) };
  const label = x.action_type || x.action || x.kind || x.request_id || x.node_id || 'item';
  const detail = x.error || x.reason || x.detail || x.summary || null;
  return { label: String(label), detail: detail ? String(detail) : null, request_id: x.request_id || null, accepted: x.accepted };
}

function arr(v) { return Array.isArray(v) ? v : []; }
