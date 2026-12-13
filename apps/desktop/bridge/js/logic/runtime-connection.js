import { isTerminalJob, waitForJob } from '../core/api.js';
import { revocationText, roomLockText } from './execution.js';

export function needsRuntimeCheck(session) {
  return session?.reason === 'Current native authority unavailable' && !session.read_only_planning
    && !session.sticky_locked && !session.autonomy_revocation_reason;
}

export function runtimeLabel(t, session) {
  const room = roomLockText(t, session?.multiplayer_guard, session?.sticky_locked || session?.autonomy_revocation_reason);
  if (room) return room;
  if (session?.autonomy_revocation_reason) return revocationText(t, session.autonomy_revocation_reason);
  if (session?.sticky_locked) return t('execution.grant.multiplayer_locked');
  if (needsRuntimeCheck(session)) return t('set.native_recovery');
  return session?.write_allowed ? t('set.native_confirmed') : session?.reason || '—';
}

// Only the user can request a connection. If a slow request is still running,
// recheck its existing job instead of queuing another connection behind it.
export function runtimeConnector({ api, store, t, data }, sleep) {
  let pending;
  return async () => {
    const failure = key => ({ ok: false, error: { message: t(key) } });
    const status = store.get('status').data;
    const sessionId = status?.session?.session_id;
    if (pending && pending.sessionId !== sessionId) pending = null;
    let job = pending?.job || status?.jobs?.find(j => j.kind === 'connect_game' && !isTerminalJob(j.state));
    if (!job) {
      const result = await api.post('connect', {}, { timeoutMs: 10000 });
      if (!result.ok) {
        data.refresh('status');
        return result.error.kind === 'transport' ? failure('set.connection_failed') : result;
      }
      job = result.data.job;
    }
    const done = await waitForJob(api, job, { intervalMs: 1000, maxPolls: 5, pollTimeoutMs: 2500, sleep });
    data.refresh('status');
    if (done.error?.kind === 'timeout') {
      pending = { sessionId, job };
      return failure('set.connection_pending');
    }
    pending = null;
    if (!done.ok) return failure('set.connection_failed');
    const session = done.job.result?.session;
    const current = store.get('status').data?.session;
    if ((current?.multiplayer_guard?.room_state && !current.multiplayer_guard.write_allowed) || current?.autonomy_revocation_reason) return { ok: false, error: { message: runtimeLabel(t, current) } };
    if (session?.sticky_locked) return failure('execution.grant.multiplayer_locked');
    if (!session?.write_allowed) return failure('set.native_recovery');
    return { ok: true, data: done.job.result };
  };
}
