// Bridge data service: timer-based polling of real routes into store slices.
// Slices keep the last valid data when a request fails (read-only bridge on loss).

import { createPollGroup } from '../core/poller.js';
import { createLinkMachine, LINK } from '../logic/linkstate.js';
import { createGalaxyCache } from '../logic/galaxy.js';
import { createEventCenter, createToastQueue } from '../logic/notifications.js';
import { createConversation } from '../logic/conversation.js';

const LONG = 180000;

export function createDataService(ctx) {
  const { api, store, desktop } = ctx;
  const countryId = ctx.identity.country_id;
  const polls = createPollGroup();
  const link = createLinkMachine({ expected: { session_id: ctx.identity.session_id, country_id: countryId } });
  const galaxy = createGalaxyCache();
  const events = createEventCenter();
  const prefsN = ctx.prefs.get().notifications;
  const toasts = createToastQueue({ durations: { ...prefsN.durations, critical: Infinity } });
  const conversation = createConversation({ api, countryId });
  let eventsPrimed = false;
  let backendPhase = 'ready';

  ctx.galaxy = galaxy;
  ctx.events = events;
  ctx.toasts = toasts;
  ctx.conversation = conversation;
  ctx.link = link;

  for (const k of ['status', 'identity', 'overview', 'executions', 'plans', 'military', 'diplomacy', 'selection', 'health', 'startup', 'modules', 'config', 'backend']) {
    if (store.get(k) === undefined) store.set(k, { data: null, error: null, at: null, loading: false });
  }
  store.set('galaxy', { revision: 0, dynamicAt: null, error: null, at: null, loading: true });
  store.set('eventsState', { counts: events.counts(), error: null, at: null, rev: 0 });
  store.set('link', link.snapshot());

  async function fetchSlice(key, path, { timeoutMs = LONG, transform } = {}) {
    const prev = store.get(key) || {};
    store.set(key, { ...prev, loading: true });
    const res = await api.get(path, { timeoutMs });
    if (res.ok) store.set(key, { data: transform ? transform(res.data) : res.data, error: null, at: Date.now(), loading: false });
    else store.set(key, { ...prev, error: res.error, loading: false, errorAt: Date.now() });
    return res;
  }

  // --- link state ----------------------------------------------------------
  let verifying = false;
  async function feedLink() {
    const st = store.get('status');
    const ov = store.get('overview');
    const id = store.get('identity');
    // Stay in `boot` until both status and identity have been observed at least once.
    if ((!st.at && !st.error) || (!id.at && !id.error)) return;
    const statusError = st.error && ['transport', 'internal', 'no_bridge'].includes(st.error.kind) && (!st.at || (st.errorAt || 0) > st.at) ? st.error.message : null;
    const r = link.feed({
      backendPhase,
      status: st.data,
      statusError,
      observation: ov.data && ov.data.observation,
      identity: id.data ? id.data.identity : null,
    });
    if (r.needsVerify && !verifying) {
      verifying = true;
      const res = await api.get('identity', { timeoutMs: LONG });
      verifying = false;
      if (res.ok) {
        store.set('identity', { data: res.data, error: null, at: Date.now(), loading: false });
        link.resolveVerification(res.data && res.data.identity);
      }
    }
    store.set('link', link.snapshot());
  }
  link.onChange(() => store.set('link', link.snapshot()));

  if (desktop && desktop.backend && desktop.backend.onStateChanged) {
    desktop.backend.onStateChanged((s) => {
      backendPhase = s && s.phase;
      store.set('backend', s);
      feedLink();
    });
  }

  // --- pollers ---------------------------------------------------------------
  const P = {};
  P.status = polls.add('status', async () => { await fetchSlice('status', 'status'); feedLink(); }, 5000);
  P.identity = polls.add('identity', async () => { await fetchSlice('identity', 'identity'); feedLink(); }, 10000);
  P.overview = polls.add('overview', async () => { await fetchSlice('overview', 'bridge/overview'); feedLink(); }, 6000);
  P.galaxy = polls.add('galaxy', refreshGalaxy, 9000);
  P.events = polls.add('events', refreshEvents, 3000);
  P.executions = polls.add('executions', () => fetchSlice('executions', 'bridge/executions?limit=80'), 10000);
  P.selection = polls.add('selection', () => fetchSlice('selection', 'empire_selection'), 20000);
  P.health = polls.add('health', () => fetchSlice('health', `empires/${countryId}/health`), 20000);
  P.plans = polls.add('plans', () => fetchSlice('plans', `empires/${countryId}/plans`), 10000, { enabled: false });
  P.military = polls.add('military', () => fetchSlice('military', `military/${countryId}`), 6000, { enabled: false });
  P.diplomacy = polls.add('diplomacy', () => fetchSlice('diplomacy', `diplomacy/${countryId}`), 4000, { enabled: false });
  P.chat = polls.add('chat', async () => { if (!conversation.busy()) await conversation.load(); }, 10000, { enabled: false });
  P.modules = polls.add('modules', () => fetchSlice('modules', 'modules'), 15000, { enabled: false });
  P.config = polls.add('config', () => fetchSlice('config', `empires/${countryId}/config`), 30000, { enabled: false });
  P.startup = polls.add('startup', async () => {
    const r = await fetchSlice('startup', 'bridge/startup');
    if (r.ok && r.data && r.data.ready) P.startup.setInterval(30000);
  }, 2000);

  async function refreshGalaxy(full = false) {
    const g = store.get('galaxy');
    store.set('galaxy', { ...g, loading: true });
    const since = !full && galaxy.since ? `?since=${encodeURIComponent(galaxy.since)}` : '';
    const res = await api.get(`bridge/galaxy${since}`, { timeoutMs: LONG });
    if (!res.ok) { store.set('galaxy', { ...store.get('galaxy'), error: res.error, loading: false }); return; }
    const r = galaxy.ingest(res.data);
    if (r.needsFull) return refreshGalaxy(true);
    const cur = store.get('galaxy');
    store.set('galaxy', { revision: galaxy.revision, dynamicAt: Date.now(), changes: r.changes, geometryChanged: r.geometryChanged, error: null, at: Date.now(), loading: false, rev: (cur.rev || 0) + 1 });
  }

  async function refreshEvents() {
    const after = events.latestSeq;
    const q = after === null ? 'events?limit=100' : `events?after=${after}&limit=100`;
    const res = await api.get(q, { timeoutMs: 60000 });
    const prev = store.get('eventsState');
    if (!res.ok) { store.set('eventsState', { ...prev, error: res.error }); return; }
    const fresh = events.ingest(res.data);
    if (eventsPrimed && ctx.prefs.get().notifications.toasts) {
      for (const ev of fresh) toasts.offer(ev);
    } else if (!eventsPrimed) {
      // Unhandled critical events from before this session still deserve a persistent toast.
      for (const ev of fresh) if (ev.severity === 'critical' && !ev.acknowledged) toasts.offer(ev);
    }
    eventsPrimed = true;
    store.set('eventsState', { counts: events.counts(), error: null, at: Date.now(), rev: (prev.rev || 0) + 1, fresh: fresh.length });
  }

  // --- explicit player actions on events (never automatic) ------------------
  async function markRead(seqs) {
    const res = await api.post('events/read', { seqs });
    if (res.ok) { events.applyRead(seqs); seqs.forEach((s) => toasts.resolve(s)); bumpEvents(); }
    return res;
  }
  async function markAllRead() {
    const through = events.latestSeq;
    if (through === null) return { ok: true };
    const res = await api.post('events/read', { through_seq: through });
    if (res.ok) { events.applyReadThrough(through); bumpEvents(); }
    return res;
  }
  async function acknowledge(seq) {
    const res = await api.post('events/ack', { seq });
    if (res.ok) { events.applyAck(seq); toasts.resolve(seq); bumpEvents(); }
    return res;
  }
  function bumpEvents() { const p = store.get('eventsState'); store.set('eventsState', { ...p, counts: events.counts(), rev: (p.rev || 0) + 1 }); }

  // --- route awareness -------------------------------------------------------
  // Diplomacy is only polled while it is meaningful (≥1 counterpart identity):
  // asking an unconfigured Galaxy Meeting session for its view is a real backend
  // error, not something to repeat every few seconds.
  let currentPage = null;
  let drawerIsOpen = false;
  function diplomacyAvailable() { const ov = store.get('overview').data; return !!(ov && ov.diplomacy && ov.diplomacy.available); }
  function setRoute(page, { drawerOpen = drawerIsOpen } = {}) {
    currentPage = page;
    drawerIsOpen = drawerOpen;
    const on = (p, cond) => (cond ? P[p].enable() : P[p].disable());
    on('plans', page === 'command');
    on('military', page === 'military');
    on('diplomacy', page === 'diplomacy' && diplomacyAvailable());
    on('chat', page === 'command' || drawerOpen);
    on('modules', page === 'modules' || page === 'settings');
    on('config', page === 'command' || page === 'settings');
    P.executions.setInterval(page === 'command' || page === 'events' ? 8000 : 20000);
  }
  store.on('overview', () => { if (currentPage === 'diplomacy') setRoute(currentPage); });

  return {
    polls: P,
    link,
    fetchSlice,
    refreshGalaxy,
    refreshEvents,
    markRead,
    markAllRead,
    acknowledge,
    setRoute,
    setHidden: (v) => polls.setHidden(v),
    refresh(name) { if (P[name]) P[name].now(); },
    stop() { polls.stopAll(); conversation.dispose(); },
    LINK,
  };
}
