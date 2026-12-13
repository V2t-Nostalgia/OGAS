// OGAS in-game overlay: a small status beacon over the game that expands into a
// compact companion panel (Comms · Notices · Tasks). Loaded by the main process's
// OverlayController as ogas://app/overlay.html — a frameless, transparent,
// always-on-top window that is click-through except over the beacon or panel.
//
// Deliberately cheap: no starfield or ambience, no canvas, no continuous animation
// while collapsed, few timers (pollers slow down when the window is hidden).
// It follows whichever empire is confirmed in the bridge and wears the bridge's
// current celestial theme. Opening a notice is the only thing that marks it read.

import { createApi, isTerminalJob } from './core/api.js';
import { h, mount, patchList } from './core/dom.js';
import { fmtAgo, setFormatLocale } from './core/format.js';
import { createPollGroup } from './core/poller.js';
import { normalizePrefs, effectiveReducedMotion } from './logic/prefs.js';
import { createEventCenter, eventRoute } from './logic/notifications.js';
import { createConversation, chatReadiness, validateMessage, chatDelivery, CHAT_ROLES, MAX_MESSAGE } from './logic/conversation.js';
import { canPerform } from './logic/linkstate.js';
import { planCards } from './logic/plans.js';
import { classifyExecution, executionHoldKey, jobExecutionHoldKey, revocationText, revokedFailureText } from './logic/execution.js';
import { groundingText, savedReply } from './logic/grounding.js';
import { overlayLink, beaconState, noticeList, pendingCount, isMajor, shortcutLabel, ALERT_MS, BEACON } from './logic/beacon.js';
import { createThemeEngine } from './engine/theme.js';
import { createPackLoader } from './engine/packs-loader.js';
import { createAppI18n, systemLanguages } from './locales/index.js';
import { icon } from './views/icons.js';
import { lamp, roleLabel, tierChip } from './views/ui.js';
import { messageDomKey, userFingerprint, createEchoAdopter } from './views/command.js';

const unwrap = (r) => (r && typeof r === 'object' && 'ok' in r ? (r.ok ? r.data : null) : r);
const TABS = ['comms', 'notices', 'tasks'];

async function boot() {
  const desktop = window.ogasDesktop;
  const root = document.documentElement;

  // --- preferences, language, theme ---------------------------------------
  async function readPrefs() {
    try { const r = await desktop.preferences.get(); if (r && r.ok) return normalizePrefs(r.data); } catch { /* fall back */ }
    try { return normalizePrefs(JSON.parse(localStorage.getItem('ogas.bridge.prefs') || '{}')); } catch { return normalizePrefs({}); }
  }
  let prefs = await readPrefs();
  const i18n = await createAppI18n(prefs.locale, systemLanguages());
  const { t } = i18n;
  const api = createApi(desktop, { t });
  root.lang = i18n.locale;
  root.dir = i18n.dir;
  setFormatLocale(i18n.locale);
  document.title = t('ovl.title');

  const themeEngine = createThemeEngine();
  const packs = createPackLoader(desktop, t);
  let themeId = null;
  async function applyTheme() {
    const want = prefs.overlay.theme || prefs.theme.active || prefs.theme.default;
    if (want === themeId) return;
    await packs.list();
    for (const id of [want, 'blue-white-star']) {
      const pack = packs.find('theme', id);
      if (!pack) continue;
      const loaded = await packs.loadTheme(pack);
      if (loaded.ok && await themeEngine.apply(loaded)) { themeId = want; return; }
    }
  }
  const mqReduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  const applyMotion = () => root.classList.toggle('reduced', effectiveReducedMotion(prefs, mqReduced.matches));
  mqReduced.addEventListener('change', applyMotion);
  applyMotion();
  await applyTheme();
  if (desktop && desktop.packs && desktop.packs.onChanged) desktop.packs.onChanged(() => { themeId = null; applyTheme(); });

  // Preferences change in the bridge window; re-read them whenever the panel opens.
  async function refreshPrefs() {
    const next = await readPrefs();
    const localeChanged = next.locale !== prefs.locale;
    prefs = next;
    if (localeChanged) { location.reload(); return; }
    applyMotion();
    await applyTheme();
  }

  // --- state -----------------------------------------------------------------
  const S = {
    expanded: false,
    hotkey: '',
    hotkeyRegistered: false,
    backendPhase: null,
    status: null, statusError: null, statusAt: null,
    identity: null, identityAt: null,
    link: { state: 'boot', bound: false, reasons: [] },
    tab: 'comms',
    role: CHAT_ROLES.includes(prefs.drawer.role) ? prefs.drawer.role : 'supreme_leader',
    selection: null, health: null,
    plans: null, plansError: null, plansAt: null,
    executions: null,
    openSeq: null,
    alertUntil: 0,
    eventsAt: null, eventsError: null,
  };
  let events = createEventCenter();
  let eventsPrimed = false;
  let convo = null;
  let draft = '';
  const drafts = new Map();
  const countryId = () => (S.identity ? S.identity.country_id : null);

  // --- DOM ---------------------------------------------------------------------
  const beacon = h('button', { type: 'button', class: 'beacon', 'aria-haspopup': 'dialog' },
    h('span', { class: 'b-halo', 'aria-hidden': 'true' }),
    h('span', { class: 'b-lens', 'aria-hidden': 'true' }, icon('sigil')),
    h('span', { class: 'b-dot', 'aria-hidden': 'true' }));

  const nameEl = h('div', { class: 'p-name' });
  const linkEl = h('div', { class: 'p-link' });
  const tabBtns = new Map();
  const tabBar = h('div', { class: 'p-tabs', role: 'tablist', 'aria-label': t('ovl.title') }, TABS.map((id) => {
    const b = h('button', { type: 'button', role: 'tab', id: `tab-${id}`, 'aria-controls': 'p-body', on: { click: () => setTab(id) } }, h('span', null, t(`ovl.tab.${id}`)), h('span', { class: 'count num' }));
    tabBtns.set(id, b);
    return b;
  }));
  const banner = h('div', { class: 'p-banner', role: 'status' });
  const body = h('div', { class: 'p-body', id: 'p-body', role: 'tabpanel' });
  const footer = h('div', { class: 'p-foot' });

  // comms: persistent composer so a draft survives refreshes
  const roleSel = h('select', { 'aria-label': t('chat.address'), on: { change: (e) => setRole(e.target.value) } },
    CHAT_ROLES.map((r) => h('option', { value: r }, roleLabel(t, r))));
  const msgList = h('div', { class: 'c-msgs', role: 'log', 'aria-live': 'polite', 'aria-label': t('chat.thread') });
  const jobLine = h('div', { class: 'c-job' });
  const gateLine = h('div', { class: 'c-gate' });
  const area = h('textarea', { rows: 2, maxLength: MAX_MESSAGE, 'aria-label': t('chat.compose'),
    on: {
      input: (e) => { draft = e.target.value; renderComposer(); },
      keydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } },
    } });
  const sendBtn = h('button', { type: 'button', class: 'c-send', 'aria-label': t('chat.send'), title: t('chat.send'), on: { click: () => send() } }, icon('send'));
  const sendNote = h('div', { class: 'c-note' });
  const comms = h('div', { class: 'comms' },
    h('label', { class: 'c-to' }, h('span', null, t('ovl.to')), roleSel),
    msgList, jobLine, gateLine,
    h('div', { class: 'c-compose' }, area, sendBtn), sendNote);
  // Follow the bottom while the reader is at it: the job line appearing, the
  // panel resizing or the composer growing must not hide the newest message.
  let commsStick = true;
  // Programmatic follows and layout clamping are not reader input: only a
  // scroll that lands somewhere the overlay itself did not put the viewport
  // counts as the reader repositioning (same race fix as the bridge chat).
  let lastSetScroll = null;
  function followBottom() {
    msgList.scrollTop = msgList.scrollHeight;
    lastSetScroll = msgList.scrollTop;
  }
  msgList.addEventListener('scroll', () => {
    if (lastSetScroll !== null && Math.abs(msgList.scrollTop - lastSetScroll) <= 1) return;
    commsStick = msgList.scrollTop + msgList.clientHeight >= msgList.scrollHeight - 24;
  });
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => { if (commsStick) followBottom(); }).observe(msgList);
  }

  const panel = h('section', { class: 'panel', role: 'dialog', tabindex: '-1', 'aria-label': t('ovl.title') },
    h('header', { class: 'p-head' },
      h('span', { class: 'p-mark', 'aria-hidden': 'true' }, icon('sigil')),
      h('div', { class: 'p-ident' }, nameEl, linkEl),
      h('button', { type: 'button', class: 'p-icon', title: t('ovl.open_bridge'), 'aria-label': t('ovl.open_bridge'), on: { click: () => openBridge() } }, icon('external')),
      h('button', { type: 'button', class: 'p-icon', title: t('ovl.collapse'), 'aria-label': t('ovl.collapse'), on: { click: () => setExpanded(false) } }, icon('close'))),
    tabBar, banner, body, footer);

  document.body.append(beacon, panel);

  // --- window interaction --------------------------------------------------------
  // Click-through except where the pointer is over the beacon or the panel.
  let interactive = false;
  function setInteractive(v) {
    if (interactive === v || !desktop) return;
    interactive = v;
    desktop.overlay.setInteractive(v);
  }
  for (const el of [beacon, panel]) {
    el.addEventListener('pointerenter', () => setInteractive(true));
    el.addEventListener('pointermove', () => setInteractive(true));
    el.addEventListener('pointerleave', () => { if (!drag) setInteractive(false); });
  }

  // Drag the beacon to move it off the game's HUD; a click without movement opens the panel.
  let drag = null;
  beacon.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || S.expanded) return;
    beacon.setPointerCapture(e.pointerId);
    drag = { x: e.screenX, y: e.screenY, moved: false, dx: 0, dy: 0, raf: 0 };
  });
  beacon.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const dx = e.screenX - drag.x, dy = e.screenY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) { drag.moved = true; root.classList.add('dragging'); }
    drag.x = e.screenX; drag.y = e.screenY; drag.dx += dx; drag.dy += dy;
    if (!drag.raf) drag.raf = requestAnimationFrame(flushDrag);
  });
  function flushDrag() {
    if (!drag) return;
    const { dx, dy } = drag;
    drag.dx = 0; drag.dy = 0; drag.raf = 0;
    if (dx || dy) desktop.overlay.dragBy(dx, dy);
  }
  async function endDrag(e, cancelled) {
    if (!drag) return;
    const d = drag;
    if (d.raf) cancelAnimationFrame(d.raf);
    flushDrag();
    drag = null;
    root.classList.remove('dragging');
    if (d.moved) await desktop.overlay.endDrag();
    else if (!cancelled) setExpanded(true);
    if (e && !beacon.matches(':hover')) setInteractive(false);
  }
  beacon.addEventListener('pointerup', (e) => endDrag(e, false));
  beacon.addEventListener('pointercancel', (e) => endDrag(e, true));
  beacon.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setExpanded(true); } });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && S.expanded) { e.preventDefault(); setExpanded(false); } });

  async function setExpanded(v) {
    if (!desktop) return;
    const r = unwrap(await desktop.overlay.setExpanded(!!v));
    applyOverlayState(r || { expanded: !!v });
  }
  function openBridge(route) {
    if (desktop && desktop.app && desktop.app.focusMain) desktop.app.focusMain(route || undefined);
    setExpanded(false);
  }

  function applyOverlayState(st) {
    if (!st) return;
    const was = S.expanded;
    S.expanded = !!st.expanded;
    if (typeof st.hotkey === 'string') S.hotkey = st.hotkey;
    if (typeof st.hotkeyRegistered === 'boolean') S.hotkeyRegistered = st.hotkeyRegistered;
    root.dataset.expanded = String(S.expanded);
    // The panel grows toward the screen interior; mirror the layout to keep the beacon corner.
    if (st.bounds && window.screen) {
      const right = st.bounds.x + st.bounds.width / 2 > (window.screen.availLeft || 0) + window.screen.availWidth / 2;
      const bottom = st.bounds.y + st.bounds.height / 2 > (window.screen.availTop || 0) + window.screen.availHeight / 2;
      root.dataset.anchor = `${bottom ? 'bottom' : 'top'}-${right ? 'right' : 'left'}`;
    } else if (st.corner) root.dataset.anchor = st.corner;
    if (S.expanded && !was) onOpen();
    if (!S.expanded && was) onClose();
    renderBeacon();
  }

  async function onOpen() {
    await refreshPrefs();
    renderPanel();
    polls.setHidden(false);
    P.events.setInterval(3000); P.events.now();
    syncTabPollers();
    // Focus the composer when it can be used; otherwise the panel itself (keeps Esc working without a stray focus ring).
    setTimeout(() => { if (S.tab === 'comms' && !area.disabled) area.focus(); else panel.focus({ preventScroll: true }); }, 80);
  }
  function onClose() {
    S.openSeq = null;
    P.events.setInterval(5000);
    for (const k of ['chat', 'readiness', 'plans']) P[k].disable();
    setInteractive(false);
  }

  // --- data ------------------------------------------------------------------------
  const polls = createPollGroup({ hiddenFactor: 3 });
  const P = {};
  P.status = polls.add('status', async () => {
    const r = await api.get('status', { timeoutMs: 20000 });
    if (r.ok) {
      S.status = r.data; S.statusError = null; S.statusAt = Date.now();
      if (S.expanded && S.tab === 'comms' && S.identity?.session_id === S.status?.session?.session_id) {
        convo?.syncJobs(S.status.jobs);
      }
    }
    else if (['transport', 'internal', 'no_bridge'].includes(r.error.kind)) S.statusError = r.error.message;
    updateLink();
  }, 8000);
  P.identity = polls.add('identity', async () => {
    const r = await api.get('identity', { timeoutMs: 60000 });
    if (r.ok) setIdentity((r.data && r.data.identity) || null);
    S.identityAt = Date.now();
    // The beacon wears the bridge's current theme even while collapsed (cheap IPC read).
    if (!S.expanded) await refreshPrefs();
    updateLink();
  }, 20000);
  P.events = polls.add('events', refreshEvents, 5000);
  P.chat = polls.add('chat', async () => { if (convo && !convo.busy()) await convo.load(); }, 8000, { enabled: false });
  P.readiness = polls.add('readiness', async () => {
    const id = countryId();
    if (id === null) return;
    const [sel, hl] = await Promise.all([api.get('empire_selection'), api.get(`empires/${id}/health`)]);
    if (sel.ok) S.selection = sel.data;
    if (hl.ok) S.health = hl.data;
    if (S.expanded && S.tab === 'comms') renderComms();
  }, 30000, { enabled: false });
  P.plans = polls.add('plans', async () => {
    const id = countryId();
    if (id === null) return;
    const [pl, ex] = await Promise.all([api.get(`empires/${id}/plans`), api.get('bridge/executions?limit=6')]);
    if (pl.ok) { S.plans = pl.data; S.plansError = null; S.plansAt = Date.now(); } else S.plansError = pl.error;
    if (ex.ok) S.executions = (ex.data && ex.data.executions) || [];
    if (S.expanded && S.tab === 'tasks') renderTasks();
  }, 15000, { enabled: false });

  function setIdentity(identity) {
    const prev = S.identity;
    S.identity = identity;
    const changed = !prev !== !identity || (prev && identity && (prev.session_id !== identity.session_id || Number(prev.country_id) !== Number(identity.country_id)));
    if (!changed) return;
    // Another save or empire: this overlay now speaks for it, starting clean.
    events = createEventCenter();
    eventsPrimed = false;
    S.openSeq = null; S.plans = null; S.executions = null; S.selection = null; S.health = null;
    if (convo) convo.dispose();
    drafts.clear();
    draft = ''; area.value = '';
    convo = identity ? createConversation({ api, countryId: identity.country_id }) : null;
    if (convo) convo.subscribe(() => {
      if (S.expanded && S.tab === 'comms') renderComms();
      if (S.expanded && S.tab === 'tasks') renderTasks();
      renderTabs(); renderBeacon();
    });
    P.events.now();
    if (S.expanded) { renderPanel(); syncTabPollers(); }
  }

  function updateLink() {
    const primed = (S.statusAt || S.statusError) && S.identityAt;
    S.link = overlayLink({ backendPhase: S.backendPhase, status: S.status, statusError: S.statusError, identity: S.identity, primed: !!primed });
    renderBeacon();
    if (S.expanded) {
      renderHead();
      if (S.tab === 'comms') renderComposer();
    }
  }

  async function refreshEvents() {
    if (countryId() === null) return;
    const after = events.latestSeq;
    const r = await api.get(after === null ? 'events?limit=100' : `events?after=${after}&limit=100`, { timeoutMs: 60000 });
    if (!r.ok) {
      S.eventsError = r.error;
      if (S.expanded && S.tab === 'notices') renderNotices();
      return;
    }
    S.eventsError = null; S.eventsAt = Date.now();
    const fresh = events.ingest(r.data);
    if (eventsPrimed && fresh.some(isMajor)) {
      S.alertUntil = Date.now() + ALERT_MS;
      clearTimeout(alertTimer);
      alertTimer = setTimeout(renderBeacon, ALERT_MS + 50);
    }
    eventsPrimed = true;
    renderBeacon();
    if (S.expanded) { renderTabs(); if (S.tab === 'notices') renderNotices(); }
  }
  let alertTimer = 0;

  function syncTabPollers() {
    const open = S.expanded;
    if (open && S.tab === 'comms') { P.chat.enable(); P.readiness.enable(); if (convo && !convo.state.loaded) P.chat.now(); } else { P.chat.disable(); P.readiness.disable(); }
    if (open && S.tab === 'tasks') { P.plans.enable(); P.plans.now(); } else P.plans.disable();
  }

  // --- rendering ---------------------------------------------------------------------
  function pending() { return pendingCount(events.list(), { minSeverity: prefs.notifications.minSeverity }); }
  function jobRunning() { return !!(convo && convo.busy()); }

  function renderBeacon() {
    const n = pending();
    const state = beaconState({ link: S.link.state, pending: n, jobRunning: jobRunning(), alertUntil: S.alertUntil });
    if (root.dataset.beacon !== state) root.dataset.beacon = state;
    root.dataset.link = S.link.state;
    const label = state === BEACON.OFFLINE ? t('ovl.beacon.offline')
      : state === BEACON.ALERT ? t('ovl.beacon.alert')
        : state === BEACON.PENDING ? (n ? i18n.plural('ovl.beacon.pending', n) : t('ovl.beacon.working'))
          : t('ovl.beacon.quiet');
    const full = `${label} — ${t('ovl.beacon.hint')}`;
    beacon.setAttribute('aria-label', full);
    beacon.title = full;
  }

  function linkText() {
    const st = S.link.state;
    if (st === 'boot') return t('ovl.starting');
    if (st === 'unbound') return t('ovl.unbound.title');
    const date = (S.status && S.status.session && S.status.session.game_date) || null;
    return [t(`link.${st}`, { default: st }), date].filter(Boolean).join(' · ');
  }

  function renderHead() {
    nameEl.textContent = S.identity ? (S.identity.name || t('game.unnamed_empire')) : 'OGAS';
    // The lamp pulses continuously; re-mounting it on every status poll restarts
    // the animation. Rebuild only when what it shows actually changes.
    const ro = S.link.bound && !canPerform(S.link.state, 'platform');
    const sig = `${i18n.locale}|${S.link.state}|${(S.status && S.status.session && S.status.session.game_date) || ''}|${ro}|${ro ? (S.statusError ? S.statusError.message : '') : ''}`;
    if (sig === headSig) { refreshHeadClock(); return; }
    headSig = sig;
    mount(linkEl, lamp(S.link.state === 'boot' ? 'working' : S.link.state === 'unbound' ? 'off' : S.link.state), h('span', null, linkText()));
    banner.hidden = !ro;
    if (ro) mount(banner, h('strong', null, t('ovl.readonly')), h('span', { class: 'sync-age' }));
    refreshHeadClock();
  }
  function refreshHeadClock() {
    if (banner.hidden) return;
    const clock = banner.querySelector('.sync-age');
    if (clock) clock.textContent = S.statusAt ? ` · ${t('ovl.last_sync', { when: fmtAgo(S.statusAt, Date.now(), t) })}` : '';
  }
  let headSig = null;

  function renderTabs() {
    for (const [id, b] of tabBtns) {
      b.setAttribute('aria-selected', String(id === S.tab));
      b.tabIndex = id === S.tab ? 0 : -1;
    }
    const n = pending();
    tabBtns.get('notices').querySelector('.count').textContent = n ? i18n.number(n) : '';
    tabBtns.get('comms').querySelector('.count').textContent = jobRunning() ? '•' : '';
  }

  function renderFoot() {
    const keys = shortcutLabel(S.hotkey);
    // Static shortcut hint: nothing here depends on poll data, so build once.
    const sig = `${i18n.locale}|${S.hotkey || ''}|${S.hotkeyRegistered}`;
    if (sig === footSig) return;
    footSig = sig;
    mount(footer,
      h('span', { class: 'grow' }, keys && S.hotkeyRegistered ? t('ovl.hotkey', { keys }) : t('ovl.esc')),
      h('button', { type: 'button', class: 'p-link-btn', on: { click: () => openBridge() } }, t('ovl.open_bridge')));
  }
  let footSig = null;

  function renderPanel() {
    renderHead(); renderTabs(); renderFoot();
    if (!S.link.bound) {
      tabBar.hidden = true;
      mount(body, h('div', { class: 'p-empty' },
        h('span', { class: 'p-empty-mark', 'aria-hidden': 'true' }, icon('sigil')),
        h('h2', null, S.link.state === 'boot' ? t('ovl.starting') : t('ovl.unbound.title')),
        S.link.state === 'boot' ? null : h('p', null, t('ovl.unbound.text')),
        S.link.state === 'boot' ? null : h('button', { type: 'button', class: 'p-btn primary', on: { click: () => openBridge() } }, t('ovl.open_bridge'))));
      return;
    }
    tabBar.hidden = false;
    if (S.tab === 'comms') renderComms();
    else if (S.tab === 'notices') renderNotices();
    else renderTasks();
  }

  function setTab(id) {
    if (!TABS.includes(id)) return;
    S.tab = id;
    renderPanel();
    syncTabPollers();
  }
  tabBar.addEventListener('keydown', (e) => {
    const i = TABS.indexOf(S.tab);
    const j = e.key === 'ArrowRight' ? (i + 1) % TABS.length : e.key === 'ArrowLeft' ? (i + TABS.length - 1) % TABS.length : -1;
    if (j < 0) return;
    e.preventDefault();
    setTab(TABS[j]);
    tabBtns.get(TABS[j]).focus();
  });

  // comms
  function readiness() {
    return chatReadiness({ countryId: countryId(), role: S.role, selection: S.selection, health: S.health,
      session: S.status?.session, rulesIndex: S.status?.rules_index, linkOk: canPerform(S.link.state, 'platform') });
  }
  function setRole(r) {
    if (!CHAT_ROLES.includes(r) || r === S.role) return;
    drafts.set(S.role, draft);
    S.role = r;
    draft = drafts.get(r) || ''; area.value = draft;
    // The overlay shares its addressee with the bridge's comms drawer.
    desktop.preferences.set({ drawer: { role: r } });
    renderComms();
    followBottom();
  }
  function renderComms() {
    if (body.firstChild !== comms) mount(body, comms);
    roleSel.value = S.role;
    const st = convo ? convo.state : null;
    const msgs = convo ? convo.messagesFor(S.role).slice(-40) : [];
    const jobs = new Map((st?.jobs || []).map(job => [job.user_message_id, job]));
    const stick = commsStick;
    // Keyed reconciliation (same as the bridge's AI Command): existing rows keep
    // their nodes; only genuinely new messages mount fresh ones.
    const rows = [];
    if (st && st.error && !st.loaded) rows.push({ key: `setup:error:${S.role}`, create: () => h('p', { class: 'c-empty' }, t('chat.history_unavailable')) });
    else if (st && !st.loaded) rows.push({ key: `setup:loading:${S.role}`, create: () => h('p', { class: 'c-empty' }, t('chat.loading')) });
    else if (!msgs.length) rows.push({ key: `setup:empty:${S.role}`, create: () => h('p', { class: 'c-empty' }, t(`chat.intro.${S.role}`, { default: t('chat.intro.generic') })) });
    msgs.forEach((m, index) => {
      rows.push({
        key: messageDomKey(m, index),
        fp: m.speaker === 'user' ? userFingerprint(m) : null,
        msg: m,
        create: () => overlayMessageNode(m),
        refresh: (node) => {
          const delivery = node.querySelector('.msg-delivery');
          if (delivery) {
            const text = chatDelivery(t, jobs.get(m.id), m.delivery_error, S.status?.session?.autonomy_revocation_reason);
            if (delivery.textContent !== text) delivery.textContent = text;
            delivery.hidden = !text;
          }
          const span = node.querySelector('.who .num');
          if (span) {
            span.__msg = m;
            span.textContent = m.local ? t('chat.sending') : fmtAgo(m.created_at, Date.now(), t);
          }
          node.classList.toggle('local', !!m.local);
        },
      });
    });
    patchList(msgList, commsAdopter(rows), 'comms');
    renderJob();
    renderComposer();
    if (stick || st?.sending) followBottom();
  }

  function overlayMessageNode(m) {
      const who = m.speaker === 'user' ? t('chat.you') : m.speaker === 'assistant' ? roleLabel(t, m.role) : t('chat.system');
      const reply = m.speaker === 'assistant' ? savedReply(m.text, m.role) : { text: m.text };
      const ungrounded = reply.claims || reply.tasks || [];
      const el = h('article', { class: `c-msg ${m.speaker}${m.local ? ' local' : ''}` },
        h('div', { class: 'who' }, h('span', null, who), h('span', { class: 'num' }, m.local ? t('chat.sending') : fmtAgo(m.created_at, Date.now(), t))),
        h('div', { class: 'txt' }, reply.hold !== undefined ? t(executionHoldKey(reply.hold) || 'platform.error.decision_window') : reply.text),
        m.speaker === 'user' ? h('small', { class: 'txt dim msg-delivery', role: 'status', hidden: true }) : null,
        ungrounded.length ? h('div', { class: 'txt' }, tierChip(t, 'ungrounded'),
          ungrounded.map((item) => h('p', null, item.title ? `${item.title} · ` : '', item.errors.map((error) => groundingText(t, error)).join(' ')))) : null);
      if (m.speaker === 'user' && m.local) el.__userFp = userFingerprint(m);
      return el;
  }

  function overlayMessageNode(m) {
      const who = m.speaker === 'user' ? t('chat.you') : m.speaker === 'assistant' ? roleLabel(t, m.role) : t('chat.system');
      const reply = m.speaker === 'assistant' ? savedReply(m.text, m.role) : { text: m.text };
      const ungrounded = reply.claims || reply.tasks || [];
      const el = h('article', { class: `c-msg ${m.speaker}${m.local ? ' local' : ''}` },
        h('div', { class: 'who' }, h('span', null, who), h('span', { class: 'num' }, m.local ? t('chat.sending') : fmtAgo(m.created_at, Date.now(), t))),
        h('div', { class: 'txt' }, reply.hold !== undefined ? t(executionHoldKey(reply.hold) || 'platform.error.decision_window') : reply.text),
        ungrounded.length ? h('div', { class: 'txt' }, tierChip(t, 'ungrounded'),
          ungrounded.map((item) => h('p', null, item.title ? `${item.title} · ` : '', item.errors.map((error) => groundingText(t, error)).join(' ')))) : null);
      if (m.speaker === 'user' && m.local) el.__userFp = userFingerprint(m);
      return el;
  }
  function renderJob() {
    const job = convo && convo.state.job;
    const lock = revokedFailureText(t, job?.error || job?.result?.reason, S.status?.session?.autonomy_revocation_reason);
    // Rebuild only when the job's display content changes; update elapsed seconds
    // in place so the working lamp's pulse is never restarted by the 1 s ticker.
    const sig = !job ? 'empty'
      : `${job.job_id}|${job.role || ''}|${job.state}|${isTerminalJob(job.state) ? (lock || job.error || job.result?.reason || '') : ''}`;
    if (sig === jobSig) {
      updateJobClock(job);
      return;
    }
    jobSig = sig;
    if (!job) { mount(jobLine); jobLine.hidden = true; return; }
    jobLine.hidden = false;
    const role = roleLabel(t, job.role || S.role);
    const hold = jobExecutionHoldKey(job);
    const details = h('button', { type: 'button', class: 'p-link-btn', on: { click: () => openBridge(`#/command/${job.role || S.role}`) } }, t('ovl.job.details'));
    if (!isTerminalJob(job.state)) {
      const secs = Math.max(0, Math.round((Date.now() - (job.startedAt || Date.now())) / 1000));
      mount(jobLine, lamp('working'), h('span', { class: 'grow' }, t(job.state === 'queued' ? 'chat.job.queued' : 'chat.job.running', { role })), h('span', { class: 'num dim' }, t('chat.job.elapsed', { n: secs })));
    } else if (lock || hold || job.state === 'cancelled') {
      mount(jobLine, lamp('idle'), h('span', { class: 'grow' }, lock || (hold ? t(hold) : job._messages?.error ? job.error : t('tier.cancelled'))), details);
    } else if (job.state === 'failed' || job.error) {
      mount(jobLine, lamp('error'), h('span', { class: 'grow' }, t('chat.job.failed', { role })), details);
    } else {
      mount(jobLine, lamp('ok'), h('span', { class: 'grow' }, t('ovl.job.done', { role })), details);
    }
  }
  let jobSig = '';
  let composerGateSig = null;
  const commsAdopter = createEchoAdopter();

  function updateJobClock(job) {
    if (!job || isTerminalJob(job.state)) return;
    const span = jobLine.querySelector('.num');
    if (!span) return;
    const secs = Math.max(0, Math.round((Date.now() - (job.startedAt || Date.now())) / 1000));
    span.textContent = t('chat.job.elapsed', { n: secs });
  }
  function renderComposer() {
    const r = readiness();
    const busy = convo ? convo.busy() : false;
    const len = draft.trim().length;
    area.disabled = !r.ok;
    area.placeholder = r.ok ? t('chat.placeholder', { role: roleLabel(t, S.role) }) : t('chat.placeholder_blocked');
    sendBtn.disabled = !r.ok || !!convo?.state.sending || !len || len > MAX_MESSAGE;
    // The gate notice is static while readiness is unchanged; rebuilding it on
    // every composer refresh (which every conversation poll triggers) is pure
    // DOM churn.
    const lock = revocationText(t, S.status?.session?.autonomy_revocation_reason);
    const gateSig = lock || (r.ok ? 'ok' : `${i18n.locale}|${S.role}|${r.messageKey || r.code}|${r.route || ''}`);
    if (gateSig !== composerGateSig) {
      composerGateSig = gateSig;
      if (lock) {
        gateLine.hidden = false;
        mount(gateLine, h('span', { class: 'grow' }, lock));
      } else if (!r.ok) {
        gateLine.hidden = false;
        mount(gateLine, h('span', { class: 'grow' }, t(r.messageKey || `chat.gate.${r.code}`, { role: roleLabel(t, S.role), default: r.code })),
          r.route ? h('button', { type: 'button', class: 'p-link-btn', on: { click: () => openBridge(`#/${r.route}`) } }, t('chat.gate.fix')) : null);
      } else { gateLine.hidden = true; mount(gateLine); }
    }
    const error = convo?.state.sendError;
    const se = error?.role && error.role !== S.role ? null : error;
    const hold = executionHoldKey(se?.payload?.error);
    sendNote.textContent = revokedFailureText(t, se?.payload?.error, S.status?.session?.autonomy_revocation_reason)
      || (hold ? t(hold) : se ? `${t('state.refused')}: ${se.kind === 'local' ? t(se.message) : se.message}` : busy ? t('chat.busy') : t('ovl.send_hint'));
    sendNote.classList.toggle('refused', !!se);
  }
  async function send() {
    if (!convo || !readiness().ok || convo.state.sending) return;
    if (validateMessage(S.role, draft)) return;
    const active = convo;
    commsStick = true;
    const role = S.role;
    const text = draft;
    drafts.delete(role);
    draft = ''; area.value = '';
    const res = await active.send(role, text);
    if (convo !== active) return;
    if (!res.ok && !(role === S.role ? draft : drafts.get(role))) {
      drafts.set(role, text);
      if (role === S.role) { draft = text; area.value = text; }
    }
    renderComms();
    renderBeacon();
  }

  // notices
  function renderNotices() {
    const list = noticeList(events.list(), { minSeverity: prefs.notifications.minSeverity });
    // Polled every few seconds while the tab is open; unchanged events must not
    // rebuild the list (unread markers and severity lamps carry animations).
    const sig = JSON.stringify([i18n.locale, S.openSeq, list, S.eventsError?.message, !!S.eventsAt]);
    if (sig === noticesSig) { refreshNoticeClocks(); return; }
    noticesSig = sig;
    const nodes = [];
    if (S.eventsError && !S.eventsAt) nodes.push(h('p', { class: 'c-empty' }, t('events.unavailable')));
    else if (!list.length) nodes.push(h('div', { class: 'p-calm' }, h('span', { class: 'p-calm-ring', 'aria-hidden': 'true' }), h('p', null, t('ovl.notices.none'))));
    if (S.eventsError && S.eventsAt) nodes.push(h('p', { class: 'small dim' }, `${t('state.stale')}: ${S.eventsError.message}`));
    for (const ev of list) {
      const open = S.openSeq === ev.seq;
      const attention = ev.requires_attention && !ev.acknowledged;
      nodes.push(h('div', { class: `n-item sev-${ev.severity}${ev.read ? '' : ' unread'}${open ? ' open' : ''}` },
        h('button', { type: 'button', class: 'n-row', 'aria-expanded': String(open), on: { click: () => toggleNotice(ev) } },
          lamp(ev.severity),
          h('span', { class: 'n-title' }, ev.title || ev.kind),
          ev.read ? null : h('span', { class: 'n-unread', title: t('events.unread') }),
          h('span', { class: 'n-meta' }, [t(`evcat.${ev.category}`, { default: ev.category }), ev.game_date].filter(Boolean).join(' · '),
            h('span', { class: 'n-age', 'data-created': ev.created_at }),
            attention ? h('em', null, ` · ${t('events.needs_attention')}`) : null)),
        open ? noticeDetail(ev, attention) : null));
    }
    nodes.push(h('p', { class: 'p-scope' }, t('ovl.notices.scope')));
    mount(body, h('div', { class: 'notices' }, nodes));
    refreshNoticeClocks();
  }
  function refreshNoticeClocks() {
    for (const age of body.querySelectorAll('.n-age')) {
      const at = age.getAttribute('data-created');
      age.textContent = at ? ` · ${fmtAgo(at, Date.now(), t)}` : '';
    }
  }
  function noticeDetail(ev, attention) {
    const route = eventRoute(ev);
    return h('div', { class: 'n-detail' },
      ev.detail ? h('p', null, ev.detail) : null,
      h('div', { class: 'n-actions' },
        attention ? h('button', { type: 'button', class: 'p-btn primary', on: { click: () => acknowledge(ev) } }, t('events.ack')) : null,
        ev.acknowledged ? h('span', { class: 'tier t-ok' }, t('events.acked')) : null,
        h('button', { type: 'button', class: 'p-btn', on: { click: () => openBridge(route) } }, route ? t('ovl.notice.open') : t('ovl.open_bridge'))));
  }
  async function toggleNotice(ev) {
    S.openSeq = S.openSeq === ev.seq ? null : ev.seq;
    renderNotices();
    // Opening a notice is the player's deliberate act of reading it (never automatic).
    if (S.openSeq === ev.seq && !ev.read) {
      const r = await api.post('events/read', { seqs: [ev.seq] });
      if (r.ok) { events.applyRead([ev.seq]); renderNotices(); renderTabs(); renderBeacon(); }
    }
  }
  async function acknowledge(ev) {
    const r = await api.post('events/ack', { seq: ev.seq });
    if (r.ok) events.applyAck(ev.seq);
    renderNotices(); renderTabs(); renderBeacon();
  }

  // tasks
  function renderTasks() {
    // Same guard as the notices tab: the plans/executions poll must not rebuild
    // progress bars and tier chips when nothing visible changed.
    const job = convo && convo.state.job;
    const sig = JSON.stringify([
      i18n.locale,
      job && !isTerminalJob(job.state) ? [job.job_id, job.role, job.state] : null,
      S.plans, S.plansError?.message, !!S.plansAt,
      S.executions,
    ]);
    if (sig === tasksSig) return;
    tasksSig = sig;
    const nodes = [];
    if (job && !isTerminalJob(job.state)) {
      nodes.push(h('div', { class: 't-working' }, lamp('working'), h('span', null, t('ovl.tasks.working', { role: roleLabel(t, job.role || S.role) }))));
    }
    nodes.push(h('h3', { class: 't-head' }, t('ovl.tasks.plans')));
    if (!S.plansAt && S.plansError) nodes.push(h('p', { class: 'c-empty' }, t('ovl.tasks.unavailable')));
    else if (!S.plansAt) nodes.push(h('p', { class: 'c-empty' }, t('chat.loading')));
    else {
      if (S.plansError) nodes.push(h('p', { class: 'small dim' }, `${t('state.stale')}: ${S.plansError.message}`));
      const active = planCards(S.plans).filter((c) => c.status === 'active');
      if (!active.length) nodes.push(h('p', { class: 'c-empty' }, t('ovl.tasks.none')));
      for (const c of active.slice(0, 6)) {
        const p = c.progress;
        const frac = p.total ? p.done / p.total : 0;
        nodes.push(h('button', { type: 'button', class: 't-plan', on: { click: () => openBridge(`#/command/${c.role}`) } },
          h('span', { class: 't-role' }, roleLabel(t, c.role)),
          h('span', { class: 't-title' }, c.title || c.objective || t('ovl.tasks.untitled')),
          h('span', { class: 't-bar', 'aria-hidden': 'true' }, h('i', { style: `transform:scaleX(${frac.toFixed(3)})` })),
          h('span', { class: 't-prog num' }, p.total ? t('ovl.tasks.progress', { done: p.done, total: p.total }) : t('ovl.tasks.no_tasks'))));
      }
    }
    nodes.push(h('h3', { class: 't-head' }, t('ovl.tasks.results')));
    const ex = S.executions || [];
    if (!ex.length) nodes.push(h('p', { class: 'c-empty' }, S.executions ? t('ovl.tasks.no_results') : t('chat.loading')));
    for (const x of ex.slice(0, 5)) {
      const cls = classifyExecution(x);
      nodes.push(h('div', { class: 't-exec' }, tierChip(t, cls.tier, cls.labelKey),
        h('span', { class: 't-title' }, humanizeAction(x.action_type || x.summary || x.request_id))));
    }
    nodes.push(h('p', { class: 'p-scope' }, t('ovl.tasks.scope')));
    mount(body, h('div', { class: 'tasks' }, nodes));
  }
  const humanizeAction = (s) => String(s || '—').replace(/[_.]+/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
  let noticesSig = null;
  let tasksSig = null;

  // --- desktop wiring --------------------------------------------------------------------
  if (!desktop || !desktop.overlay) {
    root.dataset.beacon = 'offline';
    beacon.title = t('fatal.no_bridge');
    return;
  }
  desktop.overlay.onState((st) => applyOverlayState(st));
  if (desktop.backend) {
    try { const b = unwrap(await desktop.backend.state()); S.backendPhase = (b && b.phase) || null; } catch { /* stays unknown */ }
    if (desktop.backend.onStateChanged) desktop.backend.onStateChanged((b) => { S.backendPhase = b && b.phase; updateLink(); });
  }
  document.addEventListener('visibilitychange', () => polls.setHidden(document.visibilityState === 'hidden'));
  setInterval(() => {
    if (!S.expanded) return;
    refreshHeadClock();
    if (S.tab === 'notices') refreshNoticeClocks();
    if (S.tab === 'comms' && convo?.busy()) { renderJob(); renderTabs(); }
  }, 1000);

  applyOverlayState(unwrap(await desktop.overlay.state()) || { expanded: false });
  renderBeacon();
  if (S.expanded) renderPanel();
  window.__ogasOverlay = { S, setTab, setExpanded }; // harness/devtools handle; holds no secrets
}

boot().catch((e) => {
  console.error(e);
  document.documentElement.dataset.beacon = 'offline';
});
