// Single conversation/session state shared by the AI Command workspace and the
// side drawer (contract §5.6). DOM-free; the api and clock are injected.

import { isTerminalJob, waitForJob } from '../core/api.js';
import { executionHoldKey, revokedFailureText, summarizeTick } from './execution.js';
import { messageText } from '../core/messages.js';
import { rulesIndexBlocksPlans } from './rules-index.js';

export const CHAT_ROLES = Object.freeze(['supreme_leader', 'economy', 'diplomacy', 'military']);
export const MAX_MESSAGE = 12000;

export function mergeMessages(existing, incoming) {
  const map = new Map();
  for (const m of existing || []) if (m && m.id !== undefined) map.set(String(m.id), m);
  const existingIds = new Set(map.keys());
  for (const m of incoming || []) if (m && m.id !== undefined) map.set(String(m.id), { ...(map.get(String(m.id)) || {}), ...m });
  const local = (existing || []).filter((m) => m && m.id === undefined && m.local);
  const out = [...map.values()];
  const clientIds = new Set(out.filter(m => m.client_message_id).map(m => m.client_message_id));
  const newUsers = out.filter((m) => m.speaker === 'user' && !m.client_message_id && !existingIds.has(String(m.id)));
  // A historical identical message must not consume a later send's local echo.
  // Each genuinely new server message can adopt just one echo.
  for (const l of local) {
    if (l.client_message_id) {
      if (!clientIds.has(l.client_message_id)) out.push(l);
      continue;
    }
    const match = newUsers.findIndex((m) => m.role === l.role && m.text === l.text);
    if (match < 0) out.push(l); else newUsers.splice(match, 1);
  }
  return out.sort((a, b) => cmpTime(a.created_at, b.created_at)
    || (Number.isFinite(Number(a.id)) && Number.isFinite(Number(b.id)) ? Number(a.id) - Number(b.id)
      : String(a.id ?? '').localeCompare(String(b.id ?? ''))));
}

function cmpTime(a, b) {
  const x = Date.parse(a || ''), y = Date.parse(b || '');
  if (Number.isNaN(x) && Number.isNaN(y)) return 0;
  if (Number.isNaN(x)) return 1;
  if (Number.isNaN(y)) return -1;
  return x - y;
}

export function chatDelivery(t, job, attemptError, revoked) {
  const lock = revokedFailureText(t, attemptError?.payload?.error || job?.error || job?.result?.reason, revoked);
  if (lock) return lock;
  if (attemptError?.kind === 'transport') return t('chat.delivery.send_unconfirmed');
  if (attemptError) {
    const hold = executionHoldKey(attemptError.payload?.error);
    return t('chat.delivery.send_refused', { reason: hold ? t(hold) : attemptError.message });
  }
  return job ? messageText(t, job._messages?.error,
    t(`chat.delivery.${job.pollError ? 'poll_lost' : job.state}`)) : '';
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
export function chatReadiness({ countryId, selection, governance, config, health, session, rulesIndex, linkOk = true, role }) {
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
  const execution = session?.desktop_execution;
  if (execution && !session.read_only_planning) {
    if (execution.reason) return { ok: false, code: execution.reason, messageKey: executionHoldKey(execution.reason) || 'platform.error.decision_window' };
    if (execution.paused !== true) return { ok: false, code: 'pause_game', messageKey: 'dept.state.waiting_pause' };
    if (session.write_allowed === false) return { ok: false, code: 'window_unavailable' };
  }
  if (rulesIndexBlocksPlans(rulesIndex)) return { ok: false, code: 'rules_pending',
    messageKey: rulesIndex.stage === 'failed' ? 'rules.index.failed' : 'rules.index.queued' };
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
    jobs: [],          // Accepted requests retain independent identity and tracking.
    lastJob: null,
    sending: false,
    sendRole: null,
    sendError: null,
  };
  const listeners = new Set();
  const trackers = new Map();
  let generation = 0;
  let disposed = false;

  function emit() { for (const fn of [...listeners]) fn(state); }
  function update(patch) { state = { ...state, ...patch }; emit(); }

  function rememberJob(incoming) {
    const previous = state.jobs.find((j) => j.job_id === incoming.job_id);
    // A quiet status poll may have started before a more recent terminal poll.
    if (previous && isTerminalJob(previous.state) && !isTerminalJob(incoming.state)) return previous;
    const job = { ...previous, ...incoming, pollError: incoming.pollError ?? null };
    const serverStart = Date.parse(job.started_at || job.created_at || '');
    job.startedAt = Number.isFinite(serverStart) ? serverStart : previous?.startedAt ?? now();
    if (isTerminalJob(job.state)) {
      const serverEnd = Date.parse(job.finished_at || '');
      job.finishedAt = Number.isFinite(serverEnd) ? serverEnd : previous?.finishedAt ?? now();
      job.outcome = summarizeTick(job.result);
    }
    if (previous && JSON.stringify(previous) === JSON.stringify(job)) return previous;
    const jobs = previous ? state.jobs.map((j) => j.job_id === job.job_id ? job : j) : [...state.jobs, job];
    const messages = mergeMessages(state.messages, job.reply_message ? [job.reply_message] : []).map((m) => {
      if (m.id === job.user_message_id) return { ...m, job_id: job.job_id };
      if (m.id === job.reply_message_id) return { ...m, job_id: job.job_id, reply_to: job.user_message_id };
      return m;
    });
    const terminal = isTerminalJob(job.state) && (!previous || !isTerminalJob(previous.state));
    update({ jobs, messages, job: jobs.find((j) => !isTerminalJob(j.state)) || jobs.at(-1) || null,
      ...(terminal ? { lastJob: job } : {}) });
    return job;
  }

  async function load() {
    if (state.countryId === null || state.countryId === undefined) return;
    const scope = generation;
    update({ loading: true });
    const res = await api.get(`empires/${state.countryId}/chat`);
    if (disposed || scope !== generation) return res;
    if (res.ok) {
      update({ messages: mergeMessages(state.messages, (res.data && res.data.messages) || []), loaded: true, loading: false, error: null });
      syncJobs(res.data?.jobs);
    }
    else update({ loading: false, error: res.error });
    return res;
  }

  async function send(role, text) {
    const err = validateMessage(role, text);
    if (err) { update({ sendError: { message: err, kind: 'local' } }); return { ok: false, error: err }; }
    if (state.sending) {
      update({ sendError: { message: 'chat.err.busy', kind: 'local', role } });
      return { ok: false, error: 'chat.err.busy' };
    }
    const client_message_id = globalThis.crypto.randomUUID();
    const echo = { local: true, role, speaker: 'user', client_message_id, text: String(text).trim(),
      created_at: new Date(now()).toISOString() };
    const scope = generation;
    update({ sending: true, sendRole: role, sendError: null, messages: mergeMessages(state.messages, []).concat([echo]) });
    const res = await api.post(`empires/${state.countryId}/chat`, { role, message: echo.text, client_message_id });
    if (disposed || scope !== generation) return res;
    if (!res.ok) {
      update({ sending: false, sendRole: null, sendError: { ...res.error, role },
        messages: state.messages.map(m => m === echo ? { ...m, delivery_error: res.error } : m) });
      if (res.error.kind === 'transport') load();
      return res;
    }
    const data = res.data || {};
    const job = data.job ? { ...data.job, role, user_message_id: data.job.user_message_id ?? data.user_message?.id } : null;
    update({ sending: false, sendRole: null, messages: mergeMessages(state.messages.filter((m) => m !== echo),
      [...(data.messages || []), ...(data.user_message ? [data.user_message] : [])]) });
    if (job) trackJob(job);
    return res;
  }

  function trackJob(job) {
    if (trackers.has(job.job_id)) return trackers.get(job.job_id).promise;
    job = rememberJob(job);
    if (isTerminalJob(job.state)) return Promise.resolve({ ok: job.state === 'completed', job });
    const signal = { aborted: false };
    const tracker = { signal, promise: null };
    trackers.set(job.job_id, tracker);
    const opts = { intervalMs: jobIntervalMs, signal,
      onUpdate: (j) => { if (!signal.aborted) rememberJob({ ...j, job_id: job.job_id }); },
      onPollError: (error) => { if (!signal.aborted) rememberJob({ job_id: job.job_id, pollError: error }); },
    };
    if (sleep) opts.sleep = sleep;
    tracker.promise = (async () => {
      try {
        const res = await waitForJob(api, job, opts);
        if (signal.aborted) return res;
        const current = state.jobs.find((j) => j.job_id === job.job_id);
        rememberJob({ ...current, ...(res.job || {}),
          ...(!isTerminalJob(res.job?.state) && res.error ? { pollError: res.error } : {}) });
        await load();
        return res;
      } finally { trackers.delete(job.job_id); }
    })();
    return tracker.promise;
  }

  function syncJobs(jobs) {
    for (const job of jobs || []) {
      if (job.kind !== 'chat' || String(job.country_id) !== String(state.countryId)) continue;
      const remembered = rememberJob(job);
      if (!isTerminalJob(remembered.state)) trackJob(remembered);
    }
  }

  return {
    get state() { return state; },
    subscribe(fn) { listeners.add(fn); fn(state); return () => listeners.delete(fn); },
    load,
    send,
    trackJob,
    syncJobs,
    // A role's thread plus system notices that are not addressed to a department
    // (the backend files failed-job explanations under role "system").
    messagesFor(role) { return role ? state.messages.filter((m) => m.role === role || (m.speaker === 'system' && (!m.role || m.role === 'system'))) : state.messages; },
    busy() { return !!(state.sending || state.jobs.some((j) => !isTerminalJob(j.state))); },
    setCountry(id) { if (id !== state.countryId) {
      generation++; for (const tracker of trackers.values()) tracker.signal.aborted = true; trackers.clear();
      update({ countryId: id, messages: [], loaded: false, loading: false, job: null, jobs: [], lastJob: null,
        sending: false, sendRole: null, sendError: null, error: null });
    } },
    dispose() { disposed = true; generation++; for (const tracker of trackers.values()) tracker.signal.aborted = true; trackers.clear(); listeners.clear(); },
  };
}
