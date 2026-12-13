// PlanBook / GameDate schedule view models over GET empires/{id}/plans
// (iag.harness.empire.v1). DOM-free. Plans are authored by departments; the
// bridge presents them and never edits, pauses or cancels plan nodes.

import { classifyTask, classifyIntent, classifyExecution, taskProgress } from './execution.js';
import { diffDays, compareGameDates, formatGameDate } from '../core/gamedate.js';

// Bridge chat roles ↔ Harness role names.
const TO_HARNESS = { supreme_leader: 'supreme' };
const FROM_HARNESS = { supreme: 'supreme_leader' };
export const harnessRole = (role) => TO_HARNESS[role] || role;
export const bridgeRole = (role) => FROM_HARNESS[role] || role;

// Read-only planning (T-013) stores current plans as `advisory`; they rank with active plans.
const STATUS_RANK = { active: 0, advisory: 0 };
const ADVICE_ACTIONS = new Set(['recommend_research', 'recommend_building', 'recommend_hold', 'recommend_move', 'conditional_review']);
export const isCurrentPlan = (status) => status === 'active' || status === 'advisory';

// Plans as cards: active first, then most recently updated.
export function planCards(inspection, receipts = []) {
  const plans = (inspection && Array.isArray(inspection.plans)) ? inspection.plans : [];
  const intents = (inspection && Array.isArray(inspection.intents)) ? inspection.intents : [];
  const intentByNode = new Map();
  for (const it of intents) {
    const k = `${it.plan_id}|${it.node_id}`;
    const prev = intentByNode.get(k);
    if (!prev || String(it.created_at || it.updated_at || '') > String(prev.created_at || prev.updated_at || '')) intentByNode.set(k, it);
  }
  const receiptsById = new Map(receipts.map(row => [row.request_id, row]));
  const receiptsByNode = new Map();
  for (const receipt of receipts) {
    const key = `${receipt.plan_id}|${receipt.node_id}`;
    const prior = receiptsByNode.get(key);
    if (!prior || String(receipt.created_at || '') > String(prior.created_at || '')) receiptsByNode.set(key, receipt);
  }
  return plans.map((item) => {
    const plan = item.plan || {};
    const rows = plan.tasks || [];
    const rejected = new Map(rows.filter((task) => task.state === 'ungrounded').map((task) => [task.node_id, task.title || task.node_id]));
    const tasks = rows.map((tk) => {
      if (rejected.has(tk.node_id)) {
        return { ...tk, tier: 'ungrounded', blockedBy: (tk.depends_on || []).filter((id) => rejected.has(id)).map((id) => rejected.get(id)) };
      }
      const key = `${item.plan_id || plan.plan_id}|${tk.node_id}`;
      const intent = intentByNode.get(key) || null;
      const political = tk.action?.action_type === 'diplomacy_action';
      const receipt = intent ? receiptsById.get(intent.intent_id) : receiptsByNode.get(key);
      const view = classifyExecution(receipt);
      const settled = !political && tk.state !== 'suggested' && (view.effect || ['failed', 'rejected', 'uncertain'].includes(view.phase))
        && (tk.state !== 'verified' || view.terminal);
      const state = settled ? view.phase : tk.state;
      // A `suggested` task is a recommendation only: no schedule row, intent or receipt exists.
      return { ...tk, state, receiptView: settled || (state === 'accepted' && view.phase === 'accepted') ? view : null, suggested: state === 'suggested',
        tier: state === 'suggested' ? 'proposal' : political && state === 'verified' ? 'recorded' : classifyTask(state), intent,
        intentTier: intent ? political && intent.state === 'verified' ? 'recorded' : classifyIntent(intent.state) : null };
    });
    return {
      role: bridgeRole(item.role || plan.role),
      plan_id: item.plan_id || plan.plan_id,
      status: item.status || 'unknown',
      updated_at: item.updated_at || null,
      title: plan.title || null,
      objective: plan.objective || null,
      summary: plan.strategy_summary || null,
      revision: plan.revision ?? null,
      observation: planObservation(inspection.recent_audit, item.plan_id || plan.plan_id, item.role || plan.role),
      advisory: item.status === 'advisory' || tasks.some((tk) => tk.suggested || ADVICE_ACTIONS.has(tk.action?.action_type)),
      tasks,
      progress: taskProgress(tasks),
    };
  }).sort((a, b) => ((STATUS_RANK[a.status] ?? 1) - (STATUS_RANK[b.status] ?? 1)) || String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
}

// The role summary between the persist and completion audit records identifies
// this PlanBook revision's pinned observation.
function planObservation(audit = [], planId, role) {
  const completed = audit.findIndex(({ event, payload }) =>
    event === 'department_plan_completed' && payload.plan_id === planId && payload.role === role);
  if (completed < 0) return null;
  let summary;
  for (const { event, payload } of audit.slice(completed + 1)) {
    if (event === 'role_summary_recorded' && payload.summary?.author_role === role) summary ??= payload.summary;
    if (event === 'plan_persisted' && payload.role === role) {
      return payload.plan_id === planId && summary ? { date: formatGameDate(summary.game_date), snapshot: summary.snapshot_id } : null;
    }
  }
  return null;
}

export function savedResearch(observation, snapshot, area) {
  const field = snapshot && observation?.snapshot_id === snapshot ? observation.domains?.research?.fields?.[area] : null;
  return {
    current: field?.current?.technology_id ?? null,
    empty: field?.slot_status === 'empty',
    candidates: Array.isArray(field?.legal_candidate_ids) ? field.legal_candidate_ids : null,
    progress: field?.current?.progress ?? null,
  };
}

// How far a GameDate lies from the current one.
export function dueInfo(due, gameDate) {
  const d = formatGameDate(due);
  if (!d) return { due: null, days: null, kind: 'none' };
  const days = gameDate ? diffDays(d, gameDate) : null;
  let kind = 'later';
  if (days === null) kind = 'unknown';
  else if (days < 0) kind = 'overdue';
  else if (days === 0) kind = 'today';
  else if (days <= 90) kind = 'soon';
  return { due: d, days, kind };
}

// The GameDate schedule as an ordered timeline with task titles resolved.
export function scheduleTimeline(inspection, gameDate) {
  const items = (inspection && Array.isArray(inspection.schedule)) ? inspection.schedule : [];
  const titles = new Map();
  const ungrounded = new Set();
  for (const item of (inspection && inspection.plans) || []) {
    for (const tk of ((item.plan || {}).tasks || [])) {
      const key = `${item.plan_id || item.plan.plan_id}|${tk.node_id}`;
      titles.set(key, tk.title || tk.objective || null);
      if (tk.state === 'ungrounded') ungrounded.add(key);
    }
  }
  return items.filter((s) => s.state !== 'ungrounded' && !ungrounded.has(`${s.plan_id}|${s.node_id}`)).map((s) => ({
    ...s,
    role: bridgeRole(s.role),
    title: titles.get(`${s.plan_id}|${s.node_id}`) || null,
    action_type: s.action && s.action.action_type ? s.action.action_type : null,
    tier: s.action?.action_type === 'diplomacy_action' && s.state === 'verified' ? 'recorded' : classifyTask(s.state),
    ...dueInfo(s.due_date, gameDate),
  })).sort((a, b) => compareGameDates(a.due, b.due) || (Number(b.priority) || 0) - (Number(a.priority) || 0));
}

// Latest assistant reply per role from the shared message store (real activity).
export function lastReplies(messages) {
  const out = {};
  for (const m of messages || []) {
    if (m.speaker !== 'assistant' || !m.role) continue;
    if (!out[m.role] || String(m.created_at) > String(out[m.role])) out[m.role] = m.created_at;
  }
  return out;
}

// Review cadence (months) of a department from the inspection config.
export function cadenceMonths(inspection, role) {
  const eff = inspection && inspection.config && inspection.config.effective_review_months;
  if (!eff) return null;
  const v = eff[harnessRole(role)];
  return Number.isFinite(Number(v)) ? Number(v) : null;
}

export function pendingCorrections(inspection) {
  return ((inspection && inspection.corrections) || []).filter((c) => c.status === 'pending').map((c) => ({ ...c, role: bridgeRole(c.role) }));
}

export function setupErrorsFor(inspectionOrHealth, role) {
  const errs = (inspectionOrHealth && inspectionOrHealth.config_setup_errors) || [];
  const hr = harnessRole(role);
  return errs.filter((e) => String(e).endsWith(`:${hr}`) || String(e).endsWith(`:${role}`));
}

