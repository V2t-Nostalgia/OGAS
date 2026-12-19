// AI Command: the imperial government at work.
//   roster (departments as stations) · conversation · PlanBook, GameDate schedule & evidence
// The comms drawer embeds createConversationPanel — the same conversation store
// (ctx.conversation), so both views always agree (contract §5.6).

import { h, mount, patchList } from '../core/dom.js';
import { fmtAgo, humanize, fmtDateTime, fmtNumber, fmtQuoteAmount } from '../core/format.js';
import { CHAT_ROLES, MAX_MESSAGE, validateMessage } from '../logic/conversation.js';
import { archiveTargetText, classifyExecution, desktopActionLabel, executionHoldKey, mergeMismatchText, quoteCostRows, revocationText, saveEffectStageKey } from '../logic/execution.js';
import { groundingText } from '../logic/grounding.js';
import { eventOptionReason } from '../logic/game-diplomacy.js';
import { automaticPauseDetail, automaticPauseLabel, visiblePauseWindow } from '../logic/automatic-pause.js';
import { orderDepartments } from '../logic/overview.js';
import { planCards, scheduleTimeline, lastReplies, cadenceMonths, pendingCorrections, setupErrorsFor, dueInfo, isCurrentPlan, savedResearch } from '../logic/plans.js';
import { consoleEl, lamp, meter, tierChip, stateBox, errorState, staleNote, roleLabel, tabs, jsonBlock } from './ui.js';
import { icon } from './icons.js';
import { departmentWork } from './observation-panel.js';
import { createMergeDraft, mergeResult } from './merge-draft.js';
import { renderTimeline, refreshTimelineClocks } from './agent-timeline.js';
import { departmentObservations, scopedObservations } from './department-observations.js';
import { domainPanel } from './domain-queries.js';
import { createIntentQuote } from './intent-quote.js';

const SUGGEST = {
  supreme_leader: ['chat.suggest.supreme_1', 'chat.suggest.supreme_2'],
  economy: ['chat.suggest.economy_1', 'chat.suggest.economy_2'],
  diplomacy: ['chat.suggest.diplomacy_1', 'chat.suggest.diplomacy_2'],
  military: ['chat.suggest.military_1', 'chat.suggest.military_2'],
};

function actionLabel(ctx, action, fallback = humanize(action)) {
  const execution = ctx.store.get('status').data?.session?.desktop_execution;
  return desktopActionLabel(ctx.t, execution, action, ctx.i18n.locale, fallback);
}

// ---------------------------------------------------------------------------
// Conversation panel (full workspace and side drawer). One continuous timeline
// per minister: messages, reasoning, replies and tool calls in the order they
// happened, streaming as they happen.
export function createConversationPanel(ctx, { compact = false, onClose = null, role: initialRole = null, onRoleChange = null } = {}) {
  const { t, store } = ctx;
  const convo = ctx.conversation;
  let role = initialRole ?? (compact ? ctx.prefs.get().drawer.role : ctx.prefs.get().command.role);
  let draft = '';
  let stick = true;
  let interrupting = false;

  const chips = compact ? h('div', { class: 'role-bar chips', role: 'radiogroup', 'aria-label': t('chat.address') }) : null;
  const list = h('div', { class: 'messages', role: 'log', 'aria-live': 'polite', 'aria-label': t('chat.thread') });
  const counter = h('span', { class: 'tiny dim num' });
  const area = h('textarea', {
    rows: 3, maxLength: MAX_MESSAGE, placeholder: '', 'aria-label': t('chat.compose'),
    on: {
      input: (e) => { draft = e.target.value; renderComposerState(); },
      keydown: (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } },
    },
  });
  const interruptBtn = h('button', { type: 'button', class: 'btn small danger ghost', hidden: true, on: { click: () => interrupt() } }, t('chat.interrupt'));
  const sendBtn = h('button', { type: 'button', class: 'btn primary', on: { click: () => send() } }, icon('send'), t('chat.send'));
  const sendNote = h('span', { class: 'grow tiny dim' });
  const suggestions = h('div', { class: 'chips suggest' });
  function appendDraft(message) {
    draft = draft ? draft + '\n' + message : message;
    area.value = draft;
    area.focus();
    renderComposerState();
  }
  const merge = createMergeDraft(ctx, appendDraft);
  const composer = h('div', { class: 'composer' }, suggestions, merge.el, area, h('div', { class: 'bar' }, sendNote, interruptBtn, counter, sendBtn));
  // Factual session state that affects writes (a revoked harness, a rules/save
  // version split) stays visible next to the conversation. It never gates the
  // input: talking to a minister is always allowed.
  const notices = h('div', { class: 'chat-notices' });
  // The reader-following contract: programmatic follow scrolls and layout
  // clamping must never be mistaken for the reader scrolling away. We remember
  // the last position this panel itself scrolled to; a scroll event that lands
  // there is our own work, not input. Anything else is treated as the reader
  // repositioning and decides `stick` by distance from the bottom.
  let lastSetScroll = null;
  function followBottom() {
    list.scrollTop = list.scrollHeight;
    lastSetScroll = list.scrollTop;
  }
  list.addEventListener('scroll', () => {
    if (lastSetScroll !== null && Math.abs(list.scrollTop - lastSetScroll) <= 1) return;
    stick = list.scrollTop + list.clientHeight >= list.scrollHeight - 24;
  });

  const head = compact ? h('div', { class: 'sheet-head' },
    h('h2', null, t('drawer.title')),
    h('a', { href: `#/command/${role}`, class: 'btn small ghost', on: { click: () => onClose && onClose() } }, t('drawer.open_full')),
    h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('common.close'), on: { click: () => onClose && onClose() } }, icon('close'))) : null;
  const el = h('div', { class: `convo${compact ? ' compact' : ''}` }, head, chips, notices, list, composer);

  function roleState() { return convo.roleState(role); }

  function renderChips() {
    if (!chips) return;
    const depts = new Map(((store.get('overview').data || {}).departments || []).map((d) => [d.role, d]));
    // The chips carry continuously pulsing lamps; rebuilding them with identical
    // data restarts those animations. Skip when nothing visible changed.
    const sig = `${ctx.i18n.locale}|${role}|${CHAT_ROLES.map((r) => `${(depts.get(r) || {}).state || 'off'}:${convo.roleState(r).unread ? 1 : 0}`).join(',')}`;
    if (sig === chipsSig) return;
    chipsSig = sig;
    mount(chips, CHAT_ROLES.map((r) => h('button', {
      type: 'button', class: 'chip', role: 'radio', 'aria-checked': String(r === role), 'aria-pressed': String(r === role),
      on: { click: () => setRole(r) },
    }, lamp((depts.get(r) || {}).state || 'off'), roleLabel(t, r),
      convo.roleState(r).unread ? h('span', { class: 'unread-dot', 'aria-label': t('chat.unread') }) : null)));
    const a = head && head.querySelector('a');
    if (a) a.setAttribute('href', `#/command/${role}`);
  }
  let chipsSig = null;

  function renderMessages() {
    if (!CHAT_ROLES.includes(role)) {
      patchList(list, [{ key: 'invalid-role', create: () => errorState(t, { kind: 'validation', message: t('chat.err.role') }) }], 'timeline');
      return;
    }
    const st = roleState();
    const nearBottom = stick;
    const changed = renderTimeline(list, {
      t,
      entries: st.entries,
      echo: st.echo,
      queued: st.queued,
      onSendNow: (inputId) => convo.sendNow(role, inputId),
      loaded: st.loaded,
      loading: st.loading,
      error: st.error,
      introKey: `chat.intro.${role}`,
    });
    if (nearBottom && changed) followBottom();
    else if (nearBottom && st.entries.some((e) => e.streaming)) followBottom();
  }

  function renderComposerState() {
    composer.hidden = !CHAT_ROLES.includes(role);
    if (composer.hidden) return;
    const st = roleState();
    const len = draft.trim().length;
    const hasEmpire = ctx.identity && ctx.identity.country_id !== null && ctx.identity.country_id !== undefined;
    // Inserting a merge instruction is a write aid: it follows the game's write
    // availability, not the chat input (which is always available).
    const execution = store.get('status').data?.session?.desktop_execution;
    const writeReady = !!execution && !execution.reason
      && store.get('status').data?.session?.write_allowed !== false;
    merge.update(role === 'military', writeReady, draft, MAX_MESSAGE);
    counter.textContent = len > MAX_MESSAGE * 0.8 ? `${len} / ${MAX_MESSAGE}` : '';
    area.disabled = !hasEmpire;
    area.placeholder = t('chat.placeholder', { role: roleLabel(t, role) });
    sendBtn.disabled = !hasEmpire || !len || len > MAX_MESSAGE;
    interruptBtn.hidden = !st.running;
    interruptBtn.disabled = interrupting;
    const echoError = st.echo && st.echo.error;
    const noteText = echoError ? `${t('state.refused')}: ${echoError.message}` : t('chat.hint_send');
    if (noteText !== composerNoteText) {
      composerNoteText = noteText;
      sendNote.textContent = noteText;
      sendNote.classList.toggle('refused', !!echoError);
    }
    const empty = st.loaded && !st.entries.length;
    suggestions.hidden = !(empty && !draft);
    const sugSig = `${ctx.i18n.locale}|${role}`;
    if (!suggestions.hidden && sugSig !== suggestionsSig) {
      suggestionsSig = sugSig;
      mount(suggestions, (SUGGEST[role] || []).map((k) => h('button', { type: 'button', class: 'chip', on: { click: () => { draft = t(k); area.value = draft; area.focus(); renderComposerState(); } } }, t(k))));
    }
  }
  let composerNoteText = null;
  let suggestionsSig = null;

  async function send() {
    const err = validateMessage(role, draft);
    if (err) { ctx.sound.play('deny'); return; }
    const text = draft;
    const sentRole = role;
    drafts.set(sentRole, '');
    draft = ''; area.value = '';
    stick = true;
    ctx.sound.play('confirm');
    const res = await convo.send(sentRole, text);
    if (!res.ok) {
      if (!(sentRole === role ? draft : drafts.get(sentRole))) {
        drafts.set(sentRole, text);
        if (role === sentRole) { draft = text; area.value = text; }
      }
      ctx.sound.play('deny');
    }
    renderAll();
  }

  async function interrupt() {
    if (interrupting) return;
    interrupting = true;
    renderComposerState();
    await convo.interrupt(role);
    interrupting = false;
    renderComposerState();
  }

  function markViewed(viewed) {
    if (CHAT_ROLES.includes(role)) convo.markViewed(role, viewed);
  }

  function setRole(r) {
    if (r === role) return;
    markViewed(false);
    drafts.set(role, draft);
    role = r;
    markViewed(true);
    draft = drafts.get(role) || ''; area.value = draft;
    stick = true;
    ctx.sound.play('tap');
    if (CHAT_ROLES.includes(r)) ctx.prefs.set({ [compact ? 'drawer' : 'command']: { role: r } });
    if (onRoleChange) onRoleChange(r);
    renderAll();
  }

  function renderNotices() {
    const session = store.get('status').data?.session;
    const lock = revocationText(t, session?.autonomy_revocation_reason);
    const mismatch = session?.desktop_execution?.saved_rules_version_mismatch;
    const work = store.get('overview').data?.departments?.find(d => d.role === role)?.work;
    const sig = JSON.stringify([ctx.i18n.locale, role, lock, mismatch, work]);
    if (sig === noticesSig) return;
    noticesSig = sig;
    const panel = departmentWork(t, work, appendDraft);
    if (panel) panel.open = notices.querySelector('.dept-work')?.open && notices.dataset.role === role;
    notices.dataset.role = role;
    notices.hidden = !lock && !mismatch && !panel;
    mount(notices, panel,
      lock ? h('div', { class: 'notice-line alert', role: 'status' }, lock) : null,
      mismatch ? h('div', { class: 'notice-line save-rules-mismatch', role: 'status' },
        t('execution.hold.saved_rules_version_mismatch', mismatch)) : null);
  }
  let noticesSig = null;

  function renderAll() { renderChips(); renderMessages(); renderComposerState(); renderNotices(); }
  const drafts = new Map();

  // A completed turn may have revised plans or produced work: refresh real state.
  let completedTurns = new Set();
  function noticeTurnEnds() {
    for (const r of CHAT_ROLES) {
      for (const entry of convo.roleState(r).entries) {
        const mark = entry.endMark || (entry.event && entry.event.type === 'turn.completed' ? entry.event : null);
        if (!mark || !mark.turn_id || completedTurns.has(`${r}:${mark.turn_id}`)) continue;
        completedTurns.add(`${r}:${mark.turn_id}`);
        if (completedTurns.size > 400) completedTurns = new Set([...completedTurns].slice(-200));
        for (const k of ['plans', 'executions', 'overview', 'events']) ctx.data.refresh(k);
        if (mark.type === 'turn.completed' || !mark.type) ctx.sound.play('toast');
      }
    }
  }

  const unsubs = [
    // Interface language change: rows hold localized text captured at creation, rebuild once.
    ...(ctx.i18n && ctx.i18n.onChange ? [ctx.i18n.onChange(() => {
      patchList(list, [], 'timeline');
      chipsSig = null;
      renderAll();
    })] : []),
    convo.subscribe(() => {
      renderMessages(); renderComposerState(); renderChips();
      noticeTurnEnds();
    }),
    store.on('overview', () => { renderChips(); renderNotices(); }),
    // Merge-draft availability follows the write window; fleet choices follow the map.
    store.on('status', () => { renderComposerState(); renderNotices(); }),
    store.on('galaxy', () => { if (role === 'military') renderComposerState(); }),
  ];
  // In-place clock refresh: relative times and tool durations only.
  const tick = setInterval(() => refreshTimelineClocks(list, t), 1000);
  // Follow the bottom when the visible area or content height changes while the
  // reader is at the bottom: the window resizing or the composer expanding must
  // not hide the newest content. A reader who scrolled up is never pulled back.
  const resizeObserver = typeof ResizeObserver !== 'undefined'
    ? new ResizeObserver(() => { if (stick) followBottom(); })
    : null;
  if (resizeObserver) resizeObserver.observe(list);
  markViewed(true);
  renderAll();

  return {
    el,
    get role() { return role; },
    setRole,
    onShow() {
      markViewed(true);
      renderAll();
      if (!area.disabled) setTimeout(() => area.focus(), 60);
    },
    destroy() {
      markViewed(false);
      unsubs.forEach((u) => u());
      clearInterval(tick);
      if (resizeObserver) resizeObserver.disconnect();
    },
  };
}

function groundReasons(t, errors = []) {
  return errors.length ? h('ul', { class: 'grounding-reasons tiny' },
    [...new Set(errors.map((error) => groundingText(t, error)))].map((line) => h('li', { class: 'wrap' }, line))) : null;
}

function claimWarnings(t, claims = []) {
  return claims.length ? h('div', { class: 'grounding-note small' },
    tierChip(t, 'ungrounded'), ' ', t('grounding.strategy_claims'),
    claims.map((claim) => h('div', null,
      Number.isInteger(claim.index) ? t('grounding.claim_number', { n: claim.index + 1 }) : null,
      groundReasons(t, claim.errors)))) : null;
}

function priceLines(t, source, action) {
  return quoteCostRows(source, action).map(({ label, key, entries }) => h('div', { class: 'dim' },
    t('execution.cost.line', { label: t(label), value: key ? t(key) : entries.map(([resource, amount]) =>
      `${fmtQuoteAmount(amount)} ${t(`res.${resource}`, { default: humanize(resource) })}`).join(' · ') })));
}

function queryResult(ctx, query) {
  const { t } = ctx;
  const action = query.action_type;
  const label = actionLabel(ctx, action);
  return h('details', { class: 'more' },
    h('summary', null, t(`execution.query.${action}`, { default: t('execution.query.action', { action: label }) })),
    h('div', { class: 'tiny dim' }, t('execution.query.scope')),
    query.instances.length ? h('ul', { class: 'tiny' }, query.instances.map((row) => {
      const p = row.parameters || {};
      const source = row.parameter_sources;
      const specimen = archiveTargetText(t, p, source?.candidate_evidence?.before);
      return h('li', null,
        specimen ? [label, specimen].join(' · ')
          : action === 'move_fleet' ? t('execution.query.fleet', { fleet: p.fleet_id, system: p.destination_system_id })
          : action === 'merge_fleets' && p.other_fleet_id != null ? t('merge.pair', { first: p.fleet_id, second: p.other_fleet_id })
          : action === 'build_building' ? t('execution.query.building', { building: row.building ?? p.building_id, colony: row.colony ?? p.colony_id })
            : [label, ...Object.entries(p).filter(([, value]) => value != null).map(([key, value]) =>
              `${t(`execution.target.${key}`, { default: humanize(key) })} ${value}`)].join(' · '),
        source?.source === 'observed_save_hyperlane' ? h('div', { class: 'dim' },
          t('execution.query.lane', { system: source.origin_system_id, date: source.game_date }),
          h('span', { class: 'mono' }, ` · ${source.save_sha256}`)) : null,
        row.construction_cost ? h('div', { class: 'dim' }, t('execution.query.base_cost'),
          ' · ', Object.entries(row.construction_cost).map(([key, value]) => `${key} ${value}`).join(', ')) : null,
        priceLines(t, source, action),
        row.target_colony_queue ? h('div', { class: 'dim' }, t('execution.query.queue', {
          count: row.target_colony_queue.queued_items, date: row.target_colony_queue.observed_game_date,
        })) : null);
    })) : h('div', { class: 'verbatim small' }, query.reason || query.status));
}

// ---------------------------------------------------------------------------
// Full AI Command workspace
export function createCommandPage(ctx) {
  const { t, store } = ctx;
  const roster = consoleEl({ title: t('command.government'), cls: 'roster' });
  const panel = createConversationPanel(ctx, { onRoleChange: () => { renderRoster(); renderConvoHead(); renderRight(); } });
  const convoHeadAside = h('span');
  const convoConsole = consoleEl({ title: t('command.conversation'), cls: 'convo-console flush open', body: panel.el, headExtra: convoHeadAside });
  convoConsole.bodyEl.style.display = 'flex';
  const right = consoleEl({ title: t('command.planbook'), cls: 'planbook' });
  const grid = h('div', { class: 'cmd-grid' }, roster, convoConsole, right);
  const el = h('div', { class: 'page', id: 'page-command' }, grid);
  let tab = 'plans';
  const openExec = new Set();
  let rosterSigPrev = null;
  let rightSigPrev = null;
  let researchObservation = null;
  let requestedResearchSnapshot = null;
  let disposed = false;
  let quotePanel = null;
  let quoteTabsSig = null;
  const quoteTabs = h('div');

  function renderRoster() {
    const ov = store.get('overview').data;
    const insp = store.get('plans').data;
    const cards = planCards(insp, store.get('executions').data?.executions);
    const replies = ctx.conversation.lastReplies();
    const depts = orderDepartments((ov && ov.departments) || []);
    // The department lamps pulse continuously; a same-data poll must not rebuild
    // the roster (that is the largest flicker source outside the chat itself).
    const gv = ov?.governance || {};
    const rosterSig = JSON.stringify([ctx.i18n.locale, panel.role, !!ov, depts,
      cards.map(c => [c.plan_id, c.progress]), replies, insp?.config_setup_errors, insp?.cadence,
      insp?.config?.effective_review_months, gv.governed, gv.autonomy_enabled, gv.execution_authorized,
      store.get('overview').error]);
    if (rosterSig === rosterSigPrev) { refreshRosterClocks(); return; }
    rosterSigPrev = rosterSig;
    if (!ov) { mount(roster.bodyEl, store.get('overview').error ? errorState(t, store.get('overview').error) : stateBox('loading', t('state.loading'))); return; }
    const items = depts.map((d) => {
      const plan = d.active_plan;
      const progress = cards.find(card => card.plan_id === plan?.plan_id)?.progress || plan;
      const cad = cadenceMonths(insp, d.role);
      const errs = setupErrorsFor(insp, d.role).filter((e) => !String(e).startsWith('model_not_configured'));
      return h('button', { type: 'button', class: 'dept-btn', 'aria-pressed': String(panel.role === d.role), on: { click: () => { panel.setRole(d.role); history.replaceState(null, '', `#/command/${d.role}`); } } },
        lamp(d.state, t(`dept.state.${d.state}`, { default: d.state })),
        h('span', { class: 'nm' }, d.label ? roleLabel(t, d.role) : d.role),
        h('span', { class: 'sub' }, [
          t(`dept.state.${d.state}`, { default: d.state }),
          d.model || (d.configured ? null : t('dept.no_model')),
          d.turn_started_at ? t('command.started', { ago: fmtAgo(d.turn_started_at, Date.now(), t) }) : null,
          d.last_observation_at ? t('command.observed', { ago: fmtAgo(d.last_observation_at, Date.now(), t) }) : null,
          replies[d.role] ? t('command.replied', { ago: fmtAgo(replies[d.role], Date.now(), t) }) : null,
          cad ? t('command.cadence', { span: spanLabel(t, cad) }) : null,
        ].filter(Boolean).join(' · ')),
        plan ? h('span', { class: 'plan-mini' }, h('span', { class: 'ellipsis' }, plan.title || plan.plan_id),
          progress.total ? h('span', { class: 'num tiny' }, `${progress.done}/${progress.total}`) : null,
          progress.total ? meter(progress.done / progress.total, progress.done === progress.total ? 'ok' : '') : null,
          progress.failed ? h('span', { class: 'tiny' }, ctx.plural('command.failed_n', progress.failed)) : null,
          progress.uncertain ? h('span', { class: 'tiny' }, ctx.plural('command.uncertain_n', progress.uncertain)) : null) : null,
        d.error ? h('span', { class: 'err-mini' }, d.error) : null,
        errs.length ? h('span', { class: 'err-mini' }, errs.join(', ')) : null);
    });
    mount(roster.bodyEl,
      staleNote(t, store.get('overview')),
      h('div', { class: 'col', style: { gap: '.1rem' } }, items),
      h('div', { class: 'gov-summary' },
        h('div', { class: 'label' }, t('overview.governance')),
        h('div', { class: 'flagset' },
          h('span', { class: `flag ${gv.governed ? 'on' : 'off'}` }, gv.governed ? t('overview.gov_governed') : t('overview.gov_not_governed')),
          h('span', { class: `flag ${gv.autonomy_enabled ? 'on' : 'off'}` }, gv.autonomy_enabled ? t('overview.gov_autonomy') : t('overview.gov_manual')),
          h('span', { class: `flag ${gv.execution_authorized ? 'on' : 'off'}` }, gv.execution_authorized ? t('overview.gov_exec') : t('overview.gov_no_exec'))),
        h('p', { class: 'tiny dim' }, t('command.working_note')),
        h('a', { href: '#/settings/empires', class: 'btn small ghost' }, t('command.configure'))));
  }

  function renderConvoHead() {
    const ov = store.get('overview').data;
    const d = ((ov && ov.departments) || []).find((x) => x.role === panel.role);
    const sig = JSON.stringify([ctx.i18n.locale, panel.role, !!d, d?.model]);
    if (sig === convoHeadSig) return;
    convoHeadSig = sig;
    convoConsole.querySelector('.console-head h2').textContent = roleLabel(t, panel.role);
    mount(convoHeadAside, d ? h('span', { class: 'tiny dim mono' }, d.model || t('dept.no_model')) : null);
  }
  let convoHeadSig = null;

  // "Replied N min ago" ages in place inside the roster subtitles.
  function refreshRosterClocks() {
    const replies = ctx.conversation.lastReplies();
    const ov = store.get('overview').data;
    const depts = orderDepartments((ov && ov.departments) || []);
    const insp = store.get('plans').data;
    const spans = roster.bodyEl.querySelectorAll('.dept-btn .sub');
    depts.forEach((d, i) => {
      const span = spans[i];
      if (!span) return;
      if (!replies[d.role]) return; // nothing time-dependent to update
      const cad = cadenceMonths(insp, d.role);
      span.textContent = [
        t(`dept.state.${d.state}`, { default: d.state }),
        d.model || (d.configured ? null : t('dept.no_model')),
        t('command.replied', { ago: fmtAgo(replies[d.role], Date.now(), t) }),
        cad ? t('command.cadence', { span: spanLabel(t, cad) }) : null,
      ].filter(Boolean).join(' · ');
    });
  }

  // ---- right column: PlanBook · schedule · evidence · corrections
  function renderRight() {
    const slice = store.get('plans');
    const insp = slice.data;
    const corr = pendingCorrections(insp);
    const execs = ((store.get('executions').data || {}).executions) || [];
    // The PlanBook contains animated meters and chips; same inputs, same DOM.
    const executions = store.get('executions');
    const execution = store.get('status').data?.session?.desktop_execution;
    const items = [['plans', t('command.tab.plans')], ['schedule', t('command.tab.schedule')], ['evidence', t('command.tab.evidence'), execs.filter((x) => ['uncertain'].includes(classifyExecution(x).phase)).length || null], ['corrections', t('command.tab.corrections'), corr.length || null], ['quotes', t('intent_quote.tab')], ['domains', t('domain.tab')]];
    const tabBar = () => tabs(items, tab, (id) => { tab = id; ctx.sound.play('tap'); renderRight(); }, { label: t('command.planbook') });
    if (tab === 'quotes') {
      const sig = JSON.stringify([ctx.i18n.locale, items]);
      if (sig !== quoteTabsSig) { quoteTabsSig = sig; mount(quoteTabs, tabBar()); }
      quotePanel ??= createIntentQuote(ctx);
      quotePanel.update();
      if (rightSigPrev !== 'quotes') {
        rightSigPrev = 'quotes';
        right.bodyEl.before(quotePanel.banner);
        mount(right.bodyEl, quoteTabs, h('div', { class: 'tab-body' }, quotePanel.el));
        right.bodyEl.scrollTop = 0;
        quotePanel.refresh();
      }
      return;
    }
    quotePanel?.banner.remove();
    if (tab === 'domains') {
      const sig = JSON.stringify(['domains', ctx.i18n.locale, ctx.identity.country_id, ctx.identity.session_id,
        store.get('overview').data?.observation?.revision]);
      if (sig !== rightSigPrev) {
        rightSigPrev = sig;
        mount(right.bodyEl, tabBar(), h('div', { class: 'tab-body' }, domainPanel(ctx, execution)));
        right.bodyEl.scrollTop = 0;
      }
      return;
    }
    const observed = tab === 'evidence' ? scopedObservations(store.get('status').data?.jobs, ctx.identity) : [];
    const rightSig = JSON.stringify([observed, ctx.i18n.locale, tab, insp, execs, slice.error,
      (tab === 'plans' || tab === 'schedule') ? gameDate() : null,
      tab === 'plans' ? [panel.role, store.get('overview').data?.player_events, researchObservation,
        currentPauseReview(), planQueryResults()] : null,
      tab === 'evidence' ? [!!executions.data, executions.error, execution?.follows_latest, [...openExec],
        execs.filter(x => x.action_type === 'merge_fleets').map(x => mergeResult(ctx, x.save_evidence))] : null]);
    if (rightSig === rightSigPrev) return;
    rightSigPrev = rightSig;
    let body;
    if (tab === 'evidence') body = [departmentObservations(t, observed), renderEvidence(execs)];
    else if (!insp) body = slice.error ? errorState(t, slice.error, t('command.plans_unavailable')) : stateBox('loading', t('state.loading'), t('command.plans_loading'));
    else if (tab === 'plans') body = renderPlans(insp);
    else if (tab === 'schedule') body = renderSchedule(insp);
    else body = renderCorrections(corr);
    const events = tab === 'plans' ? store.get('overview').data?.player_events : null;
    mount(right.bodyEl, tabBar(), staleNote(t, slice), h('div', { class: 'tab-body' },
      renderPlayerEvents(t, events), body));
  }

  function gameDate() {
    const ov = store.get('overview').data;
    return (ov && ov.observation && ov.observation.game_date) || null;
  }

  function currentPauseReview() {
    const execution = store.get('status').data?.session?.desktop_execution;
    const pause = visiblePauseWindow(execution?.automatic_pause, execution?.paused);
    return ['planning', 'waiting_for_pause'].includes(pause?.phase) ? pause : null;
  }

  function planQueryResults() {
    return (store.get('status').data?.jobs || []).flatMap(job => job.result?.query_results || []);
  }

  function renderPlans(insp) {
    const cards = planCards(insp, store.get('executions').data?.executions);
    const pause = currentPauseReview();
    const review = pause
      ? h('div', { class: 'notice-line' }, h('div', { class: 'col' }, automaticPauseLabel(t, pause),
        pause.phase === 'waiting_for_pause' ? h('span', { class: 'tiny dim' }, automaticPauseDetail(t, pause)) : null))
      : null;
    loadAdvisoryResearch(cards);
    const leader = insp.leader_context;
    const strategy = leader?.strategy_summary ? h('article', { class: 'plan-card' },
      h('h4', null, t('command.leader_strategy')),
      insp.read_only_planning ? h('div', { class: 'tiny dim' }, t('advice.save_date', { date: leader.game_date || t('common.unknown') })) : null,
      h('p', { class: 'small wrap' }, leader.strategy_summary),
      claimWarnings(t, leader.ungrounded_claims)) : null;
    const errs = insp.config_setup_errors || [];
    const head = errs.length ? h('details', { class: 'more setup' }, h('summary', null, ctx.plural('command.setup_errors', errs.length)), h('ul', { class: 'tiny' }, errs.map((e) => h('li', null, setupErrorText(t, e))))) : null;
    if (!cards.length) return h('div', null, review, head, strategy,
      review ? null : stateBox('empty', t('command.no_plans_head'), t('command.no_plans')));
    const active = cards.filter((c) => isCurrentPlan(c.status));
    const earlier = cards.filter((c) => !isCurrentPlan(c.status));
    const gd = gameDate();
    const focus = active.filter((c) => c.role === panel.role);
    const others = active.filter((c) => c.role !== panel.role);
    return h('div', null, review, head, strategy,
      [...focus, ...others].map((c) => planCard(c, gd)),
      earlier.length ? h('details', { class: 'more' }, h('summary', null, ctx.plural('command.earlier_plans', earlier.length)), earlier.map((c) => planCard(c, gd))) : null,
      h('p', { class: 'tiny dim' }, t('command.plans_readonly')));
  }

  async function loadAdvisoryResearch(cards) {
    const snapshot = store.get('overview').data?.observation?.snapshot_id;
    if (!snapshot || requestedResearchSnapshot === snapshot || !cards.some((card) => card.observation?.snapshot === snapshot
        && card.tasks.some((task) => task.suggested && task.action?.action_type === 'recommend_research'))) return;
    requestedResearchSnapshot = snapshot;
    const res = await ctx.api.get(`empires/${ctx.identity.country_id}/state`);
    if (disposed || !res.ok || snapshot !== requestedResearchSnapshot || res.data?.snapshot_id !== snapshot) return;
    researchObservation = res.data;
    if (tab === 'plans') renderRight();
  }

  function adviceDetails(tk, observation) {
    const args = tk.action.arguments || {};
    if (tk.action.action_type === 'recommend_research') {
      const research = savedResearch(researchObservation, observation?.snapshot, args.area);
      const unknown = t('common.unknown');
      return [
        h('span', { class: 'tiny wrap' }, t('advice.research', {
          area: t(`area.${args.area}`, { default: unknown }), technology: args.technology_key,
          selection: t(args.selection === 'keep' ? 'advice.research_keep' : 'advice.research_start'),
        })),
        h('span', { class: 'tiny dim wrap' }, t('advice.current_queue', { value: research.current ?? (research.empty ? t('advice.empty_queue') : unknown) })),
        h('span', { class: 'tiny dim wrap' }, t('advice.saved_candidates', { value: research.candidates ? (research.candidates.join(', ') || t('common.none')) : unknown })),
        h('span', { class: 'tiny dim wrap' }, t('advice.research_progress', { value: research.progress === null ? unknown : fmtNumber(research.progress) })),
      ];
    }
    if (tk.action.action_type === 'recommend_building') return [
      h('span', { class: 'tiny wrap' }, t('advice.building', { ...args })),
      h('span', { class: 'tiny dim wrap' }, t('advice.building_source')),
    ];
    const location = tk.action.action_type === 'recommend_hold' ? t('advice.hold', args)
      : tk.action.action_type === 'recommend_move' ? t('advice.move', args) : null;
    return [
      location ? h('span', { class: 'tiny wrap' }, location) : null,
      args.condition ? h('span', { class: 'tiny dim wrap' }, t('advice.recheck', { condition: args.condition })) : null,
    ];
  }

  function planCard(c, gd) {
    const p = c.progress;
    const queries = planQueryResults().filter(query => query.plan_id === c.plan_id);
    return h('article', { class: `plan-card${isCurrentPlan(c.status) ? '' : ' past'}${c.status === 'advisory' ? ' advisory' : ''}` },
      h('header', { class: 'row' }, h('span', { class: 'badge-s' }, roleLabel(t, c.role)), h('span', { class: 'tiny dim' }, `${t('command.revision')} ${c.revision ?? '—'}`),
        h('span', { class: 'grow' }), c.status === 'advisory' ? h('span', { class: 'prov info' }, t('command.advisory')) : c.status !== 'active' ? h('span', { class: 'tier t-muted' }, humanize(c.status)) : null),
      h('h4', null, c.title || c.plan_id),
      c.advisory ? h('div', { class: 'tiny dim' }, t('advice.save_date', { date: c.observation?.date || t('common.unknown') })) : null,
      c.objective ? h('div', { class: 'obj' }, c.objective) : null,
      c.summary ? h('details', { class: 'more' }, h('summary', null, t('command.strategy')), h('div', { class: 'small wrap' }, c.summary)) : null,
      p.total ? h('div', { class: 'row tiny dim' }, h('span', { class: 'grow' }, t('command.progress', { done: p.done, total: p.total })),
        p.accepted ? h('span', null, ctx.plural('command.awaiting_verification', p.accepted)) : null,
        p.uncertain ? h('span', { style: { color: 'var(--uncertain)' } }, ctx.plural('command.uncertain_n', p.uncertain)) : null,
        p.failed ? h('span', { style: { color: 'var(--alert)' } }, ctx.plural('command.failed_n', p.failed)) : null) : null,
      p.total ? meter(p.done / p.total, p.done === p.total ? 'ok' : '') : null,
      queries.map((query) => queryResult(ctx, query)),
      h('div', { class: 'tasks' }, c.tasks.map((tk) => {
        if (tk.state === 'ungrounded') return h('div', { class: 'task ungrounded' },
          tierChip(t, 'ungrounded'), h('div', { class: 'col wrap' }, h('span', null, tk.title || tk.node_id),
            groundReasons(t, tk.blockedBy.length ? (tk.grounding_errors || []).filter((error) => !error.startsWith('dependency ')) : tk.grounding_errors),
            tk.blockedBy.map((task) => h('span', { class: 'tiny dim' }, t('grounding.dependency', { task })))));
        if (tk.suggested) return h('div', { class: 'task suggested' },
          tierChip(t, 'proposal', 'command.suggested'), h('div', { class: 'col wrap' },
            h('span', null, tk.title || tk.node_id), adviceDetails(tk, c.observation)));
        const due = tk.due ? dueText(tk.due, gd) : null;
        const receiptState = tk.receiptView;
        return h('div', { class: 'task' },
          tierChip(t, receiptState?.tier || tk.tier, receiptState?.labelKey || (tk.suggested ? 'command.suggested' : null)),
          h('div', { class: 'col', style: { gap: '.1rem' } },
            h('span', null, tk.title || tk.node_id),
            tk.action?.action_type ? h('span', { class: 'tiny dim mono' },
              actionLabel(ctx, tk.action.action_type)) : null,
            tk.action?.action_type === 'diplomacy_action' ? h('span', { class: 'tiny dim' }, t('dip.political_scope')) : null,
            (tk.depends_on || []).length ? h('span', { class: 'tiny dim' }, t('command.depends', { list: tk.depends_on.join(', ') })) : null,
            tk.failure ? h('details', { class: 'more' },
              h('summary', null, t(executionHoldKey(tk.failure) || 'common.details')), jsonBlock(tk.failure)) : null,
            tk.intent && tk.intent.receipt ? h('details', { class: 'more' }, h('summary', null, t('command.receipt')), jsonBlock(tk.intent.receipt)) : null),
          due ? h('span', { class: `due ${due.kind}` }, due.text) : h('span'));
      })));
  }

  function dueText(due, gd) {
    const { due: d, days, kind } = dueInfo(due, gd);
    if (!d) return null;
    let rel = '';
    if (days !== null) rel = days < 0 ? t('command.overdue', { span: spanLabel(t, Math.round(-days / 30)) }) : days === 0 ? t('command.today') : t('command.in', { span: spanLabel(t, Math.max(1, Math.round(days / 30))) });
    return { text: rel ? `${d} · ${rel}` : d, kind };
  }

  function renderSchedule(insp) {
    const gd = gameDate();
    const rows = scheduleTimeline(insp, gd);
    if (!rows.length) return stateBox('empty', null, t('command.schedule_empty'));
    return h('div', null,
      h('p', { class: 'tiny dim' }, t('command.schedule_note', { date: gd || '—' })),
      h('div', { class: 'timeline' }, rows.map((s) => h('div', { class: `tl-item${s.kind === 'overdue' ? ' past' : ''}` },
        h('div', { class: 'row' }, h('span', { class: 'd' }, s.due || '—'), h('span', { class: 'badge-s' }, roleLabel(t, s.role)), h('span', { class: 'grow' }), tierChip(t, s.tier)),
        h('div', { class: 'small' }, s.title || s.node_id),
        s.action_type ? h('div', { class: 'tiny dim mono' }, actionLabel(ctx, s.action_type)) : null))));
  }

  function renderEvidence(execs) {
    const slice = store.get('executions');
    if (!slice.data && slice.error) return errorState(t, slice.error, t('command.evidence_unavailable'));
    if (!slice.data) return stateBox('loading', t('state.loading'));
    const autosave = store.get('status').data?.session?.desktop_execution;
    const note = autosave && h('p', { class: 'tiny dim' }, t(autosave.follows_latest ? 'execution.autosave' : 'execution.autosave_pinned'));
    if (!execs.length) return h('div', null, note, stateBox('empty', t('command.evidence_empty_head'), t('command.evidence_empty')), tierLegend());
    return h('div', null, staleNote(t, slice), note, tierLegend(), execs.map((x) => {
      const c = classifyExecution(x);
      const hold = executionHoldKey(x.error);
      const discarded = x.raw_state === 'discarded_after_revalidation';
      const open = openExec.has(x.request_id);
      const savedStage = c.phase === 'verified' && saveEffectStageKey(x.save_evidence, x.action_type);
      const mismatch = mergeMismatchText(t, x.save_evidence);
      const merged = x.action_type === 'merge_fleets' && c.phase === 'verified' && mergeResult(ctx, x.save_evidence);
      const choice = x.arguments?.option_index;
      const eventSaved = x.action_type === 'select_event_option' && x.raw_state === 'confirmed_by_save'
        && Number.isInteger(choice) && x.save_evidence?.save_date;
      return h('div', { class: 'exec-wrap' },
        h('button', { type: 'button', class: 'exec-row', 'aria-expanded': String(open), on: { click: () => { if (open) openExec.delete(x.request_id); else openExec.add(x.request_id); renderRight(); } } },
          tierChip(t, c.tier, c.labelKey),
          h('span', { class: 'ellipsis' }, actionLabel(ctx, x.action_type, humanize(x.action_type || x.summary || x.request_id)),
            h('span', { class: 'tiny dim' }, ` · ${t(`origin.${x.origin}`, { default: x.origin })}`),
            savedStage ? h('span', { class: 'tiny dim' }, ` · ${t(savedStage)}`) : null,
            !eventSaved && x.save_evidence?.save_date ? h('span', { class: 'tiny dim num' },
              ` · ${t('gdip.month_save', { date: x.save_evidence.save_date })}`) : null),
          h('span', { class: 'tiny dim num' }, fmtAgo(x.created_at, Date.now(), t))),
        c.progressNote ? h('div', { class: 'tiny dim wrap' }, t(c.progressNote)) : null,
        eventSaved ? h('div', { class: 'tiny dim' }, t('execution.receipt.event_choice_detail', {
          date: x.save_evidence.save_date, number: choice + 1,
        })) : null,
        mismatch ? h('div', { class: 'notice-line alert', role: 'status' }, mismatch) : null,
        merged ? h('div', { class: 'small wrap' }, merged) : null,
        open ? h('div', { class: 'exec-detail' },
          c.tier === 'accepted' && !c.progressNote ? h('div', { class: 'tiny dim' }, t('tier.accepted_note')) : null,
          c.tier === 'recorded' ? h('div', { class: 'tiny dim' }, t('tier.recorded_note')) : null,
          c.tier === 'uncertain' ? h('div', { class: 'tiny', style: { color: 'var(--uncertain)' } }, t('tier.uncertain_note')) : null,
          discarded ? h('div', { class: 'small wrap' }, t(hold || 'execution.receipt.live_check_help'))
            : x.error && !mismatch ? h('div', { class: 'verbatim small' }, hold ? t(hold) : x.error) : null,
          x.save_evidence?.save_name ? h('div', { class: 'small' }, t('execution.save_source', {
            name: x.save_evidence.save_name, date: x.save_evidence.save_date,
          })) : null,
          archiveTargetText(t, x.save_evidence?.expected, x.save_evidence?.observed?.before) || null,
          priceLines(t, x.validated_price, x.action_type),
          x.save_evidence ? h('details', { class: 'more' }, h('summary', null, t('command.receipt')), jsonBlock(x.save_evidence)) : null,
          h('div', { class: 'tiny dim mono' }, `${x.request_id} · ${fmtDateTime(x.created_at)} · ${x.raw_state}`),
          x.arguments ? h('details', { class: 'more' }, h('summary', null, t('command.arguments')), jsonBlock(x.arguments)) : null,
          h('details', { class: 'more' }, h('summary', null, t('events.receipt')),
            discarded && x.error ? h('div', { class: 'verbatim small' }, x.error) : null, jsonBlock(x.receipt || {}))) : null);
    }));
  }

  function tierLegend() {
    return h('div', { class: 'ladder legend' }, ['submitted', 'accepted', 'verified', 'recorded', 'uncertain', 'failed'].map((k) => tierChip(t, k)),
      h('span', { class: 'tiny dim' }, t('command.ladder_note')));
  }

  function renderCorrections(corr) {
    if (!corr.length) return stateBox('empty', null, t('command.corrections_empty'));
    return h('div', null, corr.map((c) => h('div', { class: 'plan-card' },
      h('div', { class: 'row' }, tierChip(t, 'deferred'), h('span', { class: 'badge-s' }, roleLabel(t, c.role)), h('span', { class: 'grow' }), h('span', { class: 'tiny dim num' }, fmtAgo(c.created_at, Date.now(), t))),
      h('div', { class: 'small' }, t('command.correction_detail', { expected: fmtVal(c.expected), observed: fmtVal(c.observed) })),
      h('div', { class: 'tiny dim mono' }, `${c.plan_id || '—'} · ${c.node_id || '—'}`))),
      h('p', { class: 'tiny dim' }, t('command.corrections_note')));
  }

  const unsubs = [
    store.on('status', () => { if (tab === 'plans' || tab === 'evidence') renderRight(); }),
    store.on('overview', () => {
      renderRoster(); renderConvoHead();
      if (tab === 'plans' || tab === 'schedule' || tab === 'quotes') renderRight();
    }),
    store.on('plans', () => { renderRoster(); renderRight(); }),
    store.on('executions', () => { renderRoster(); renderRight(); }),
    store.on('galaxy', () => { if (tab === 'evidence') renderRight(); }),
    ctx.conversation.subscribe(() => renderRoster()),
  ];
  renderRoster(); renderConvoHead(); renderRight();

  return {
    el,
    onShow(params) {
      const refreshQuote = tab === 'quotes' && rightSigPrev === 'quotes';
      if (params && params[0]) panel.setRole(params[0]);
      panel.onShow();
      renderRoster(); renderConvoHead(); renderRight();
      if (refreshQuote) quotePanel.refresh();
    },
    destroy() { disposed = true; unsubs.forEach((u) => u()); panel.destroy(); quotePanel?.destroy(); },
  };
}

function fmtVal(v) { if (v === null || v === undefined) return '—'; return typeof v === 'object' ? JSON.stringify(v) : String(v); }

// "48 months" → "4 years"; months → localized span.
export function renderPlayerEvents(t, inbox) {
  if (!inbox?.items?.length) return null;
  const headings = {
    scheduled: t('player_events.scheduled'),
    readiness_unknown: t('player_events.readiness_unknown'),
    waiting_for_player: t('player_events.waiting'),
  };
  return h('section', { 'aria-label': t('player_events.title') },
    h('h3', { class: 'label' }, t('player_events.title')),
    inbox.items.map((event) => {
      const live = event.source === 'runtime';
      return h('article', { class: 'plan-card' },
        h('h4', { class: 'wrap' }, event.title || event.event_key),
        h('div', { class: 'small dim' },
          live ? headings.waiting_for_player : (headings[event.status] || headings.readiness_unknown),
          ' · ', roleLabel(t, event.department)),
        h('p', { class: 'tiny dim wrap' }, t(live ? 'player_events.live_source' : 'player_events.save_source')),
        !live && inbox.game_date ? h('div', { class: 'tiny dim' }, t('advice.save_date', { date: inbox.game_date })) : null,
        event.date ? h('div', { class: 'tiny dim' }, t('player_events.event_date', { date: event.date })) : null,
        event.options.length ? h('ul', { class: 'small' }, event.options.map((option) => {
          const text = option.labels.map(label => label.text === label.key ? null : label.text).filter(Boolean).join(' / ')
            || t('player_events.unnamed', { n: option.definition_ordinal + 1 });
          const availability = live && typeof option.available === 'boolean'
            ? t(option.available ? 'player_events.available' : 'player_events.unavailable')
            : t('player_events.unknown');
          return h('li', { class: 'wrap' }, text, ' · ', h('span', { class: 'tiny dim' }, availability),
            live && option.available === false ? h('div', { class: 'verbatim' }, eventOptionReason(t, option)) : null);
        })) : h('div', { class: 'tiny dim' }, t('player_events.options_unknown')),
        event.options_truncated ? h('div', { class: 'tiny dim' }, t('player_events.more_options')) : null);
    }),
    inbox.truncated ? h('p', { class: 'tiny dim' }, t('player_events.more_events')) : null);
}

export function spanLabel(t, months) {
  const m = Math.max(0, Math.round(Number(months) || 0));
  if (m >= 12 && m % 12 === 0) return t('span.years', { n: m / 12 });
  if (m >= 12) return t('span.years_months', { y: Math.floor(m / 12), m: m % 12 });
  return t('span.months', { n: m });
}

export function setupErrorText(t, code) {
  const s = String(code);
  const [kind, rest] = [s.split(':')[0], s.split(':').slice(1).join(':')];
  const experts = kind === 'hima_experts_not_configured' && /^need_(\d+)_got_(\d+)$/.exec(rest);
  if (experts) return t('platform.expert_count', { required: experts[1], actual: experts[2] });
  const role = rest === 'supreme' ? 'supreme_leader' : rest;
  const roleText = CHAT_ROLES.includes(role) ? roleLabel(t, role) : rest;
  return t(`setup.${kind}`, { role: roleText, detail: rest, default: s });
}

