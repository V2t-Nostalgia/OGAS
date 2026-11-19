// Single conversation/session state shared by the AI Command workspace and the
// side drawer (contract §5.6). DOM-free; the api and clock are injected.

import { waitForJob } from '../core/api.js';
import { summarizeTick } from './execution.js';

export const CHAT_ROLES = Object.freeze(['supreme_leader', 'economy', 'diplomacy', 'military']);
export const MAX_MESSAGE = 12000;

export function mergeMessages(existing, incoming) {
  const map = new Map();
  for (const m of existing || []) if (m && m.id !== undefined) map.set(String(m.id), m);
  for (const m of incoming || []) if (m && m.id !== undefined) map.set(String(m.id), { ...(map.get(String(m.id)) || {}), ...m });
  const local = (existing || []).filter((m) => m && m.id === undefined && m.local);
  const out = [...map.values()];
  // keep optimistic local echoes only until the server returns a matching user message
  for (const l of local) {
    if (!out.some((m) => m.speaker === 'user' && m.role === l.role && m.text === l.text)) out.push(l);
  }
  return out.sort((a, b) => cmpTime(a.created_at, b.created_at) || String(a.id ?? '').localeCompare(String(b.id ?? '')));
}

function cmpTime(a, b) {
  const x = Date.parse(a || ''), y = Date.parse(b || '');
  if (Number.isNaN(x) && Number.isNaN(y)) return 0;
  if (Number.isNaN(x)) return 1;
  if (Number.isNaN(y)) return -1;
  return x - y;
}

export function validateMessage(role, text) {
  if (!CHAT_ROLES.includes(role)) return 'chat.err.role';
  const s = String(text || '').trim();
  if (!s) return 'chat.err.empty';
  if (s.length > MAX_MESSAGE) return 'chat.err.long';
  return null;
}

// Why a role cannot be addressed right now (null = can talk).
// selection: empire_selection (or overview.governance); config: empires/{id}/config (optional);
// health: empires/{id}/health (optional); linkOk: platform actions allowed.
export function chatReadiness({ countryId, selection, governance, config, health, linkOk = true, role }) {
  if (!CHAT_ROLES.includes(role)) return { ok: false, code: 'role_retired' };
  if (countryId === null || countryId === undefined) return { ok: false, code: 'no_identity' };
  if (!linkOk) return { ok: false, code: 'link_down' };
  const delegated = selection ? !!selection.manage_player : governance ? !!governance.delegated : null;
  if (delegated === false) return { ok: false, code: 'not_delegated', route: 'settings/empires' };
  if (role) {
    const errs = (health && health.config_setup_errors) || [];
    if (errs.includes(`model_not_configured:${role}`)) return { ok: false, code: 'model_not_configured', route: 'settings/empires' };
    const hr = health && health.roles && health.roles[role];
    if (hr && hr.configured === false) return { ok: false, code: 'model_not_configured', route: 'settings/empires' };
    const cr = config && config.roles && config.roles[role];
    if (cr && cr.model && !cr.model.model && !hr) return { ok: false, code: 'model_not_configured', route: 'settings/empires' };
  }
  if (delegated === null) return { ok: true, code: 'unknown_delegation' };
  return { ok: true, code: null };
}

export function createConversation({ api, countryId, now = () => Date.now(), sleep, jobIntervalMs = 1200 }) {
  let state = {
    countryId,
    messages: [],
    loaded: false,
    loading: false,
    error: null,
    job: null,          // {job_id, state, role, startedAt, finishedAt, result, error, outcome}
    lastJob: null,
    sending: false,
    sendError: null,
  };
  const listeners = new Set();
  let jobAbort = null;

  function emit() { for (const fn of [...listeners]) fn(state); }
  function update(patch) { state = { ...state, ...patch }; emit(); }

  async function load() {
    if (state.countryId === null || state.countryId === undefined) return;
    update({ loading: true });
    const res = await api.get(`empires/${state.countryId}/chat`);
    if (res.ok) update({ messages: mergeMessages(state.messages, (res.data && res.data.messages) || []), loaded: true, loading: false, error: null });
    else update({ loading: false, error: res.error });
    return res;
  }

  async function send(role, text) {
    const err = validateMessage(role, text);
    if (err) { update({ sendError: { message: err, kind: 'local' } }); return { ok: false, error: err }; }
    if (state.job && !['completed', 'failed'].includes(state.job.state)) {
      update({ sendError: { message: 'chat.err.busy', kind: 'local' } });
      return { ok: false, error: 'chat.err.busy' };
    }
    const echo = { local: true, role, speaker: 'user', text: String(text).trim(), created_at: new Date(now()).toISOString() };
    update({ sending: true, sendError: null, messages: mergeMessages(state.messages, []).concat([echo]) });
    const res = await api.post(`empires/${state.countryId}/chat`, { role, message: String(text).trim() });
    if (!res.ok) {
      update({ sending: false, sendError: res.error, messages: state.messages.filter((m) => m !== echo) });
      return res;
    }
    const data = res.data || {};
    const job = data.job ? { ...data.job, role, startedAt: now() } : null;
    update({ sending: false, job, messages: mergeMessages(state.messages.filter((m) => m !== echo), data.messages || []) });
    if (job) trackJob(job);
    return res;
  }

  async function trackJob(job) {
    if (jobAbort) jobAbort.aborted = true;
    const signal = { aborted: false };
    jobAbort = signal;
    const opts = { intervalMs: jobIntervalMs, signal, onUpdate: (j) => { if (!signal.aborted) update({ job: { ...state.job, ...j } }); } };
    if (sleep) opts.sleep = sleep;
    const res = await waitForJob(api, job, opts);
    if (signal.aborted) return;
    const finished = { ...state.job, ...(res.job || {}), finishedAt: now() };
    finished.outcome = summarizeTick(finished.result);
    if (!res.ok && res.error && res.error.kind !== 'cancelled') finished.error = finished.error || res.error;
    update({ job: finished, lastJob: finished });
    await load();
  }

  return {
    get state() { return state; },
    subscribe(fn) { listeners.add(fn); fn(state); return () => listeners.delete(fn); },
    load,
    send,
    trackJob,
    // A role's thread plus system notices that are not addressed to a department
    // (the backend files failed-job explanations under role "system").
    messagesFor(role) { return role ? state.messages.filter((m) => m.role === role || (m.speaker === 'system' && (!m.role || m.role === 'system'))) : state.messages; },
    busy() { return !!(state.sending || (state.job && !['completed', 'failed'].includes(state.job.state))); },
    setCountry(id) { if (id !== state.countryId) { if (jobAbort) jobAbort.aborted = true; state = { ...state, countryId: id, messages: [], loaded: false, job: null }; emit(); } },
    dispose() { if (jobAbort) jobAbort.aborted = true; listeners.clear(); },
  };
}
