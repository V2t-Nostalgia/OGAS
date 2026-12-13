// Platform HTTP API client over window.ogasDesktop.backend.request. DOM-free.
// Never throws for backend errors; returns {ok, data} | {ok:false, error}.
import { localizePresentation, messageText } from './messages.js';

export const ERROR_KINDS = ['no_bridge', 'unavailable', 'validation', 'internal', 'transport', 'unknown'];

export function normalizeError(error, fallbackMessage = 'Request failed') {
  if (!error) return { message: fallbackMessage, status: null, payload: null, kind: 'unknown' };
  if (typeof error === 'string') error = { message: error };
  const payloadMsg = error.payload && (error.payload.error || error.payload.message);
  const message = String(error.message || payloadMsg || fallbackMessage);
  const status = Number.isFinite(error.status) ? error.status : null;
  let kind = 'unknown';
  if (/unknown platform operation/i.test(message) || /unknown platform operation/i.test(String(payloadMsg || '')) || status === 404) kind = 'unavailable';
  else if (status === 400) kind = 'validation';
  else if (status === 503 || (status && status >= 500)) kind = 'internal';
  else if (['BACKEND_UNAVAILABLE', 'BACKEND_TIMEOUT'].includes(error.code) || status === 0 || /ECONNREFUSED|fetch failed|network|timeout|timed out|not ready/i.test(message)) kind = 'transport';
  return { message: payloadMsg && payloadMsg !== message ? `${message} — ${payloadMsg}` : message, status, payload: error.payload ?? null, kind };
}

export function createApi(desktop, { onResult, t } = {}) {
  const backend = desktop && desktop.backend;
  const last = new Map(); // path → last raw response (Developer Mode inspection)

  async function request(path, { method = 'GET', body, timeoutMs } = {}) {
    const full = path.startsWith('/api/platform/') ? path : `/api/platform/${path.replace(/^\/+/, '')}`;
    if (!backend || typeof backend.request !== 'function') {
      return { ok: false, error: { message: t ? t('platform.api.unavailable') : 'Desktop bridge API unavailable (window.ogasDesktop.backend)', status: null, payload: null, kind: 'no_bridge' } };
    }
    let res;
    try {
      const req = { path: full, method };
      if (body !== undefined) req.body = body;
      if (timeoutMs) req.timeoutMs = timeoutMs;
      res = await backend.request(req);
    } catch (e) {
      res = { ok: false, error: { message: String((e && e.message) || e), status: 0 } };
    }
    let out;
    if (res && res.ok) out = { ok: true, data: res.data };
    else out = { ok: false, error: normalizeError(res && res.error) };
    const issueToken = method === 'POST' && /^\/api\/platform\/byoa\/tokens\/?(?:\?|$)/.test(full);
    if (!issueToken && !full.startsWith('/api/platform/developer/empires')) {
      last.set(`${method} ${full.replace(/\?.*$/, '')}`, { at: Date.now(), path: full, method, body, result: out });
    }
    if (out.ok && /^\/api\/platform\/(bridge\/|identity(?:\/|\?|$)|events(?:\/|\?|$)|jobs\/|empires\/\d+\/chat(?:\?|$))/.test(full)) {
      out = { ...out, data: localizePresentation(out.data, t) };
    } else if (!out.ok && t) {
      const descriptor = out.error.payload?.error_message;
      out = { ...out, error: { ...out.error, diagnostic: out.error.message, message: messageText(t, descriptor, out.error.message) } };
    }
    if (onResult && !issueToken) try { onResult(full, method, out); } catch { /* observer errors are not request errors */ }
    return out;
  }

  return {
    t,
    request,
    get: (path, opts) => request(path, { ...opts, method: 'GET' }),
    post: (path, body, opts) => request(path, { ...opts, method: 'POST', body: body ?? {} }),
    lastResponses: () => [...last.values()].sort((a, b) => b.at - a.at),
  };
}

// Poll a job until completed/failed. Resolves {ok, job} where job.state is terminal,
// or {ok:false, error} on transport failure / cancellation.
export async function waitForJob(api, job, { intervalMs = 1200, onUpdate, onPollError, signal, sleep = defaultSleep, maxPolls = Infinity, pollTimeoutMs } = {}) {
  const text = (key, fallback) => api.t ? api.t(key) : fallback;
  if (!job || !job.job_id) return { ok: false, error: { message: text('platform.api.no_job', 'No job returned by backend'), kind: 'unknown' } };
  let current = job;
  let polls = 0;
  while (!isTerminalJob(current.state)) {
    if (signal && signal.aborted) return { ok: false, error: { message: text('platform.api.cancelled', 'cancelled'), kind: 'cancelled' }, job: current };
    if (polls++ >= maxPolls) return { ok: false, error: { message: text('platform.api.poll_limit', 'job poll limit reached'), kind: 'timeout' }, job: current };
    await sleep(intervalMs);
    if (signal?.aborted) break;
    const res = await api.get(`jobs/${encodeURIComponent(current.job_id)}`, pollTimeoutMs ? { timeoutMs: pollTimeoutMs } : undefined);
    if (!res.ok) {
      if (res.error.kind === 'transport') {
        onPollError?.(res.error);
        continue;
      }
      return { ok: false, error: res.error, job: current };
    }
    current = res.data && res.data.job ? res.data.job : res.data;
    if (onUpdate) onUpdate(current);
  }
  if (signal?.aborted) return { ok: false, error: { message: text('platform.api.cancelled', 'cancelled'), kind: 'cancelled' }, job: current };
  if (current.state === 'cancelled') return { ok: false, job: current, error: { kind: 'cancelled', message: current.error || text('platform.api.cancelled', 'Cancelled') } };
  return { ok: current.state === 'completed', job: current,
    error: current.state === 'completed' ? undefined
      : normalizeError(current.error || text('platform.api.job_failed', 'Job failed')) };
}

export function isTerminalJob(state) { return ['completed', 'failed', 'cancelled'].includes(state); }

function defaultSleep(ms) { return new Promise((r) => setTimeout(r, ms)); }
