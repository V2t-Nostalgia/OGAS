// PlanBook / GameDate schedule view models over GET empires/{id}/plans
// (iag.harness.empire.v1). DOM-free. Plans are authored by departments; the
// bridge presents them and never edits, pauses or cancels plan nodes.

import { classifyTask, classifyIntent, taskProgress } from './execution.js';
import { diffDays, compareGameDates, formatGameDate } from '../core/gamedate.js';

// Bridge chat roles ↔ Harness role names.
const TO_HARNESS = { supreme_leader: 'supreme' };
const FROM_HARNESS = { supreme: 'supreme_leader' };
export const harnessRole = (role) => TO_HARNESS[role] || role;
export const bridgeRole = (role) => FROM_HARNESS[role] || role;

const STATUS_RANK = { active: 0 };

// Plans as cards: active first, then most recently updated.
export function planCards(inspection) {
  const plans = (inspection && Array.isArray(inspection.plans)) ? inspection.plans : [];
  const intents = (inspection && Array.isArray(inspection.intents)) ? inspection.intents : [];
  const intentByNode = new Map();
  for (const it of intents) {
    const k = `${it.plan_id}|${it.node_id}`;
    const prev = intentByNode.get(k);
    if (!prev || String(it.updated_at || '') > String(prev.updated_at || '')) intentByNode.set(k, it);
  }
  return plans.map((item) => {
    const plan = item.plan || {};
    const tasks = (plan.tasks || []).map((tk) => {
      const intent = intentByNode.get(`${item.plan_id || plan.plan_id}|${tk.node_id}`) || null;
      const political = tk.action?.action_type === 'diplomacy_action';
      return { ...tk, tier: political && tk.state === 'verified' ? 'recorded' : classifyTask(tk.state), intent,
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
      tasks,
      progress: taskProgress(plan.tasks),
    };
  }).sort((a, b) => ((STATUS_RANK[a.status] ?? 1) - (STATUS_RANK[b.status] ?? 1)) || String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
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
  for (const item of (inspection && inspection.plans) || []) {
    for (const tk of ((item.plan || {}).tasks || [])) titles.set(`${item.plan_id || (item.plan || {}).plan_id}|${tk.node_id}`, tk.title || tk.objective || null);
  }
  return items.map((s) => ({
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

