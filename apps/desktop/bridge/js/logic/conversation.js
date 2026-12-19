// The empire's ministers as live agent sessions. One store per empire holds the
// timelines of all four roles: persisted items, what is streaming right now,
// queued inputs and the marks of how turns ended. A single long-poll loop on
// `agent/events` feeds everything; on a reset the transcripts are reloaded
// (they carry the live, already-streamed text) and the new cursor continues.
// DOM-free; the api is injected.

export const CHAT_ROLES = Object.freeze(['supreme_leader', 'economy', 'diplomacy', 'military']);
export const MAX_MESSAGE = 12000;
const WAIT_SECONDS = 25;
const TURN_ENDS = ['turn.completed', 'turn.failed', 'turn.interrupted'];

export function validateMessage(role, text) {
  if (!CHAT_ROLES.includes(role)) return 'chat.err.role';
  const s = String(text || '').trim();
  if (!s) return 'chat.err.empty';
  if (s.length > MAX_MESSAGE) return 'chat.err.long';
  return null;
}

function emptyRoleState() {
  return {
    entries: [],          // ordered timeline: {key, item?|event?, streaming?, endMark?}
    itemKeys: new Map(),  // item_id -> entry key (dedup across transcript and live events)
    loaded: false,
    loading: false,
    error: null,
    running: null,        // input_id of the input whose turn is in progress
    queued: [],           // [{input_id, text, kind, at}]
    sessionId: null,
    lastAgentAt: null,    // newest agent_message timestamp (roster "replied")
    unread: false,
    echo: null,           // the post-in-flight optimistic copy {text, at, input_id?, error?}
  };
}

function itemKey(item) { return `item:${item.item_id}`; }

// Order a transcript: items in stored order; each ended turn's mark is attached
// to the last item of its own turn (or appended alone when the turn wrote nothing).
function transcriptEntries(data) {
  const entries = [];
  const itemKeys = new Map();
  const lastIndexByTurn = new Map();
  for (const item of data.items || []) {
    const key = itemKey(item);
    itemKeys.set(item.item_id, key);
    entries.push({ key, item, event: null, streaming: false });
    if (item.turn_id) lastIndexByTurn.set(item.turn_id, entries.length - 1);
  }
  const handoffs = new Map();
  for (const mark of data.turns || []) {
    if (mark.type === 'review.handoff') {
      const idx = lastIndexByTurn.get(mark.turn_id);
      if (idx !== undefined) handoffs.set(idx, mark);
      continue;
    }
    if (!TURN_ENDS.includes(mark.type) || mark.type === 'turn.completed') continue;
    const endMark = { type: mark.type, turn_id: mark.turn_id, at: mark.at, error: mark.error };
    const idx = lastIndexByTurn.get(mark.turn_id);
    if (idx !== undefined) entries[idx].endMark = endMark;
    else entries.push({ key: `mark:${mark.type}:${mark.turn_id}`, item: null, event: endMark, streaming: false });
  }
  for (const [idx, event] of [...handoffs].sort(([a], [b]) => b - a)) {
    entries.splice(idx + 1, 0, { key: 'handoff:' + event.turn_id, event, streaming: false });
  }
  return { entries, itemKeys };
}

export function createConversation({ api, countryId, waitSeconds = WAIT_SECONDS }) {
  const roles = {};
  for (const role of CHAT_ROLES) roles[role] = emptyRoleState();
  let cursor = 0;
  let epoch = null;
  let booted = false;
  let polling = false;
  let stopped = true;
  let connectivityError = null;
  const viewedRoles = new Set();
  const listeners = new Set();

  function snapshot() { return { roles, connectivityError, lastReplies: lastReplies() }; }
  function emit() { const snap = snapshot(); for (const fn of [...listeners]) fn(snap); }

  function lastReplies() {
    const out = {};
    for (const role of CHAT_ROLES) if (roles[role].lastAgentAt) out[role] = roles[role].lastAgentAt;
    return out;
  }

  function isToolRunning(item) { return item && item.item_type === 'tool_call' && !Object.hasOwn(item, 'ok'); }

  function upsertItem(role, item, { streaming = false, delta = null } = {}) {
    const st = roles[role];
    const key = itemKey(item);
    const existing = st.itemKeys.get(item.item_id);
    if (existing !== undefined) {
      const entry = st.entries.find((e) => e.key === existing);
      if (!entry) return null;
      if (delta !== null) entry.item = { ...entry.item, text: (entry.item.text || '') + delta };
      else entry.item = { ...entry.item, ...item };
      entry.streaming = streaming || isToolRunning(entry.item);
      if (entry.item.item_type !== 'tool_call' && entry.item.streaming !== true) entry.streaming = false;
      return entry;
    }
    const entry = { key, item, event: null, streaming: streaming || isToolRunning(item) };
    st.itemKeys.set(item.item_id, key);
    st.entries.push(entry);
    return entry;
  }

  function applyTranscript(role, data) {
    const st = roles[role];
    const { entries, itemKeys } = transcriptEntries(data);
    const live = data.live || {};
    const liveIds = new Set((live.items || []).map((i) => i.item_id));
    for (const item of live.items || []) {
      const key = itemKey(item);
      const existingKey = itemKeys.get(item.item_id);
      if (existingKey !== undefined) {
        const entry = entries.find((e) => e.key === existingKey);
        if (entry) {
          // The persisted copy of an in-flight item lags the live text; prefer whichever is longer.
          const text = (item.text || '').length >= ((entry.item && entry.item.text) || '').length ? item.text : entry.item.text;
          entry.item = { ...entry.item, ...item, text };
          entry.streaming = true;
        }
      } else if (!itemKeys.has(item.item_id)) {
        itemKeys.set(item.item_id, key);
        entries.push({ key, item: { ...item }, event: null, streaming: true });
      }
    }
    for (const entry of entries) {
      if (!entry.item) continue;
      if (liveIds.has(entry.item.item_id)) entry.streaming = true;
      else if (entry.item.item_type === 'tool_call') entry.streaming = !Object.hasOwn(entry.item, 'ok') && entry.item.turn_id === live.turn_id;
      else entry.streaming = false;
    }
    st.entries = entries;
    st.itemKeys = itemKeys;
    st.running = data.running || null;
    st.queued = data.queued || [];
    st.sessionId = data.session_id;
    st.loaded = true;
    st.loading = false;
    st.error = null;
    const lastAgent = [...(data.items || [])].reverse().find((i) => i.item_type === 'agent_message');
    if (lastAgent && lastAgent.at) st.lastAgentAt = lastAgent.at;
    return { liveEpoch: live.epoch, liveCursor: live.cursor };
  }

  async function loadRole(role) {
    const st = roles[role];
    st.loading = true;
    const res = await api.get(`empires/${countryId}/chat?role=${role}`);
    if (stopped) return res;
    if (res.ok) {
      const { liveEpoch, liveCursor } = applyTranscript(role, res.data || {});
      if (epoch === null || liveEpoch === epoch) {
        epoch = liveEpoch ?? epoch;
        cursor = Math.max(cursor, liveCursor ?? cursor);
      }
    } else {
      st.loading = false;
      st.error = res.error;
    }
    return res;
  }

  async function loadAll() {
    connectivityError = null;
    await Promise.all(CHAT_ROLES.map((role) => loadRole(role)));
    emit();
  }

  async function boot() {
    if (booted) {
      // A transcript that failed to load is retried on the next start() call;
      // roles already loaded keep their streamed state untouched.
      if (!stopped) {
        const missing = CHAT_ROLES.filter((role) => !roles[role].loaded && !roles[role].loading);
        if (missing.length) { await Promise.all(missing.map((role) => loadRole(role))); emit(); }
      }
      return;
    }
    booted = true;
    stopped = false;
    await loadAll();
    pollLoop();
  }

  function backoffMs(failures) { return Math.min(15000, 600 * 2 ** Math.min(failures, 4)); }

  async function resync() {
    const previousEpoch = epoch;
    epoch = null;
    await loadAll();
    if (epoch === null) epoch = previousEpoch;
  }

  async function pollLoop() {
    if (polling) return;
    polling = true;
    let failures = 0;
    while (!stopped) {
      const path = `empires/${countryId}/agent/events?after=${cursor}${epoch ? `&epoch=${epoch}` : ''}&wait=${waitSeconds}`;
      const res = await api.get(path, { timeoutMs: Math.min(170000, (waitSeconds + 15) * 1000) });
      if (stopped) break;
      if (!res.ok) {
        failures += 1;
        connectivityError = res.error;
        emit();
        await new Promise((r) => setTimeout(r, backoffMs(failures)));
        if (stopped) break;
        // Transcripts that never loaded retry alongside the event stream.
        const missing = CHAT_ROLES.filter((role) => !roles[role].loaded && !roles[role].loading);
        if (missing.length) { await Promise.all(missing.map((role) => loadRole(role))); emit(); }
        // The cursor may be stale after repeated transport failures; resync everything.
        if (failures >= 5) { await resync(); failures = 0; }
        continue;
      }
      const hadError = connectivityError !== null;
      connectivityError = null;
      failures = 0;
      const data = res.data || {};
      epoch = data.epoch ?? epoch;
      cursor = data.cursor ?? cursor;
      if (data.reset) { await resync(); continue; }
      if ((data.events || []).length) applyEvents(data.events);
      if ((data.events || []).length || hadError) emit();
    }
    polling = false;
  }

  function endOfTurnEntries(st, turnId) {
    for (const entry of st.entries) {
      if (entry.streaming && entry.item && entry.item.turn_id === turnId) entry.streaming = false;
    }
  }

  function lastItemIndexOfTurn(st, turnId) {
    for (let i = st.entries.length - 1; i >= 0; i--) {
      if (st.entries[i].item && st.entries[i].item.turn_id === turnId) return i;
    }
    return -1;
  }

  function addMark(st, event) {
    st.entries.push({ key: `mark:${event.type}:${event.seq ?? `${event.turn_id}:${event.at || ''}`}`, item: null, event, streaming: false });
  }

  function applyEvents(events) {
    for (const event of events || []) {
      const role = event.role;
      if (!role || !roles[role]) continue;
      const st = roles[role];
      // A retrying banner belongs to one attempt only; the next event of that turn retires it.
      if (event.type !== 'turn.retrying') {
        const last = st.entries.at(-1);
        if (last && last.event && last.event.type === 'turn.retrying' && last.event.turn_id === event.turn_id) st.entries.pop();
      }
      switch (event.type) {
        case 'input.queued': {
          if (!st.queued.some((q) => q.input_id === event.input_id)) {
            st.queued = [...st.queued, { input_id: event.input_id, text: event.text, kind: event.kind, at: event.at }];
          }
          break;
        }
        case 'turn.started': {
          // The input this turn serves left the queue.
          const served = event.input_id || st.queued[0]?.input_id;
          if (served) st.running = served;
          st.queued = st.queued.filter((q) => q.input_id !== served);
          break;
        }
        case 'turn.retrying': {
          addMark(st, { type: 'turn.retrying', turn_id: event.turn_id, at: event.at, error: event.error, delay_seconds: event.delay_seconds, seq: event.seq });
          break;
        }
        case 'turn.completed':
        case 'turn.failed':
        case 'turn.interrupted': {
          endOfTurnEntries(st, event.turn_id);
          st.running = null;
          if (event.type === 'turn.completed') break; // a normal end needs no mark of its own
          const endMark = { type: event.type, turn_id: event.turn_id, at: event.at, error: event.error };
          const idx = lastItemIndexOfTurn(st, event.turn_id);
          if (idx >= 0) st.entries[idx].endMark = endMark;
          else addMark(st, { ...endMark, seq: event.seq });
          break;
        }
        case 'item.started': {
          const item = { item_id: event.item_id, item_type: event.item_type, turn_id: event.turn_id, text: '', streaming: true };
          if (event.item_type === 'tool_call') {
            delete item.text;
            item.name = event.name;
            item.arguments = event.arguments;
          }
          upsertItem(role, item, { streaming: true });
          break;
        }
        case 'item.delta': {
          const key = st.itemKeys.get(event.item_id);
          if (key !== undefined) upsertItem(role, { item_id: event.item_id, item_type: event.item_type, turn_id: event.turn_id }, { streaming: true, delta: event.delta });
          else upsertItem(role, { item_id: event.item_id, item_type: event.item_type, turn_id: event.turn_id, text: event.delta, streaming: true }, { streaming: true });
          break;
        }
        case 'item.completed': {
          const item = { ...event.item, turn_id: event.item.turn_id ?? event.turn_id, at: event.at };
          delete item.streaming;
          if (item.item_type === 'user_message' && item.kind === 'user' && st.echo && st.echo.text === item.text) st.echo = null;
          if (item.item_type === 'agent_message' && item.at) st.lastAgentAt = item.at;
          upsertItem(role, item, { streaming: false });
          break;
        }
        case 'review.handoff':
        case 'context.compacted': {
          addMark(st, { type: event.type, turn_id: event.turn_id, at: event.at, seq: event.seq });
          break;
        }
        default:
          break;
      }
      if (!viewedRoles.has(role) && ['item.completed', 'item.delta', 'turn.failed'].includes(event.type)
          && !(event.type === 'item.completed' && event.item && event.item.item_type === 'user_message')) {
        st.unread = true;
      }
    }
  }

  return {
    get state() { return snapshot(); },
    subscribe(fn) { listeners.add(fn); fn(snapshot()); return () => listeners.delete(fn); },
    start() { boot(); },
    roleState(role) { return roles[role]; },
    markViewed(role, viewed = true) {
      if (viewed) { viewedRoles.add(role); if (roles[role].unread) { roles[role].unread = false; emit(); } }
      else viewedRoles.delete(role);
    },
    lastReplies,
    async send(role, text) {
      const err = validateMessage(role, text);
      if (err) return { ok: false, error: err };
      const st = roles[role];
      const trimmed = String(text).trim();
      st.echo = { text: trimmed, at: new Date().toISOString() };
      emit();
      const res = await api.post(`empires/${countryId}/chat`, { role, message: trimmed });
      if (!res.ok) {
        st.echo.error = res.error;
        emit();
        return res;
      }
      st.echo = null;
      emit();
      return res;
    },
    dismissEcho(role) {
      roles[role].echo = null;
      emit();
    },
    async interrupt(role) {
      return api.post(`empires/${countryId}/agent/interrupt`, { role });
    },
    async sendNow(role, inputId) {
      return api.post(`empires/${countryId}/agent/send-now`, { role, input_id: inputId });
    },
    busy() {
      return CHAT_ROLES.some((role) => roles[role].running);
    },
    dispose() {
      stopped = true;
      listeners.clear();
    },
  };
}
