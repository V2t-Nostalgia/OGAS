// AI Command: the imperial government at work.
//   roster (departments as stations) · conversation · PlanBook, GameDate schedule & evidence
// The comms drawer embeds createConversationPanel — the same conversation store
// (ctx.conversation) and the same job, so both views always agree (contract §5.6).

import { h, mount, patchList } from '../core/dom.js';
import { fmtAgo, humanize, fmtDateTime, fmtNumber, fmtQuoteAmount } from '../core/format.js';
import { isTerminalJob } from '../core/api.js';
import { messageText } from '../core/messages.js';
import { CHAT_ROLES, MAX_MESSAGE, chatReadiness, validateMessage, chatDelivery } from '../logic/conversation.js';
import { archiveTargetText, classifyExecution, desktopActionLabel, executionHoldKey, jobExecutionHoldKey, mergeMismatchText, quoteCostRows, revocationText, revokedFailureText, saveEffectStageKey, summarizeTick } from '../logic/execution.js';
import { groundingText, savedReply } from '../logic/grounding.js';
import { eventOptionReason } from '../logic/game-diplomacy.js';
import { rulesIndexPresentation } from '../logic/rules-index.js';
import { automaticPauseDetail, automaticPauseLabel, visiblePauseWindow } from '../logic/automatic-pause.js';
import { orderDepartments } from '../logic/overview.js';
import { planCards, scheduleTimeline, lastReplies, cadenceMonths, pendingCorrections, setupErrorsFor, dueInfo, isCurrentPlan, savedResearch } from '../logic/plans.js';
import { consoleEl, gateNote, lamp, meter, tierChip, stateBox, errorState, staleNote, roleLabel, tabs, jsonBlock, detailToggle } from './ui.js';
import { icon } from './icons.js';
import { createMergeDraft, mergeResult } from './merge-draft.js';
import { departmentObservations, scopedObservations } from './department-observations.js';
import { domainPanel } from './domain-queries.js';
import { createIntentQuote } from './intent-quote.js';

const SUGGEST = {
  supreme_leader: ['chat.suggest.supreme_1', 'chat.suggest.supreme_2'],
  economy: ['chat.suggest.economy_1', 'chat.suggest.economy_2'],
  diplomacy: ['chat.suggest.diplomacy_1', 'chat.suggest.diplomacy_2'],
  military: ['chat.suggest.military_1', 'chat.suggest.military_2'],
};

// Deferral reasons reported by a tick → explanatory catalog keys.
const DEFER_KEYS = { session_write_denied: 'outcome.defer.session_write_denied', empire_disabled: 'outcome.defer.empire_disabled', model_not_configured: 'outcome.defer.model_not_configured' };

// Cheap content fingerprint for reconciliation keys. Not cryptographic -- only
// distinguishes versions of the same logical row so edited content re-renders.
export function hashText(s) {
  let hash = 0;
  const str = String(s == null ? '' : s);
  for (let i = 0; i < str.length; i++) hash = ((hash * 31) + str.charCodeAt(i)) >>> 0;
  return hash.toString(36);
}

// Stable DOM keys for conversation rows. Server messages key by id; content is
// hashed so a same-id edit re-renders instead of going stale. Optimistic local
// echoes key by insertion order so the server copy can adopt the echo's node.
const echoKeys = new WeakMap();
let echoSeq = 0;

export function echoKeyOf(m) {
  if (m.client_message_id) return `local:${m.client_message_id}`;
  let key = echoKeys.get(m);
  if (!key) { key = `local:${++echoSeq}`; echoKeys.set(m, key); }
  return key;
}

export function messageDomKey(m, index) {
  if (m.id !== undefined && m.id !== null) return `m:${m.id}:${hashText(`${m.speaker}|${m.role || ''}|${m.text}`)}`;
  return echoKeyOf(m);
}

export function userFingerprint(m) {
  return m.client_message_id ? `client:${m.client_message_id}` : `${m.role}|${m.text}`;
}

// Optimistic-echo adoption. An echo's DOM node is adopted exactly once: by the
// new server message that appears in the same render where the echo vanishes
// (the post's response or the reload that follows it), matched in order. The
// pairing is recorded; later renders reuse it instead of re-matching by text,
// so an older identical user message never steals the echo's node.
export function createEchoAdopter() {
  const adopted = new Map();   // message id -> echo key (permanent pairing)
  let prevEchoRows = new Map(); // echo object -> {key, fp} from the last render
  let prevServerIds = new Set();
  return function applyAdoption(rows) {
    const echoRows = new Map();
    const serverRows = rows.filter((r) => String(r.key).startsWith('m:'));
    const serverIds = new Set(serverRows.map((r) => String(r.key).split(':')[1]));
    for (const row of rows) if (row.msg && row.msg.local) echoRows.set(row.msg, { key: row.key, fp: row.fp });
    // Echoes that vanished since the last render: pair each with the next
    // unpaired server row carrying the same fingerprint that is genuinely new.
    const vanished = [...prevEchoRows.values()].filter((prev) => ![...echoRows.values()].some((cur) => cur.key === prev.key));
    if (vanished.length) {
      for (const echo of vanished) {
        const candidate = serverRows.find((r) => r.fp === echo.fp
          && !adopted.has(String(r.key).split(':')[1])
          && !prevServerIds.has(String(r.key).split(':')[1]));
        if (candidate) {
          const id = String(candidate.key).split(':')[1];
          adopted.set(id, echo.key);
          candidate.key = echo.key;
        }
      }
    }
    for (const row of serverRows) {
      const id = String(row.key).split(':')[1];
      const echoKey = adopted.get(id);
      if (echoKey) row.key = echoKey;
    }
    prevEchoRows = echoRows;
    prevServerIds = serverIds;
    return rows;
  };
}

function actionLabel(ctx, action, fallback = humanize(action)) {
  const execution = ctx.store.get('status').data?.session?.desktop_execution;
  return desktopActionLabel(ctx.t, execution, action, ctx.i18n.locale, fallback);
}

// ---------------------------------------------------------------------------
// Conversation panel (full workspace and side drawer)
export function createConversationPanel(ctx, { compact = false, onClose = null, role: initialRole = null, onRoleChange = null } = {}) {
  const { t, store } = ctx;
  const convo = ctx.conversation;
  const countryId = ctx.identity.country_id;
  // Preserve an obsolete selection until the user explicitly chooses a role.
  // Never send an old department's draft to a different model implicitly.
  let role = initialRole ?? (compact ? ctx.prefs.get().drawer.role : ctx.prefs.get().command.role);
  let draft = '';
  let stick = true;

  const chips = compact ? h('div', { class: 'role-bar chips', role: 'radiogroup', 'aria-label': t('chat.address') }) : null;
  const gate = h('div', { class: 'chat-gate' });
  const list = h('div', { class: 'messages', role: 'log', 'aria-live': 'polite', 'aria-label': t('chat.thread') });
  const jobEl = h('div', { class: 'job-slot' });
  const counter = h('span', { class: 'tiny dim num' });
  const area = h('textarea', {
    rows: compact ? 3 : 3, maxLength: MAX_MESSAGE, placeholder: '', 'aria-label': t('chat.compose'),
    on: {
      input: (e) => { draft = e.target.value; renderComposerState(); },
      keydown: (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } },
    },
  });
  const sendBtn = h('button', { type: 'button', class: 'btn primary', on: { click: () => send() } }, icon('send'), t('chat.send'));
  const sendNote = h('span', { class: 'grow tiny' });
  const suggestions = h('div', { class: 'chips suggest' });
  const merge = createMergeDraft(ctx, message => {
    draft = draft ? draft + '\n' + message : message;
    area.value = draft;
    area.focus();
    renderComposerState();
  });
  const composer = h('div', { class: 'composer' }, suggestions, merge.el, area, h('div', { class: 'bar' }, sendNote, counter, sendBtn));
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
  const el = h('div', { class: `convo${compact ? ' compact' : ''}` }, head, chips, gate, list, jobEl, composer);

  function readiness() {
    const ov = store.get('overview').data;
    return chatReadiness({
      countryId, role,
      selection: store.get('selection').data,
      governance: ov && ov.governance,
      health: store.get('health').data,
      session: store.get('status').data?.session,
      rulesIndex: store.get('status').data?.rules_index,
      linkOk: ctx.can('platform').ok,
    });
  }

  function renderChips() {
    if (!chips) return;
    const depts = new Map(((store.get('overview').data || {}).departments || []).map((d) => [d.role, d]));
    // The chips carry continuously pulsing lamps; rebuilding them with identical
    // data restarts those animations. Skip when nothing visible changed.
    const sig = `${ctx.i18n.locale}|${role}|${CHAT_ROLES.map((r) => (depts.get(r) || {}).state || 'off').join(',')}`;
    if (sig === chipsSig) return;
    chipsSig = sig;
    mount(chips, CHAT_ROLES.map((r) => h('button', {
      type: 'button', class: 'chip', role: 'radio', 'aria-checked': String(r === role), 'aria-pressed': String(r === role),
      on: { click: () => setRole(r) },
    }, lamp((depts.get(r) || {}).state || 'off'), roleLabel(t, r))));
    const a = head && head.querySelector('a');
    if (a) a.setAttribute('href', `#/command/${role}`);
  }
  let chipsSig = null;

  const revokedReason = () => store.get('status').data?.session?.autonomy_revocation_reason;
  function renderGate() {
    const r = readiness();
    const lock = revocationText(t, revokedReason());
    const progress = rulesIndexPresentation(t, store.get('status').data?.rules_index);
    const mismatch = store.get('status').data?.session?.desktop_execution?.saved_rules_version_mismatch;
    // Same data in, same DOM out: the gate is rebuilt only when its inputs change.
    const sig = `${ctx.i18n.locale}|${role}|${r.code}|${r.route || ''}|${hashText(JSON.stringify(progress || null))}|${hashText(JSON.stringify(mismatch || null))}|${lock || ''}`;
    if (sig === gateSig) return r;
    gateSig = sig;
    if (r.ok && !progress && !mismatch && !lock) { mount(gate); gate.hidden = true; return r; }
    gate.hidden = false;
    const text = r.ok || r.code === 'rules_pending' || (lock && r.code === 'multiplayer_locked') ? null
      : t(r.messageKey || `chat.gate.${r.code}`, { role: roleLabel(t, role), default: r.code });
    mount(gate,
      lock ? h('div', { class: 'notice-line alert', role: 'status' }, lock) : null,
      mismatch ? h('div', { class: 'notice-line save-rules-mismatch', role: 'status' },
        t('execution.hold.saved_rules_version_mismatch', mismatch)) : null,
      progress ? h('div', { class: 'notice-line rule-index-progress', role: 'status' },
        h('div', { class: 'col grow' }, h('strong', null, progress.title),
          progress.fraction == null ? null : meter(progress.fraction),
          h('div', { class: 'small dim' }, [progress.counts, progress.eta].filter(Boolean).join(' · ')),
          h('div', { class: 'small' }, progress.detail),
          progress.recovery ? h('a', { class: 'small linkish', href: '#/settings/launch',
            on: { click: () => compact && onClose?.() } }, progress.recovery) : null)) : null,
      !text ? null : h('div', { class: 'notice-line' }, h('span', { class: 'grow' }, text),
        r.route ? h('a', { href: `#/${r.route}`, class: 'btn small', on: { click: () => compact && onClose && onClose() } }, t('chat.gate.fix')) : null));
    return r;
  }
  let gateSig = null;

  function renderMessages() {
    if (!CHAT_ROLES.includes(role)) { mount(list); return; }
    const msgs = convo.messagesFor(role);
    const st = convo.state;
    const jobs = new Map((st.jobs || []).map(job => [job.user_message_id, job]));
    const nearBottom = stick;
    // Keyed reconciliation: existing rows keep their nodes (no animation replay,
    // no flicker); only genuinely new messages mount fresh nodes with msg-in.
    const rows = [];
    if (st.error && !st.loaded) {
      const key = JSON.stringify(['setup:error', role, st.error.kind, st.error.message]);
      rows.push({ key, create: () => errorState(t, st.error, t('chat.history_unavailable')) });
    } else if (!st.loaded && st.loading) {
      rows.push({ key: `setup:loading:${role}`, create: () => stateBox('loading', t('state.loading'), t('chat.loading')) });
    } else if (!msgs.length) {
      rows.push({ key: `setup:empty:${role}`, create: () => h('div', { class: 'chat-empty' },
        h('div', { class: 'label' }, roleLabel(t, role)),
        h('p', null, t(`chat.intro.${role}`, { default: t('chat.intro.generic') }))) });
    }
    msgs.forEach((m, index) => {
      rows.push({
        key: messageDomKey(m, index),
        fp: m.speaker === 'user' ? userFingerprint(m) : null,
        msg: m,
        create: () => messageNode(m),
        refresh: (node) => {
          if (m.id != null && node.getAttribute('data-message-id') !== String(m.id)) node.setAttribute('data-message-id', String(m.id));
          if (m.job_id && node.getAttribute('data-job-id') !== m.job_id) node.setAttribute('data-job-id', m.job_id);
          if (m.reply_to != null && node.getAttribute('data-reply-to') !== String(m.reply_to)) node.setAttribute('data-reply-to', String(m.reply_to));
          const delivery = node.querySelector('.msg-delivery');
          if (delivery) {
            const text = chatDelivery(t, jobs.get(m.id), m.delivery_error, revokedReason());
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
    if (st.error && st.loaded) {
      rows.push({ key: `setup:stale:${hashText(st.error.message || '')}`,
        create: () => h('div', { class: 'notice-line' }, `${t('state.stale')}: ${st.error.message}`) });
    }
    const changed = patchList(list, adopter(rows), 'chat');
    // Loading and empty placeholders have no latest message to follow. Reading
    // scrollHeight here would lay out the whole page during its first mount.
    if (nearBottom && changed && msgs.length) followBottom();
  }
  const adopter = createEchoAdopter();

  function messageNode(m) {
    const who = m.speaker === 'user' ? t('chat.you') : m.speaker === 'assistant' ? roleLabel(t, m.role) : t('chat.system');
    const reply = m.speaker === 'assistant' ? savedReply(m.text, m.role) : { text: m.text };
    const el = h('article', { class: `msg ${m.speaker}${m.local ? ' local' : ''}` },
      h('div', { class: 'who' }, h('span', null, who), h('span', { class: 'num' }, m.local ? t('chat.sending') : fmtAgo(m.created_at, Date.now(), t))),
      h('div', { class: 'body' }, reply.hold !== undefined ? holdText(t, reply.hold) : reply.text),
      m.speaker === 'user' ? h('div', { class: 'tiny dim msg-delivery', role: 'status', hidden: true }) : null,
      reply.omitted ? gateNote(t('chat.leader_omissions', { count: reply.omitted })) : null,
      reply.claims ? claimWarnings(t, reply.claims) : null,
      reply.tasks?.map((task) => h('div', { class: 'grounding-note' }, tierChip(t, 'ungrounded'), ' ', task.title, groundReasons(t, task.errors))));
    if (m.id != null) el.setAttribute('data-message-id', String(m.id));
    if (m.job_id) el.setAttribute('data-job-id', m.job_id);
    if (m.reply_to != null) el.setAttribute('data-reply-to', String(m.reply_to));
    if (m.speaker === 'user' && m.local) el.__userFp = userFingerprint(m);
    return el;
  }

  function renderJob() {
    const st = convo.state;
    const jobs = st.jobs || (st.job ? [st.job] : []);
    const open = jobs.filter(job => !isTerminalJob(job.state));
    const latest = jobs.findLast(job => job.role === role && isTerminalJob(job.state));
    const rows = (latest ? [...open, latest] : open).map((job) => ({
      key: `${ctx.i18n.locale}|${jobSignature(job)}` + (job.role === role ? ':own' : ':other'),
      create: () => job.role === role ? jobCard(ctx, job) : h('div', { class: 'job-card quiet', role: 'status' },
        h('div', { class: 'row' }, lamp('working'),
          h('span', { class: 'small' }, t('chat.job.other', { role: roleLabel(t, job.role) })))),
      refresh: (node) => updateJobClock(job, node),
    }));
    if (st.sending && st.sendRole === role) rows.push({ key: `sending:${ctx.i18n.locale}:${role}`,
      create: () => h('div', { class: 'job-card quiet', role: 'status' }, t('chat.sending')) });
    patchList(jobEl, rows, 'chat-jobs');
  }

  function jobSignature(job) {
    if (!isTerminalJob(job.state)) return `run:${job.job_id}|${job.role || ''}|${job.state}|${job.pollError?.message || ''}`;
    const projection = jobResultView(ctx, job);
    return JSON.stringify(['end', job.job_id, job.role, job.state, job.finishedAt,
      job.result, job.error, job._messages?.error, projection, revokedFailureText(t, job.error || job.result?.reason, revokedReason())]);
  }

  function updateJobClock(job, card) {
    if (!card) return;
    if (isTerminalJob(job.state)) {
      const finished = card.querySelector('[data-job-finished]');
      if (finished && job.finishedAt) finished.textContent = fmtAgo(job.finishedAt, Date.now(), t);
      return;
    }
    const span = card.querySelector('.row .num');
    if (!span) return;
    const secs = job.startedAt ? Math.max(0, Math.round((Date.now() - job.startedAt) / 1000)) : null;
    if (secs !== null) span.textContent = t('chat.job.elapsed', { n: secs });
  }

  function renderComposerState() {
    const r = readiness();
    const busy = convo.busy();
    const len = draft.trim().length;
    merge.update(role === 'military', r.ok && !convo.state.sending, draft, MAX_MESSAGE);
    counter.textContent = len > MAX_MESSAGE * 0.8 ? `${len} / ${MAX_MESSAGE}` : '';
    area.disabled = !r.ok;
    area.placeholder = r.ok ? t('chat.placeholder', { role: roleLabel(t, role) }) : t('chat.placeholder_blocked');
    sendBtn.disabled = !r.ok || convo.state.sending || !len || len > MAX_MESSAGE;
    const se = convo.state.sendError?.role && convo.state.sendError.role !== role ? null : convo.state.sendError;
    const hold = executionHoldKey(se?.payload?.error);
    // The composer note is text; rewriting it in place instead of replacing a
    // span element keeps identical poll ticks free of DOM churn.
    const noteCls = se ? 'refused' : 'dim';
    const noteText = revokedFailureText(t, se?.payload?.error, revokedReason()) || (se ? (hold ? t(hold) : `${t('state.refused')}: ${se.kind === 'local' ? t(se.message) : se.message}`)
      : busy ? t('chat.busy') : t('chat.hint_send'));
    if (noteText !== composerNoteText || noteCls !== composerNoteCls) {
      composerNoteText = noteText; composerNoteCls = noteCls;
      let span = sendNote.firstElementChild;
      if (!span) { span = h('span'); sendNote.replaceChildren(span); }
      span.className = noteCls;
      span.textContent = noteText;
    }
    const empty = !convo.messagesFor(role).length;
    suggestions.hidden = !(r.ok && empty && !draft);
    const sugSig = `${ctx.i18n.locale}|${role}`;
    if (!suggestions.hidden && sugSig !== suggestionsSig) {
      suggestionsSig = sugSig;
      mount(suggestions, (SUGGEST[role] || []).map((k) => h('button', { type: 'button', class: 'chip', on: { click: () => { draft = t(k); area.value = draft; area.focus(); renderComposerState(); } } }, t(k))));
    }
  }
  let composerNoteText = null;
  let composerNoteCls = null;
  let suggestionsSig = null;

  async function send() {
    const r = readiness();
    if (!r.ok) return;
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

  function setRole(r) {
    if (r === role) return;
    drafts.set(role, draft);
    role = r;
    draft = drafts.get(role) || ''; area.value = draft;
    stick = true;
    ctx.sound.play('tap');
    if (compact) ctx.prefs.set({ drawer: { role: r } }); else ctx.prefs.set({ command: { role: r } });
    if (onRoleChange) onRoleChange(r);
    renderAll();
  }

  function renderAll() { renderChips(); renderGate(); renderMessages(); renderJob(); renderComposerState(); }
  const drafts = new Map();

  let lastJobSeen = null;
  const unsubs = [
    // Interface language change: message rows, chips, gate and job card hold
    // localized text captured at creation, so rebuild them once.
    ...(ctx.i18n && ctx.i18n.onChange ? [ctx.i18n.onChange(() => {
      patchList(list, [], 'chat');
      chipsSig = null; gateSig = null;
      renderAll();
    })] : []),
    convo.subscribe((st) => {
      renderMessages(); renderJob(); renderComposerState();
      // A finished exchange may have revised plans or produced work: refresh real state.
      if (st.lastJob && st.lastJob !== lastJobSeen) {
        lastJobSeen = st.lastJob;
        for (const k of ['plans', 'executions', 'overview', 'events']) ctx.data.refresh(k);
        if (st.lastJob.state === 'completed') ctx.sound.play('toast');
      }
    }),
    store.on('overview', () => { renderChips(); renderGate(); renderComposerState(); }),
    store.on('selection', () => { renderGate(); renderComposerState(); }),
    store.on('health', () => { renderGate(); renderComposerState(); }),
    store.on('link', () => { renderGate(); renderComposerState(); }),
    store.on('status', () => {
      convo.syncJobs?.(store.get('status').data?.jobs);
      renderGate(); renderJob(); renderComposerState();
    }),
    store.on('executions', renderJob),
    store.on('galaxy', () => { if (role === 'military') renderComposerState(); }),
    store.on('plans', renderJob),
  ];
  // In-place clock refresh: updates relative-time text and elapsed seconds only,
  // never rebuilds message or job-card nodes.
  const tick = setInterval(() => {
    for (const span of list.querySelectorAll('.msg .who .num')) {
      const m = span.__msg;
      if (m && !m.local) span.textContent = fmtAgo(m.created_at, Date.now(), t);
    }
    if (convo.busy()) renderJob();
    for (const span of jobEl.querySelectorAll('[data-job-finished]')) {
      span.textContent = fmtAgo(Number(span.getAttribute('data-job-finished')), Date.now(), t);
    }
  }, 1000);
  // Follow the bottom when the visible area or content height changes while the
  // reader is at the bottom: the job card appearing or growing, the window
  // resizing or the composer expanding must not hide the newest message.
  // A reader who scrolled up is never pulled back.
  const resizeObserver = typeof ResizeObserver !== 'undefined'
    ? new ResizeObserver(() => { if (stick) followBottom(); })
    : null;
  if (resizeObserver) resizeObserver.observe(list);
  convo.syncJobs?.(store.get('status').data?.jobs);
  renderAll();

  return {
    el,
    get role() { return role; },
    setRole,
    onShow() { if (!convo.state.loaded && !convo.state.loading) convo.load(); renderAll(); if (!area.disabled) setTimeout(() => area.focus(), 60); },
    destroy() { unsubs.forEach((u) => u()); clearInterval(tick); if (resizeObserver) resizeObserver.disconnect(); },
  };
}

function jobResultView(ctx, job) {
  const receipts = ctx.store.get('executions').data?.executions;
  const intents = ctx.store.get('plans').data?.intents;
  const rows = job.result ? summarizeTick(job.result, receipts, intents) : (job.outcome || []);
  const advisory = !!(job.result && ctx.store.get('status').data?.session?.read_only_planning);
  return { rows, advisory };
}

// Job card: what an exchange actually produced, split by truth tier.
export function jobCard(ctx, job) {
  const { t } = ctx;
  const running = !['completed', 'failed', 'cancelled'].includes(job.state);
  const who = roleLabel(t, job.role);
  if (running) {
    const secs = job.startedAt ? Math.max(0, Math.round((Date.now() - job.startedAt) / 1000)) : null;
    return h('div', { class: 'job-card running', role: 'status' },
      h('div', { class: 'row' }, lamp('working'), h('span', { class: 'grow small' }, t(`chat.job.${job.state === 'queued' ? 'queued' : 'running'}`, { role: who })),
        secs !== null ? h('span', { class: 'num tiny dim' }, t('chat.job.elapsed', { n: secs })) : null),
      h('div', { class: 'tiny dim' }, t('chat.job.note')),
      job.pollError ? h('div', { class: 'small' }, t('chat.delivery.poll_lost')) : null);
  }
  const hold = jobExecutionHoldKey(job);
  const lock = revokedFailureText(t, job.error || job.result?.reason, ctx.store?.get('status').data?.session?.autonomy_revocation_reason);
  if (lock || hold || job.state === 'cancelled') {
    const detail = lock || (hold ? t(hold) : job._messages?.error ? job.error : t('tier.cancelled'));
    return h('div', { class: 'job-card quiet', role: 'status' },
      h('div', { class: 'row' }, lamp('idle'), h('span', { class: 'small' }, detail)));
  }
  if (job.state === 'failed') {
    return h('div', { class: 'job-card failed', role: 'status' },
      h('div', { class: 'row' }, tierChip(t, job.state), h('span', { class: 'small' }, t('chat.job.failed', { role: who }))),
      h('div', { class: 'small' }, messageText(t, job._messages?.error, t('chat.delivery.failed_detail'))),
      job.error ? detailToggle(t, job.error) : null);
  }
  const { rows, advisory } = jobResultView(ctx, job);
  const queries = job.result?.query_results || [];
  return h('div', { class: 'job-card done' },
    h('div', { class: 'row' }, h('span', { class: 'label grow' }, t('chat.job.outcome')), job.finishedAt ? h('span', { class: 'tiny dim num', 'data-job-finished': job.finishedAt }, fmtAgo(job.finishedAt, Date.now(), t)) : null),
    advisory ? h('div', { class: 'tiny dim' }, t('advice.save_date', { date: job.result.game_date || t('common.unknown') })) : null,
    job.result?.rules_context ? h('div', { class: 'small dim' }, t('chat.job.rules_context')) : null,
    rows.length ? h('div', { class: 'rows' }, rows.map((r) => outcomeRow(ctx, r))) : h('div', { class: 'small dim' }, t('chat.job.nothing')),
    queries.map((query) => queryResult(ctx, query)),
    job.result && job.result.model_calls !== undefined ? h('div', { class: 'tiny dim' }, ctx.plural('chat.job.model_calls', Number(job.result.model_calls) || 0)) : null,
    job.result ? h('details', { class: 'more' }, h('summary', null, t('chat.job.raw')), jsonBlock(job.result)) : null);
}

function holdText(t, reason) {
  return revokedFailureText(t, reason) || t(executionHoldKey(reason) || 'platform.error.decision_window');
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

function outcomeRow(ctx, r) {
  const { t } = ctx;
  let text;
  if (r.tier === 'response') text = t('outcome.response', { role: roleLabel(t, r.role) });
  else if (r.tier === 'proposal') text = t('outcome.proposal', { roles: (r.roles || []).map((x) => roleLabel(t, x)).join(', ') });
  else if (r.kind === 'pre_submission_grant') text = t('execution.receipt.rejected_before_post');
  else if (r.kind === 'corrections') text = ctx.plural('outcome.corrections', r.count);
  else if (!r.labelKey) text = ctx.plural(`outcome.${r.tier}`, r.count || 0);
  const items = (r.items || []).map((it) => {
    const known = r.tier === 'deferred' && DEFER_KEYS[it.label];
    const action = it.actionType || (it.detailKey && it.label);
    const label = action ? actionLabel(ctx, action)
      : it.label ? humanize(it.label) : it.detailKey ? '' : t('chat.job.action');
    return h('li', null, known ? t(known) : label, it.detailKey ? h('span', { class: 'dim' }, label ? ' — ' : '', t(it.detailKey))
        : it.detail ? h('span', { class: 'dim' }, ` — ${it.detail}`) : null,
      it.technicalDetail ? h('details', null, h('summary', null, t('common.details')),
        h('div', { class: 'verbatim' }, it.technicalDetail)) : null);
  });
  return h('div', { class: 'orow' }, tierChip(t, r.tier, r.kind === 'pre_submission_grant' ? 'execution.receipt.rejected_before_post' : r.labelKey),
    h('div', null, text ? h('div', { class: 'small' }, text) : null,
      r.tier === 'accepted' ? h('div', { class: 'tiny dim' }, t(r.progressNote || 'tier.accepted_note')) : null,
      items.length ? h('ul', { class: 'tiny' }, items) : null));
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
    const replies = lastReplies(ctx.conversation.state.messages);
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
    const replies = lastReplies(ctx.conversation.state.messages);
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

