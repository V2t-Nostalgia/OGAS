// Bridge shell: crown, helm rail, router, event center, toasts, comms drawer, link veil.
import { h, mount } from '../core/dom.js';
import { fmtAgo, fmtClock } from '../core/format.js';
import { icon, celestialIcon } from './icons.js';
import { lamp, tierChip, stateBox, jsonBlock, errorState } from './ui.js';
import { classifyExecution } from '../logic/execution.js';
import { eventRoute } from '../logic/notifications.js';
import { diplomacyVisible, managedLocked, observedSaveLabel } from '../logic/overview.js';
import { transitionDuration } from '../logic/linkstate.js';
import { campaignChip, modeChip } from './launch.js';
import { automaticPauseLabel, automaticPauseDetail, externalPauseCount, pauseWindowWithCounts, visiblePauseWindow } from '../logic/automatic-pause.js';
import { rulesIndexPresentation } from '../logic/rules-index.js';
import { createOverviewPage } from './overview.js';
import { createCommandPage, createConversationPanel } from './command.js';
import { createMilitaryPage } from './military.js';
import { createDiplomacyPage } from './diplomacy.js';
import { createGameDiplomacyPage } from './game-diplomacy.js';
import { createModulesPage } from './modules.js';
import { createSettingsPage } from './settings.js';

// Load the factories with the shell. Only a visited page builds DOM or starts polling.
const PAGES = {
  overview: createOverviewPage,
  command: createCommandPage,
  military: createMilitaryPage,
  diplomacy: createDiplomacyPage,
  'game-diplomacy': createGameDiplomacyPage,
  modules: createModulesPage,
  settings: createSettingsPage,
};
const NAV = [['overview', 'overview'], ['command', 'command'], ['military', 'military'], ['game-diplomacy', 'diplomacy'], ['diplomacy', 'diplomacy'], ['modules', 'modules']];
const EVENT_CATS = ['department', 'execution', 'diplomacy', 'military', 'crisis', 'system', 'connection'];

export function createShell(ctx) {
  const { t, store, sound } = ctx;
  const app = h('div', { id: 'app' });
  const pages = new Map();
  let current = null;

  // ---------- crown ----------
  const empireName = h('span', { class: 'name' });
  const empireSub = h('span', { class: 'sub' });
  const dateEl = h('div', { class: 'crown-date' });
  const postureEl = h('span', { class: 'posture' });
  const linkBtn = h('div', { class: 'link-indicator', role: 'status', 'aria-live': 'polite' });
  // Read-only planning mode: always visible while active; opens Settings › Launch Stellaris.
  const modeEl = h('a', { class: 'mode-chip', href: '#/settings/launch', hidden: true, role: 'status', 'aria-live': 'polite' });
  const celBtn = h('button', { type: 'button', class: 'crown-btn celestial-btn', 'aria-haspopup': 'true', 'aria-expanded': 'false', title: t('crown.celestial'), 'aria-label': t('crown.celestial'), on: { click: () => toggleCelestial() } });
  const evCount = h('span', { class: 'count', hidden: true });
  const evBtn = h('button', { type: 'button', class: 'crown-btn', title: t('crown.events'), 'aria-label': t('crown.events'), 'aria-pressed': 'false', on: { click: () => toggleEvents() } }, icon('events'), evCount);
  const commsBtn = h('button', { type: 'button', class: 'crown-btn', title: `${t('crown.comms')} (Ctrl+J)`, 'aria-label': t('crown.comms'), 'aria-pressed': 'false', on: { click: () => toggleDrawer() } }, icon('comms'));
  const crown = h('header', { class: 'crown' },
    h('div', { class: 'sigil' }, icon('sigil', { title: 'OGAS' })),
    h('div', { class: 'crown-empire' }, empireName, empireSub),
    h('div', { class: 'crown-chrono' }, dateEl, postureEl), h('div', { class: 'crown-spacer' }), modeEl, linkBtn, celBtn, evBtn, commsBtn);

  // ---------- rail ----------
  const navLinks = new Map();
  const navList = h('ul', null, NAV.map(([id, ic]) => {
    const a = h('a', { href: `#/${id}`, 'data-page': id }, icon(ic), h('span', null, t(`nav.${id}`)));
    navLinks.set(id, a);
    return h('li', null, a);
  }));
  const settingsLink = h('a', { href: '#/settings', 'data-page': 'settings' }, icon('settings'), h('span', null, t('nav.settings')));
  navLinks.set('settings', settingsLink);
  const rail = h('nav', { class: 'rail', 'aria-label': t('nav.aria') }, navList, h('ul', { class: 'bottom' }, h('li', null, settingsLink)));

  const viewport = h('main', { class: 'viewport', id: 'viewport' });
  app.append(crown, rail, viewport);

  // ---------- sheets ----------
  const evSheet = h('aside', { class: 'sheet events-sheet', 'aria-label': t('events.title'), 'aria-hidden': 'true' });
  const drawer = h('aside', { class: 'sheet drawer', 'aria-label': t('drawer.title'), 'aria-hidden': 'true' });
  const toastsEl = h('div', { class: 'toasts', 'aria-live': 'polite', 'aria-label': t('toasts.aria') });
  const veil = h('div', { class: 'link-veil', hidden: true, role: 'alert' });
  const celPop = h('div', { class: 'console strong celestial-menu', hidden: true, style: { position: 'fixed', top: 'calc(var(--crown-h) + .3rem)', zIndex: 70, width: '17rem', padding: '.5rem' }, role: 'menu' });
  document.body.append(app, evSheet, drawer, toastsEl, veil, celPop);

  // ---------- crown rendering ----------
  let supersededResume;
  let crownSig = null;
  let dateCaption = null;
  function renderCrown() {
    const id = (store.get('identity').data && store.get('identity').data.identity) || ctx.identity;
    const ov = store.get('overview').data;
    const st = store.get('status').data;
    // The crown carries continuously animating chips and lamps; rebuilding it
    // on every poll tick restarts them. Skip when nothing visible changed.
    const execution = st?.session?.desktop_execution;
    // The clock is the running game's own date. A save's date appears only when no game
    // is linked, and then it is labelled as the save's.
    const live = ov?.observation?.live || null;
    const gd = live?.game_date || ov?.observation?.game_date || st?.session?.game_date || null;
    const clock = live ? (live.paused === true ? 'live_paused' : live.paused === false ? 'live_running' : 'live') : 'save';
    const saveLabel = observedSaveLabel(ov, st, ctx.saveLabel);
    const posture = ov ? ov.posture || 'unknown' : null;
    const showDip = !managedLocked(st?.session) && (diplomacyVisible(ov) || current === 'diplomacy');
    const readOnlyChip = modeChip(t, st);
    const automatic = execution?.automatic_pause;
    let pause = visiblePauseWindow(automatic, execution?.paused);
    const lastWindow = automatic?.window;
    const lastResume = lastWindow?.phase === 'resumed' && lastWindow.window_id
      ? JSON.stringify([automatic.campaign_id, lastWindow.window_id]) : null;
    if (pause?.phase === 'external_pause' && lastResume) supersededResume = lastResume;
    if (pause?.phase === 'resumed' && lastResume && lastResume === supersededResume) pause = null;
    const label = automaticPauseLabel(t, pause, ov?.player_events);
    const detail = label && automaticPauseDetail(t, pause);
    const external = pause?.phase === 'external_pause';
    const pauseChip = label && { label, title: [label, detail].filter(Boolean).join(' · '),
      meta: external ? externalPauseCount(t, pause)
        : pause.phase === 'waiting_for_pause' ? detail : pause.phase === 'resumed' && pause.submitted > 0 ? t('pause.save_receipts') : '',
      lamp: pause.phase === 'resumed' ? 'ok' : 'caution' };
    const primaryChip = campaignChip(t, st) || readOnlyChip;
    const rules = rulesIndexPresentation(t, st?.rules_index);
    const chip = primaryChip || pauseChip || (rules && {
      label: rules.title, title: rules.detail, meta: [rules.counts, rules.eta].filter(Boolean).join(' · '), lamp: 'caution',
    });
    const chipHref = primaryChip ? '#/settings/launch' : pauseChip ? '#/settings/empires' : '#/command';
    const showExternal = Boolean(chip && chip === pauseChip && external);
    const sig = JSON.stringify([ctx.i18n.locale, id?.country_id, id?.name, gd, clock, posture, saveLabel,
      showDip, chip, chipHref, showExternal, !!readOnlyChip]);
    if (sig === crownSig) return;
    crownSig = sig;
    empireName.textContent = id ? id.name || t('game.unnamed_empire') : '—';
    empireSub.textContent = `${t('crown.empire')} #${id ? id.country_id : '—'}${saveLabel ? ` · ${saveLabel}` : ''}`;
    // The date label is static text with a value that changes only when the
    // game clock does; build the caption once and rewrite the value in place
    // so crown refreshes never churn the element.
    if (!dateEl.firstElementChild) mount(dateEl, h('span', { class: 'gd-value' }), dateCaption = h('small'));
    dateEl.firstElementChild.textContent = gd || '—';
    dateCaption.textContent = t(`crown.clock.${clock}`);
    dateEl.setAttribute('data-clock', clock);
    postureEl.className = `posture ${posture || ''}`;
    postureEl.textContent = posture ? t(`posture.${posture}`) : '—';
    postureEl.hidden = !posture;
    // diplomacy nav only when meaningful (keep while on the page)
    navLinks.get('diplomacy').parentElement.hidden = !showDip;
    modeEl.hidden = !chip;
    modeEl.classList.toggle('external-pause', showExternal);
    document.documentElement.classList.toggle('read-only-planning', !!readOnlyChip);
    if (chip) {
      modeEl.href = chipHref;
      modeEl.title = chip.title;
      mount(modeEl, lamp(chip.lamp || 'caution'), h('div', { class: 'col', style: { gap: 0 } }, h('span', { class: 'lbl' }, chip.label), h('span', { class: 'meta' }, chip.meta)));
    }
  }

  function renderLink() {
    const l = store.get('link');
    // Same state, same lamps: only the wall-clock sync text changes, and that
    // updates in place instead of rebuilding the indicator and its lamp.
    const linkSig = JSON.stringify([ctx.i18n.locale, l.state, l.reasons]);
    if (linkSig === linkSigPrev) { updateLinkClock(l); return; }
    linkSigPrev = linkSig;
    const labelKey = { boot: 'link.boot', live: 'link.live', observing: 'link.observing', lost: 'link.lost', verifying: 'link.verifying', mismatch: 'link.mismatch' }[l.state] || 'link.boot';
    linkBtn.dataset.state = l.state;
    const reason = l.reasons && l.reasons[0];
    linkBtn.title = reason ? `${t(`linkr.${reason.code}`, { default: reason.code })}${reason.detail ? `: ${reason.detail}` : ''}` : '';
    mount(linkBtn, lamp(l.state), h('div', { class: 'col', style: { gap: 0 } },
      h('span', { class: 'lbl' }, t(labelKey)),
      h('span', { class: 'meta' }, l.lastSync.wall ? `${t('link.sync')} ${fmtClock(l.lastSync.wall)}` : t('link.no_sync'))));
    const down = ['lost', 'verifying', 'mismatch'].includes(l.state);
    document.documentElement.classList.toggle('link-down', down);
    // veil
    if (down) {
      veil.hidden = false;
      veil.className = `link-veil ${l.state === 'verifying' ? 'verifying' : ''}`;
      mount(veil, lamp(l.state),
        h('div', { class: 'col', style: { gap: '.15rem' } },
          h('span', { class: 'ttl' }, t(`veil.${l.state}`)),
          h('span', null, reason ? `${t(`linkr.${reason.code}`, { default: reason.code })}${reason.detail ? ` — ${reason.detail}` : ''}` : ''),
          h('span', { class: 'dim tiny mono' }, `${t('veil.last_sync')}: ${l.lastSync.wall ? `${fmtClock(l.lastSync.wall)} (${fmtAgo(l.lastSync.wall, Date.now(), t)})` : '—'} · ${t('veil.last_date')}: ${l.lastSync.gameDate || '—'}`),
          h('span', { class: 'dim tiny' }, l.state === 'mismatch' ? t('veil.mismatch_hint') : t('veil.readonly'))),
        l.state === 'mismatch' ? h('button', { type: 'button', class: 'btn primary', on: { click: () => ctx.returnToLogin() } }, t('veil.to_login')) : null);
    } else veil.hidden = true;
  }
  let linkSigPrev = null;

  // In-place sync-time refresh: touches only the meta text node inside the
  // link indicator, never the lamp or the veil structure.
  function updateLinkClock(l) {
    const meta = linkBtn.querySelector('.meta');
    if (!meta) return;
    meta.textContent = l.lastSync.wall ? `${t('link.sync')} ${fmtClock(l.lastSync.wall)}` : t('link.no_sync');
    const veilMeta = veil.hidden ? null : veil.querySelector('.mono');
    if (veilMeta) veilMeta.textContent = `${t('veil.last_sync')}: ${l.lastSync.wall ? `${fmtClock(l.lastSync.wall)} (${fmtAgo(l.lastSync.wall, Date.now(), t)})` : '—'} · ${t('veil.last_date')}: ${l.lastSync.gameDate || '—'}`;
  }

  // illumination (dim/restore) follows the link state
  let lastIllum = 1;
  let lastState = 'boot';
  function applyIllumination() {
    const l = store.get('link');
    const target = l.illumination ?? 1;
    const root = document.documentElement;
    if (target !== lastIllum) {
      root.classList.toggle('restoring', target > lastIllum);
      root.style.setProperty('--illum', String(target));
      ctx.ambience.setIllumination(target);
      ctx.sound.setIllumination(target);
      if (target < lastIllum && lastState !== 'boot') sound.play('dim');
      if (target > lastIllum && lastState !== 'boot') sound.play('restore');
      lastIllum = target;
      ctx.illumDuration = transitionDuration(lastState, l.state);
    }
    lastState = l.state;
  }

  // ---------- celestial quick switch ----------
  function renderCelestialIcon() {
    const th = ctx.themeEngine.current;
    mount(celBtn, celestialIcon(th ? th.content.celestial.icon : 'star'));
    celBtn.title = `${t('crown.celestial')}: ${th ? th.pack.name : '—'}`;
  }
  async function toggleCelestial(force) {
    const open = force !== undefined ? force : celPop.hidden;
    if (!open) { celPop.hidden = true; celBtn.setAttribute('aria-expanded', 'false'); return; }
    const r = celBtn.getBoundingClientRect();
    celPop.style.right = `${Math.max(8, window.innerWidth - r.right)}px`;
    const themes = ctx.packs.current.themes.filter((p) => p.valid);
    const cur = ctx.themeEngine.current && ctx.themeEngine.current.pack.id;
    mount(celPop,
      h('div', { class: 'label', style: { padding: '.3rem .4rem' } }, t('crown.celestial')),
      h('ul', { class: 'list' }, themes.map((p) => h('li', null, h('button', { type: 'button', class: 'item', role: 'menuitemradio', 'aria-checked': String(p.id === cur), 'aria-current': String(p.id === cur), on: { click: async () => { await ctx.applyThemeById(p.id); sound.play('confirm'); toggleCelestial(false); } } },
        h('span', { style: { width: '1.3rem', height: '1.3rem', color: 'var(--light)', display: 'inline-grid' } }, celestialIcon(themeIconGuess(p))),
        h('span', { class: 'grow' }, p.name, p.source === 'user' ? h('span', { class: 'badge-s', style: { marginLeft: '.4rem' } }, t('packs.community')) : null),
        p.id === cur ? icon('check') : null)))),
      h('a', { href: '#/settings/appearance', class: 'btn small ghost', style: { marginTop: '.3rem', width: '100%' }, on: { click: () => toggleCelestial(false) } }, t('crown.theme_settings')));
    celPop.hidden = false;
    celBtn.setAttribute('aria-expanded', 'true');
    celPop.querySelector('button')?.focus();
    sound.play('open');
  }
  function themeIconGuess(p) { return p.id === 'black-hole' ? 'blackhole' : p.id === 'yellow-star' ? 'sun' : 'star'; }
  document.addEventListener('pointerdown', (e) => { if (!celPop.hidden && !celPop.contains(e.target) && !celBtn.contains(e.target)) toggleCelestial(false); });

  // ---------- router ----------
  function parseRoute(hash) {
    const parts = String(hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);
    let page = parts[0] || 'overview';
    if (page === 'events') { openEvents(true); page = current || 'overview'; return { page, params: [] }; }
    if (!PAGES[page]) page = 'overview';
    return { page, params: parts.slice(1) };
  }
  function route() {
    const { page, params } = parseRoute(location.hash);
    if (page !== current) {
      if (current && pages.get(current)) { pages.get(current).el.hidden = true; pages.get(current).onHide?.(); }
      current = page;
      app.dataset.page = page;
      for (const [id, a] of navLinks) a.setAttribute('aria-current', id === page ? 'page' : 'false');
      let p = pages.get(page);
      if (!p) {
        try {
          p = PAGES[page](ctx);
        } catch (e) {
          console.error(e);
          p = { el: h('div', { class: 'page' }, stateBox('error', t('state.error'), t('shell.page_failed'), String(e && e.stack || e))) };
        }
        pages.set(page, p);
        // display:none cancels the entry animation. Showing the page starts it
        // again without reading layout between class changes.
        p.el.classList.add('page-enter');
        viewport.appendChild(p.el);
      }
      p.el.hidden = false;
      ctx.data.setRoute(page, { drawerOpen: drawer.classList.contains('open') });
      renderCrown();
    }
    pages.get(page)?.onShow?.(params);
  }
  window.addEventListener('hashchange', route);
  ctx.navigate = (hash) => {
    if (location.hash !== hash) history.pushState(null, '', hash);
    route();
  };
  rail.addEventListener('click', e => {
    const link = e.target.closest('a[data-page]');
    if (!link || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (link.hash !== location.hash) ctx.navigate(link.hash);
  });

  // ---------- event center ----------
  let evFilter = { cat: null, unread: false };
  let openSeq = null;
  let eventSignature;
  function toggleEvents(force) {
    const open = force !== undefined ? force : !evSheet.classList.contains('open');
    evSheet.classList.toggle('open', open);
    evSheet.setAttribute('aria-hidden', String(!open));
    evBtn.setAttribute('aria-pressed', String(open));
    if (open) { closeDrawer(); renderEvents(); sound.play('open'); evSheet.querySelector('button')?.focus(); } else sound.play('close');
  }
  function openEvents(on) { if (!evSheet.classList.contains('open') && on) toggleEvents(true); }
  function eventGroup(event) { return event?.automatic_pause?.window_id || event?.seq; }
  function renderEvents() {
    const es = store.get('eventsState');
    const groups = new Map();
    for (const event of ctx.events.list({ category: evFilter.cat })) {
      const key = eventGroup(event);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(event);
    }
    const list = [...groups.values()].filter(events => !evFilter.unread || events.some(event => !event.read));
    const currentWindow = store.get('status').data?.session?.desktop_execution?.automatic_pause?.window;
    const playerEvents = store.get('overview').data?.player_events;
    const open = ctx.events.get(openSeq);
    const execution = open?.refs?.request_id && store.get('executions').data?.executions?.find(row => row.request_id === open.refs.request_id);
    const signature = JSON.stringify([ctx.i18n.locale, evFilter, openSeq, list, es.counts, es.error,
      !!es.at, list.some(group => group[0]?.automatic_pause) ? playerEvents : null,
      open?.automatic_pause ? currentWindow : null, execution]);
    if (signature === eventSignature) return;
    eventSignature = signature;
    const head = h('div', { class: 'sheet-head' }, h('h2', null, t('events.title')),
      h('button', { type: 'button', class: 'btn small ghost', disabled: !es.counts.unread, on: { click: async () => { const r = await ctx.data.markAllRead(); if (!r.ok) ctx.flash(r.error.message); } } }, t('events.mark_all')),
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('common.close'), on: { click: () => toggleEvents(false) } }, icon('close')));
    const filters = h('div', { class: 'ev-filters' },
      h('div', { class: 'chips' },
        h('button', { type: 'button', class: 'chip', 'aria-pressed': String(!evFilter.cat), on: { click: () => { evFilter.cat = null; renderEvents(); } } }, t('events.all')),
        EVENT_CATS.map((c) => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(evFilter.cat === c), on: { click: () => { evFilter.cat = c; renderEvents(); } } }, t(`evcat.${c}`)))),
      h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: evFilter.unread, on: { change: (e) => { evFilter.unread = e.target.checked; renderEvents(); } } }), t('events.unread_only')));
    const body = h('div', { class: 'sheet-body' });
    if (es.error && !list.length) body.append(errorState(t, es.error, t('events.unavailable')));
    else if (!es.at && !list.length) body.append(stateBox('loading', t('state.loading')));
    else if (!list.length) body.append(stateBox('empty', null, t('events.none')));
    const openGroup = eventGroup(ctx.events.get(openSeq));
    for (const group of list.slice(0, 200)) {
      const ev = group[0];
      const expanded = openGroup === eventGroup(ev);
      const unread = group.some(event => !event.read);
      const pause = ev.automatic_pause;
      const live = (currentWindow?.submitted ?? -1) >= (pause?.submitted ?? -1)
        && (currentWindow?.submitted_during_player_pause ?? -1) >= (pause?.submitted_during_player_pause ?? -1);
      body.append(h('button', { type: 'button', class: `ev ${unread ? 'unread' : ''}`, 'aria-expanded': String(expanded), on: { click: () => openEvent(ev) } },
        lamp(ev.severity), h('span', { class: 'ttl' }, automaticPauseLabel(t, pause, playerEvents) || ev.title || ev.kind), unread ? h('span', { class: 'unread-dot', title: t('events.unread') }) : h('span'),
        h('span', { class: 'meta' }, `${t(`evcat.${ev.category}`, { default: ev.category })} · ${ev.game_date || '—'} · ${fmtAgo(ev.created_at, Date.now(), t)}${ev.requires_attention && !ev.acknowledged ? ` · ${t('events.needs_attention')}` : ''}`)));
      if (expanded) body.append(eventDetail(ev, live ? pauseWindowWithCounts(pause, currentWindow) : pause));
    }
    if (es.error && list.length) body.prepend(h('div', { class: 'notice-line' }, `${t('state.stale')}: ${es.error.message}`));
    const scrollTop = evSheet.querySelector('.sheet-body')?.scrollTop;
    mount(evSheet, head, filters, body);
    if (scrollTop) body.scrollTop = scrollTop;
  }
  async function openEvent(ev) {
    openSeq = eventGroup(ctx.events.get(openSeq)) === eventGroup(ev) ? null : ev.seq;
    renderEvents();
    // Opening an event is a deliberate player action → mark read (contract §5.4, Q7).
    if (openSeq === ev.seq) await markEventGroupRead(ev);
  }
  async function markEventGroupRead(ev) {
    const seqs = ctx.events.list({ unreadOnly: true }).filter(event => eventGroup(event) === eventGroup(ev)).map(event => event.seq);
    if (seqs.length) await ctx.data.markRead(seqs);
  }
  function eventDetail(ev, pause) {
    const refs = ev.refs || {};
    const exec = refs.request_id ? ((store.get('executions').data && store.get('executions').data.executions) || []).find((x) => x.request_id === refs.request_id) : null;
    const ledger = exec && classifyExecution(exec);
    const cls = ledger?.terminal || !ev.phase ? ledger : classifyExecution(ev);
    const go = eventRoute(ev);
    return h('div', { class: 'ev-detail' },
      pause ? h('div', { class: 'small wrap' }, automaticPauseDetail(t, pause))
        : ev.detail ? h('div', { class: 'small wrap' }, ev.detail) : null,
      cls ? h('div', { class: 'row' }, tierChip(t, cls.tier, cls.labelKey), cls.tier === 'accepted' ? h('span', { class: 'tiny dim' }, t('tier.accepted_note')) : null) : null,
      h('div', { class: 'row wrap-row' },
        ev.requires_attention && !ev.acknowledged ? h('button', { type: 'button', class: 'btn small primary', on: { click: async () => { const r = await ctx.data.acknowledge(ev.seq); if (!r.ok) ctx.flash(r.error.message); renderEvents(); } } }, t('events.ack')) : null,
        ev.acknowledged ? h('span', { class: 'tier t-ok' }, t('events.acked')) : null,
        go ? h('button', { type: 'button', class: 'btn small', on: { click: () => { toggleEvents(false); ctx.navigate(go); } } }, t('events.go')) : null),
      exec ? h('details', { class: 'more' }, h('summary', null, t('events.receipt')), jsonBlock(exec.receipt || exec)) : null,
      Object.keys(refs).length ? h('details', { class: 'more' }, h('summary', null, t('events.refs')), jsonBlock(refs)) : null);
  }
  ctx.openEventSeq = (seq) => { openSeq = seq; toggleEvents(true); const ev = ctx.events.get(seq); if (ev) markEventGroupRead(ev); };

  // ---------- toasts ----------
  const toastEls = new Map();
  let toastTimer = null;
  function pumpToasts() {
    const now = performance.now();
    const { shown, expired } = ctx.toasts.tick(now);
    for (const tst of shown) showToast(tst);
    for (const tst of expired) retractToast(tst.id);
    const visible = ctx.toasts.visible();
    for (const id of toastEls.keys()) if (!visible.some(v => v.id === id)) retractToast(id);
    for (const v of visible) {
      const el = toastEls.get(v.id);
      if (el && !v.persistent) el.bar.style.transform = `scaleX(${ctx.toasts.progress(v.id, now)})`;
    }
    const busy = ctx.toasts.visible().length || ctx.toasts.pending();
    clearTimeout(toastTimer);
    toastTimer = setTimeout(pumpToasts, busy ? 120 : 600);
  }
  function showToast(tst) {
    const ev = tst.event;
    const bar = h('i', { class: 'bar' });
    const el = h('div', { class: `toast ${ev.severity}`, role: ev.severity === 'critical' ? 'alert' : 'status' },
      lamp(ev.severity),
      h('span', { class: 'ttl', tabindex: 0, role: 'button', on: { click: () => { ctx.toasts.close(tst.id); removeToast(tst.id); ctx.openEventSeq(ev.seq); }, keydown: (e) => { if (e.key === 'Enter') e.currentTarget.click(); } } }, automaticPauseLabel(t, ev.automatic_pause, store.get('overview').data?.player_events) || ev.title || ev.kind),
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('toasts.dismiss'), title: t('toasts.dismiss_hint'), on: { click: () => { ctx.toasts.close(tst.id); retractToast(tst.id); } } }, icon('close')),
      ev.detail ? h('span', { class: 'det' }, ev.detail) : null,
      tst.persistent ? h('span', { class: 'persist' }, t('toasts.persistent')) : null,
      tst.persistent ? null : bar);
    el.bar = bar;
    el.addEventListener('pointerenter', () => ctx.toasts.pause(tst.id, performance.now()));
    el.addEventListener('pointerleave', () => ctx.toasts.resume(tst.id, performance.now()));
    el.addEventListener('focusin', () => ctx.toasts.pause(tst.id, performance.now()));
    el.addEventListener('focusout', () => ctx.toasts.resume(tst.id, performance.now()));
    toastEls.set(tst.id, el);
    toastsEl.appendChild(el);
    sound.play(ev.severity === 'critical' || ev.severity === 'warning' ? 'alert' : 'toast');
  }
  function removeToast(id) { const el = toastEls.get(id); if (el) { el.remove(); toastEls.delete(id); } }
  // Elegant retraction INTO the event center button. Never marks anything read.
  function retractToast(id) {
    const el = toastEls.get(id);
    if (!el) return;
    toastEls.delete(id);
    const from = el.getBoundingClientRect();
    const to = evBtn.getBoundingClientRect();
    const dx = to.left + to.width / 2 - (from.left + from.width / 2);
    const dy = to.top + to.height / 2 - (from.top + from.height / 2);
    sound.play('retract');
    const anim = el.animate([
      { transform: 'none', opacity: 1, filter: 'none' },
      { transform: `translate(${dx * 0.35}px, ${dy * 0.2}px) scale(.8)`, opacity: 0.85, offset: 0.35 },
      { transform: `translate(${dx}px, ${dy}px) scale(.06)`, opacity: 0, filter: 'blur(2px)' },
    ], { duration: ctx.reducedMotion ? 120 : 620, easing: 'cubic-bezier(.5,0,.2,1)' });
    anim.onfinish = () => { el.remove(); evBtn.animate([{ boxShadow: '0 0 0 0 var(--signal)' }, { boxShadow: '0 0 0 6px transparent' }], { duration: 500 }); };
  }

  function renderEventCount() {
    const c = store.get('eventsState').counts;
    evCount.hidden = !c.unread;
    evCount.textContent = c.unread > 99 ? '99+' : String(c.unread);
    evCount.classList.toggle('alert', c.critical > 0 || c.attention > 0);
    if (evSheet.classList.contains('open')) renderEvents();
    // rail badges: unread events per area
    const unread = ctx.events.list({ unreadOnly: true });
    const by = (cat) => unread.some((e) => e.category === cat);
    setBadge('diplomacy', by('diplomacy'));
    setBadge('military', by('military'));
    setBadge('command', by('department'));
    pumpToasts();
  }
  function setBadge(page, on) {
    const a = navLinks.get(page);
    let b = a.querySelector('.badge');
    if (on && !b) a.appendChild(h('span', { class: 'badge', 'aria-label': t('nav.badge') }));
    if (!on && b) b.remove();
  }

  // ---------- comms drawer ----------
  let drawerView = null;
  function toggleDrawer(force) {
    const open = force !== undefined ? force : !drawer.classList.contains('open');
    if (open && !drawerView) {
      drawerView = createConversationPanel(ctx, { compact: true, onClose: () => toggleDrawer(false) });
      drawer.appendChild(drawerView.el);
    }
    drawer.classList.toggle('open', open);
    drawer.setAttribute('aria-hidden', String(!open));
    commsBtn.setAttribute('aria-pressed', String(open));
    if (open) { toggleEvents(false); drawerView.onShow?.(); sound.play('open'); setTimeout(() => drawer.querySelector('textarea')?.focus(), 320); }
    else sound.play('close');
    ctx.data.setRoute(current, { drawerOpen: open });
  }
  function closeDrawer() { if (drawer.classList.contains('open')) toggleDrawer(false); }
  ctx.toggleDrawer = toggleDrawer;

  // ---------- keyboard ----------
  let gPending = false;
  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') { e.preventDefault(); toggleDrawer(); return; }
    if (e.key === 'Escape') {
      if (!celPop.hidden) toggleCelestial(false);
      else if (evSheet.classList.contains('open')) toggleEvents(false);
      else if (drawer.classList.contains('open')) toggleDrawer(false);
      return;
    }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    if (gPending) {
      gPending = false;
      const map = { o: 'overview', c: 'command', m: 'military', d: 'diplomacy', s: 'settings', e: 'events' };
      if (map[e.key]) { e.preventDefault(); ctx.navigate(`#/${map[e.key]}`); }
      return;
    }
    if (e.key === 'g') { gPending = true; setTimeout(() => { gPending = false; }, 1200); }
  });

  // ---------- first-entry hint: where the startup sequence can be skipped ----------
  function showCinematicHint() {
    if (document.querySelector('.hint-card')) return;
    let done = false;
    const close = (go) => {
      if (done) return;
      done = true;
      ctx.prefs.set({ hints: { cinematicSkip: true } });
      card.classList.add('out');
      setTimeout(() => card.remove(), 420);
      if (go) ctx.navigate('#/settings/startup');
    };
    const card = h('aside', { class: 'hint-card', role: 'status', 'aria-live': 'polite' },
      h('div', { class: 'label' }, t('hint.cinematic_head')),
      h('p', null, t('hint.cinematic_body')),
      h('div', { class: 'row' },
        h('button', { type: 'button', class: 'btn small', on: { click: () => close(true) } }, t('hint.cinematic_open')),
        h('button', { type: 'button', class: 'btn small ghost', on: { click: () => close(false) } }, t('hint.got_it'))));
    document.body.appendChild(card);
    setTimeout(() => close(false), 16000);
  }

  // ---------- flash (transient inline message for action results) ----------
  ctx.flash = (msg) => {
    const el = h('div', { class: 'toast warning', role: 'alert' }, lamp('caution'), h('span', { class: 'ttl' }, String(msg)), h('span'));
    toastsEl.appendChild(el);
    setTimeout(() => el.remove(), 6000);
  };

  // ---------- subscriptions ----------
  const refreshOpenEvents = () => { if (evSheet.classList.contains('open')) renderEvents(); };
  store.on('overview', () => { renderCrown(); refreshOpenEvents(); });
  store.on('status', () => { renderCrown(); refreshOpenEvents(); });
  store.on('executions', refreshOpenEvents);
  store.on('identity', renderCrown);
  store.on('link', () => { renderLink(); applyIllumination(); });
  store.on('eventsState', renderEventCount);
  ctx.onTheme(() => renderCelestialIcon());
  setInterval(() => { if (!veil.hidden) renderLink(); }, 5000);

  renderCrown(); renderLink(); renderCelestialIcon(); renderEventCount();
  if (!location.hash) history.replaceState(null, '', '#/overview');
  route();

  return { el: app, route, toggleEvents, toggleDrawer, showCinematicHint };
}
