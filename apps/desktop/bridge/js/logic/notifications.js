// Event center model + transient toast lifecycle (contract §5.4, §7). DOM-free.
//
// Invariant: nothing in this module ever changes an event's read/acknowledged state.
// Expiry moves a toast into the event center visually; the event stays unread.

export const SEVERITY_RANK = Object.freeze({ info: 0, notice: 1, warning: 2, critical: 3 });

export const DEFAULT_DURATIONS = Object.freeze({ info: 6000, notice: 8000, warning: 12000, critical: Infinity });

export function isToastWorthy(event, { minSeverity = 'notice' } = {}) {
  if (!event || event.read || event.acknowledged) return false;
  if (event.requires_attention) return true;
  return (SEVERITY_RANK[event.severity] ?? 0) >= (SEVERITY_RANK[minSeverity] ?? 1);
}

// --- Event center ---------------------------------------------------------
export function createEventCenter() {
  const bySeq = new Map();
  const latestByRequest = new Map();
  const receiptKey = e => ['execution_finished', 'execution_uncertain'].includes(e.kind) && e.refs?.request_id;
  let latestSeq = null;
  let historyThrough = null;

  return {
    // Merge a GET events response. Returns newly-seen events (sorted by seq).
    ingest(resp, retire = () => {}) {
      const fresh = [];
      for (const ev of (resp && Array.isArray(resp.events) ? resp.events : [])) {
        if (ev == null || ev.seq === undefined) continue;
        const key = receiptKey(ev);
        if (key) {
          const older = latestByRequest.get(key);
          if (older > ev.seq) continue;
          if (older != null && older < ev.seq) {
            bySeq.delete(older);
            retire(older);
          }
          latestByRequest.set(key, ev.seq);
        }
        const prev = bySeq.get(ev.seq);
        if (!prev) fresh.push(ev);
        // server is authoritative for read/ack flags
        bySeq.set(ev.seq, { ...(prev || {}), ...ev });
      }
      const ls = resp && resp.latest_seq;
      if (ls !== undefined && ls !== null && (latestSeq === null || ls > latestSeq)) latestSeq = ls;
      for (const ev of fresh) if (latestSeq === null || ev.seq > latestSeq) latestSeq = ev.seq;
      historyThrough ??= resp?.history_through ?? latestSeq;
      return fresh.filter(ev => bySeq.has(ev.seq)).sort((a, b) => a.seq - b.seq);
    },
    isLive(event) { return event.seq > historyThrough; },
    // Apply server-confirmed flag changes after an explicit read/ack call succeeded.
    applyRead(seqs) { for (const s of seqs) { const e = bySeq.get(s); if (e) bySeq.set(s, { ...e, read: true }); } },
    applyReadThrough(through) { for (const [s, e] of bySeq) if (s <= through) bySeq.set(s, { ...e, read: true }); },
    applyAck(seq) { const e = bySeq.get(seq); if (e) bySeq.set(seq, { ...e, acknowledged: true, read: true }); },
    get latestSeq() { return latestSeq; },
    get(seq) { return bySeq.get(seq) || null; },
    list({ category = null, unreadOnly = false } = {}) {
      return [...bySeq.values()]
        .filter((e) => (!category || e.category === category) && (!unreadOnly || !e.read))
        .sort((a, b) => b.seq - a.seq);
    },
    counts() {
      let unread = 0, attention = 0, critical = 0;
      for (const e of bySeq.values()) {
        if (!e.read) unread++;
        if (e.requires_attention && !e.acknowledged) attention++;
        if (e.severity === 'critical' && !e.acknowledged) critical++;
      }
      return { unread, attention, critical, total: bySeq.size };
    },
  };
}

// --- Toast queue -----------------------------------------------------------
// Pure state machine driven by explicit `now` timestamps.
export function createToastQueue({ maxVisible = 3, minGapMs = 1400, durations = DEFAULT_DURATIONS, maxQueue = 6 } = {}) {
  const queue = [];          // waiting events
  const visible = [];        // {id, event, durationMs, remainingMs, startedAt, pausedAt, persistent}
  let lastShownAt = -Infinity;
  let overflow = 0;          // events not toasted because of rate limiting (they remain in the center)

  function durationFor(ev) {
    if (ev.severity === 'critical') return Infinity;
    return Number(durations[ev.severity] ?? durations.notice ?? 8000);
  }

  return {
    offer(event) {
      if (!isToastWorthy(event)) return false;
      if (visible.some((v) => v.id === event.seq) || queue.some((q) => q.seq === event.seq)) return false;
      if (queue.length >= maxQueue) {
        // Rate limit: drop the least severe waiting toast (it stays unread in the event center).
        queue.sort((a, b) => (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0));
        const dropped = queue.pop();
        overflow++;
        if ((SEVERITY_RANK[dropped.severity] ?? 0) > (SEVERITY_RANK[event.severity] ?? 0)) { queue.push(dropped); return false; }
      }
      queue.push(event);
      return true;
    },

    // Advance time. Returns {shown:[toast], expired:[toast]}.
    tick(now) {
      const expired = [];
      for (let i = visible.length - 1; i >= 0; i--) {
        const v = visible[i];
        if (v.persistent || v.pausedAt !== null) continue;
        const remaining = v.durationMs - (now - v.startedAt);
        v.remainingMs = Math.max(0, remaining);
        if (remaining <= 0) { visible.splice(i, 1); expired.push({ ...v, reason: 'expired' }); }
      }
      const shown = [];
      while (queue.length && visible.length < maxVisible && now - lastShownAt >= minGapMs) {
        // highest severity first, then oldest
        queue.sort((a, b) => ((SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0)) || (a.seq - b.seq));
        const ev = queue.shift();
        const d = durationFor(ev);
        const toast = { id: ev.seq, event: ev, durationMs: d, remainingMs: d, startedAt: now, pausedAt: null, persistent: !Number.isFinite(d) };
        visible.push(toast);
        shown.push(toast);
        lastShownAt = now;
      }
      return { shown, expired };
    },

    pause(id, now) {
      const v = visible.find((x) => x.id === id);
      if (v && v.pausedAt === null && !v.persistent) { v.pausedAt = now; v.remainingMs = Math.max(0, v.durationMs - (now - v.startedAt)); }
    },
    resume(id, now) {
      const v = visible.find((x) => x.id === id);
      if (v && v.pausedAt !== null) {
        // shift the start so the remaining time is preserved
        v.startedAt += now - v.pausedAt;
        v.pausedAt = null;
      }
    },
    // Player closed the toast (or opened it). Not a read/ack.
    close(id) {
      const i = visible.findIndex((x) => x.id === id);
      if (i >= 0) return { ...visible.splice(i, 1)[0], reason: 'closed' };
      const q = queue.findIndex((x) => x.seq === id);
      if (q >= 0) queue.splice(q, 1);
      return null;
    },
    // Event got read/acknowledged elsewhere: drop its toast.
    resolve(id) {
      const q = queue.findIndex((x) => x.seq === id);
      if (q >= 0) queue.splice(q, 1);
      const i = visible.findIndex((x) => x.id === id);
      return i >= 0 ? { ...visible.splice(i, 1)[0], reason: 'resolved' } : null;
    },
    progress(id, now) {
      const v = visible.find((x) => x.id === id);
      if (!v) return null;
      if (v.persistent) return 1;
      const elapsed = v.pausedAt !== null ? v.pausedAt - v.startedAt : now - v.startedAt;
      return Math.max(0, Math.min(1, 1 - elapsed / v.durationMs));
    },
    visible: () => visible.map((v) => ({ ...v })),
    pending: () => queue.length,
    get overflow() { return overflow; },
    resetOverflow() { overflow = 0; },
  };
}

// Where an event leads in the bridge (hash route), or null when it has no dedicated place.
export function eventRoute(ev) {
  if (!ev) return null;
  const c = ev.category;
  const role = ev.refs && ev.refs.role;
  if (c === 'diplomacy') return '#/diplomacy';
  if (c === 'military') return '#/military';
  if (c === 'department' || c === 'execution') return role ? `#/command/${role}` : '#/command';
  if (c === 'system' && ev.kind === 'config_error') return '#/settings/empires';
  if (c === 'system' && ev.kind === 'job_failed') return role ? `#/command/${role}` : null;
  return null;
}
