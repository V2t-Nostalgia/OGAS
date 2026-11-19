// AI Command: the imperial government at work.
//   roster (departments as stations) · conversation · PlanBook, GameDate schedule & evidence
// The comms drawer embeds createConversationPanel — the same conversation store
// (ctx.conversation) and the same job, so both views always agree (contract §5.6).

import { h, mount } from '../core/dom.js';
import { fmtAgo, humanize, fmtDateTime } from '../core/format.js';
import { CHAT_ROLES, MAX_MESSAGE, chatReadiness, validateMessage } from '../logic/conversation.js';
import { classifyExecution } from '../logic/execution.js';
import { orderDepartments } from '../logic/overview.js';
import { planCards, scheduleTimeline, lastReplies, cadenceMonths, pendingCorrections, setupErrorsFor, dueInfo } from '../logic/plans.js';
import { consoleEl, lamp, meter, tierChip, stateBox, errorState, staleNote, roleLabel, tabs, jsonBlock } from './ui.js';
import { icon } from './icons.js';

const SUGGEST = {
  supreme_leader: ['chat.suggest.supreme_1', 'chat.suggest.supreme_2'],
  economy: ['chat.suggest.economy_1', 'chat.suggest.economy_2'],
  diplomacy: ['chat.suggest.diplomacy_1', 'chat.suggest.diplomacy_2'],
  military: ['chat.suggest.military_1', 'chat.suggest.military_2'],
};

// Deferral reasons reported by a tick → explanatory catalog keys.
const DEFER_KEYS = { session_write_denied: 'outcome.defer.session_write_denied', empire_disabled: 'outcome.defer.empire_disabled', model_not_configured: 'outcome.defer.model_not_configured' };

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
  const composer = h('div', { class: 'composer' }, suggestions, area, h('div', { class: 'bar' }, sendNote, counter, sendBtn));
  list.addEventListener('scroll', () => { stick = list.scrollTop + list.clientHeight >= list.scrollHeight - 24; });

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
      linkOk: ctx.can('platform').ok,
    });
  }

  function renderChips() {
    if (!chips) return;
    const depts = new Map(((store.get('overview').data || {}).departments || []).map((d) => [d.role, d]));
    mount(chips, CHAT_ROLES.map((r) => h('button', {
      type: 'button', class: 'chip', role: 'radio', 'aria-checked': String(r === role), 'aria-pressed': String(r === role),
      on: { click: () => setRole(r) },
    }, lamp((depts.get(r) || {}).state || 'off'), roleLabel(t, r))));
    const a = head && head.querySelector('a');
    if (a) a.setAttribute('href', `#/command/${role}`);
  }

  function renderGate() {
    const r = readiness();
    if (r.ok) { mount(gate); gate.hidden = true; return r; }
    gate.hidden = false;
    const text = t(`chat.gate.${r.code}`, { role: roleLabel(t, role), default: r.code });
    mount(gate, h('div', { class: 'notice-line' }, h('span', { class: 'grow' }, text),
      r.route ? h('a', { href: `#/${r.route}`, class: 'btn small', on: { click: () => compact && onClose && onClose() } }, t('chat.gate.fix')) : null));
    return r;
  }

  function renderMessages() {
    if (!CHAT_ROLES.includes(role)) { mount(list); return; }
    const msgs = convo.messagesFor(role);
    const st = convo.state;
    const nearBottom = stick;
    const nodes = [];
    if (st.error && !st.loaded) nodes.push(errorState(t, st.error, t('chat.history_unavailable')));
    else if (!st.loaded && st.loading) nodes.push(stateBox('loading', t('state.loading'), t('chat.loading')));
    else if (!msgs.length) nodes.push(h('div', { class: 'chat-empty' },
      h('div', { class: 'label' }, roleLabel(t, role)),
      h('p', null, t(`chat.intro.${role}`, { default: t('chat.intro.generic') }))));
    for (const m of msgs) {
      const who = m.speaker === 'user' ? t('chat.you') : m.speaker === 'assistant' ? roleLabel(t, m.role) : t('chat.system');
      nodes.push(h('article', { class: `msg ${m.speaker}${m.local ? ' local' : ''}` },
        h('div', { class: 'who' }, h('span', null, who), h('span', { class: 'num' }, m.local ? t('chat.sending') : fmtAgo(m.created_at, Date.now(), t))),
        h('div', { class: 'body' }, m.text)));
    }
    if (st.error && st.loaded) nodes.push(h('div', { class: 'notice-line' }, `${t('state.stale')}: ${st.error.message}`));
    mount(list, nodes);
    if (nearBottom) list.scrollTop = list.scrollHeight;
  }

  function renderJob() {
    const st = convo.state;
    const job = st.job;
    if (!job || (job.role && job.role !== role)) {
      // A job for another department is still the empire's single active job.
      if (job && !['completed', 'failed'].includes(job.state)) {
        mount(jobEl, h('div', { class: 'job-card quiet' }, h('div', { class: 'row' }, lamp('working'),
          h('span', { class: 'small' }, t('chat.job.other', { role: roleLabel(t, job.role) })))));
      } else mount(jobEl);
      return;
    }
    mount(jobEl, jobCard(ctx, job));
  }

  function renderComposerState() {
    const r = readiness();
    const busy = convo.busy();
    const len = draft.trim().length;
    counter.textContent = len > MAX_MESSAGE * 0.8 ? `${len} / ${MAX_MESSAGE}` : '';
    area.disabled = !r.ok;
    area.placeholder = r.ok ? t('chat.placeholder', { role: roleLabel(t, role) }) : t('chat.placeholder_blocked');
    sendBtn.disabled = !r.ok || busy || !len || len > MAX_MESSAGE;
    const se = convo.state.sendError;
    if (se) sendNote.replaceChildren(h('span', { class: 'refused' }, `${t('state.refused')}: ${se.kind === 'local' ? t(se.message) : se.message}`));
    else if (busy) sendNote.replaceChildren(h('span', { class: 'dim' }, t('chat.busy')));
    else sendNote.replaceChildren(h('span', { class: 'dim' }, t('chat.hint_send')));
    const empty = !convo.messagesFor(role).length;
    suggestions.hidden = !(r.ok && empty && !draft);
    if (!suggestions.hidden) mount(suggestions, (SUGGEST[role] || []).map((k) => h('button', { type: 'button', class: 'chip', on: { click: () => { draft = t(k); area.value = draft; area.focus(); renderComposerState(); } } }, t(k))));
  }

  async function send() {
    const r = readiness();
    if (!r.ok) return;
    const err = validateMessage(role, draft);
    if (err) { ctx.sound.play('deny'); return; }
    const text = draft;
    draft = ''; area.value = '';
    stick = true;
    ctx.sound.play('confirm');
    const res = await convo.send(role, text);
    if (!res.ok) { draft = text; area.value = text; ctx.sound.play('deny'); }
    renderAll();
  }

  function setRole(r) {
    if (r === role) return;
    role = r;
    stick = true;
    ctx.sound.play('tap');
    if (compact) ctx.prefs.set({ drawer: { role: r } }); else ctx.prefs.set({ command: { role: r } });
    if (onRoleChange) onRoleChange(r);
    renderAll();
  }

  function renderAll() { renderChips(); renderGate(); renderMessages(); renderJob(); renderComposerState(); }

  let lastJobSeen = null;
  const unsubs = [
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
  ];
  const tick = setInterval(() => { if (convo.busy()) renderJob(); }, 1000);
  renderAll();

  return {
    el,
    get role() { return role; },
    setRole,
    onShow() { if (!convo.state.loaded && !convo.state.loading) convo.load(); renderAll(); if (!area.disabled) setTimeout(() => area.focus(), 60); },
    destroy() { unsubs.forEach((u) => u()); clearInterval(tick); },
  };
}

// Job card: what an exchange actually produced, split by truth tier.
export function jobCard(ctx, job) {
  const { t } = ctx;
  const running = !['completed', 'failed'].includes(job.state);
  const who = roleLabel(t, job.role);
  if (running) {
    const secs = job.startedAt ? Math.max(0, Math.round((Date.now() - job.startedAt) / 1000)) : null;
    return h('div', { class: 'job-card running', role: 'status' },
      h('div', { class: 'row' }, lamp('working'), h('span', { class: 'grow small' }, t(`chat.job.${job.state === 'queued' ? 'queued' : 'running'}`, { role: who })),
        secs !== null ? h('span', { class: 'num tiny dim' }, t('chat.job.elapsed', { n: secs })) : null),
      h('div', { class: 'tiny dim' }, t('chat.job.note')));
  }
  if (job.state === 'failed') {
    return h('div', { class: 'job-card failed', role: 'status' },
      h('div', { class: 'row' }, tierChip(t, 'failed'), h('span', { class: 'small' }, t('chat.job.failed', { role: who }))),
      h('div', { class: 'verbatim small' }, (job.error && (job.error.message || job.error)) || '—'));
  }
  const rows = job.outcome || [];
  return h('div', { class: 'job-card done' },
    h('div', { class: 'row' }, h('span', { class: 'label grow' }, t('chat.job.outcome')), job.finishedAt ? h('span', { class: 'tiny dim num' }, fmtAgo(job.finishedAt, Date.now(), t)) : null),
    rows.length ? h('div', { class: 'rows' }, rows.map((r) => outcomeRow(ctx, r))) : h('div', { class: 'small dim' }, t('chat.job.nothing')),
    job.result && job.result.model_calls !== undefined ? h('div', { class: 'tiny dim' }, ctx.plural('chat.job.model_calls', Number(job.result.model_calls) || 0)) : null,
    job.result ? h('details', { class: 'more' }, h('summary', null, t('chat.job.raw')), jsonBlock(job.result)) : null);
}

function outcomeRow(ctx, r) {
  const { t } = ctx;
  let text;
  if (r.tier === 'response') text = t('outcome.response', { role: roleLabel(t, r.role) });
  else if (r.tier === 'proposal') text = t('outcome.proposal', { roles: (r.roles || []).map((x) => roleLabel(t, x === 'supreme' ? 'supreme_leader' : x)).join(', ') });
  else if (r.kind === 'corrections') text = ctx.plural('outcome.corrections', r.count);
  else text = ctx.plural(`outcome.${r.tier}`, r.count || 0);
  const items = (r.items || []).map((it) => {
    const known = r.tier === 'deferred' && DEFER_KEYS[it.label];
    return h('li', null, known ? t(known) : humanize(it.label), it.detail ? h('span', { class: 'dim' }, ` — ${it.detail}`) : null);
  });
  return h('div', { class: 'orow' }, tierChip(t, r.tier),
    h('div', null, h('div', { class: 'small' }, text),
      r.tier === 'accepted' ? h('div', { class: 'tiny dim' }, t('tier.accepted_note')) : null,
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
  let config = null;

  async function loadConfig() {
    const res = await ctx.api.get(`empires/${ctx.identity.country_id}/config`);
    if (res.ok) { config = res.data; renderRoster(); }
  }

  function renderRoster() {
    const ov = store.get('overview').data;
    const insp = store.get('plans').data;
    const replies = lastReplies(ctx.conversation.state.messages);
    const depts = orderDepartments((ov && ov.departments) || []);
    if (!ov) { mount(roster.bodyEl, store.get('overview').error ? errorState(t, store.get('overview').error) : stateBox('loading', t('state.loading'))); return; }
    const gv = ov.governance || {};
    const items = depts.map((d) => {
      const plan = d.active_plan;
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
        plan ? h('span', { class: 'plan-mini' }, h('span', { class: 'ellipsis' }, plan.title || plan.plan_id), h('span', { class: 'num tiny' }, `${plan.done ?? 0}/${plan.total ?? 0}`), meter(plan.total ? plan.done / plan.total : 0, plan.total && plan.done === plan.total ? 'ok' : '')) : null,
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
    convoConsole.querySelector('.console-head h2').textContent = roleLabel(t, panel.role);
    mount(convoHeadAside, d ? h('span', { class: 'tiny dim mono' }, d.model || t('dept.no_model')) : null);
  }

  // ---- right column: PlanBook · schedule · evidence · corrections
  function renderRight() {
    const slice = store.get('plans');
    const insp = slice.data;
    const corr = pendingCorrections(insp);
    const execs = ((store.get('executions').data || {}).executions) || [];
    const items = [['plans', t('command.tab.plans')], ['schedule', t('command.tab.schedule')], ['evidence', t('command.tab.evidence'), execs.filter((x) => ['uncertain'].includes(classifyExecution(x).phase)).length || null], ['corrections', t('command.tab.corrections'), corr.length || null]];
    const tabEl = tabs(items, tab, (id) => { tab = id; ctx.sound.play('tap'); renderRight(); }, { label: t('command.planbook') });
    let body;
    if (tab === 'evidence') body = renderEvidence(execs);
    else if (!insp) body = slice.error ? errorState(t, slice.error, t('command.plans_unavailable')) : stateBox('loading', t('state.loading'), t('command.plans_loading'));
    else if (tab === 'plans') body = renderPlans(insp);
    else if (tab === 'schedule') body = renderSchedule(insp);
    else body = renderCorrections(corr);
    mount(right.bodyEl, tabEl, staleNote(t, slice), h('div', { class: 'tab-body' }, body));
  }

  function gameDate() {
    const ov = store.get('overview').data;
    return (ov && ov.observation && ov.observation.game_date) || null;
  }

  function renderPlans(insp) {
    const cards = planCards(insp);
    const errs = insp.config_setup_errors || [];
    const head = errs.length ? h('details', { class: 'more setup' }, h('summary', null, ctx.plural('command.setup_errors', errs.length)), h('ul', { class: 'tiny' }, errs.map((e) => h('li', null, setupErrorText(t, e))))) : null;
    if (!cards.length) return h('div', null, head, stateBox('empty', t('command.no_plans_head'), t('command.no_plans')));
    const active = cards.filter((c) => c.status === 'active');
    const earlier = cards.filter((c) => c.status !== 'active');
    const gd = gameDate();
    const focus = active.filter((c) => c.role === panel.role);
    const others = active.filter((c) => c.role !== panel.role);
    return h('div', null, head,
      [...focus, ...others].map((c) => planCard(c, gd)),
      earlier.length ? h('details', { class: 'more' }, h('summary', null, ctx.plural('command.earlier_plans', earlier.length)), earlier.map((c) => planCard(c, gd))) : null,
      h('p', { class: 'tiny dim' }, t('command.plans_readonly')));
  }

  function planCard(c, gd) {
    const p = c.progress;
    return h('article', { class: `plan-card${c.status !== 'active' ? ' past' : ''}` },
      h('header', { class: 'row' }, h('span', { class: 'badge-s' }, roleLabel(t, c.role)), h('span', { class: 'tiny dim' }, `${t('command.revision')} ${c.revision ?? '—'}`),
        h('span', { class: 'grow' }), c.status !== 'active' ? h('span', { class: 'tier t-muted' }, humanize(c.status)) : null),
      h('h4', null, c.title || c.plan_id),
      c.objective ? h('div', { class: 'obj' }, c.objective) : null,
      c.summary ? h('details', { class: 'more' }, h('summary', null, t('command.strategy')), h('div', { class: 'small wrap' }, c.summary)) : null,
      h('div', { class: 'row tiny dim' }, h('span', { class: 'grow' }, t('command.progress', { done: p.done, total: p.total })),
        p.accepted ? h('span', null, ctx.plural('command.awaiting_verification', p.accepted)) : null,
        p.uncertain ? h('span', { style: { color: 'var(--uncertain)' } }, ctx.plural('command.uncertain_n', p.uncertain)) : null,
        p.failed ? h('span', { style: { color: 'var(--alert)' } }, ctx.plural('command.failed_n', p.failed)) : null),
      meter(p.total ? p.done / p.total : 0, p.total && p.done === p.total ? 'ok' : ''),
      h('div', { class: 'tasks' }, c.tasks.map((tk) => {
        const due = tk.due ? dueText(tk.due, gd) : null;
        return h('div', { class: 'task' },
          tierChip(t, tk.tier),
          h('div', { class: 'col', style: { gap: '.1rem' } },
            h('span', null, tk.title || tk.node_id),
            tk.action && tk.action.action_type ? h('span', { class: 'tiny dim mono' }, humanize(tk.action.action_type)) : null,
            tk.action?.action_type === 'diplomacy_action' ? h('span', { class: 'tiny dim' }, t('dip.political_scope')) : null,
            (tk.depends_on || []).length ? h('span', { class: 'tiny dim' }, t('command.depends', { list: tk.depends_on.join(', ') })) : null,
            tk.failure ? h('span', { class: 'tiny', style: { color: 'var(--alert)' } }, typeof tk.failure === 'string' ? tk.failure : JSON.stringify(tk.failure)) : null,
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
        s.action_type ? h('div', { class: 'tiny dim mono' }, humanize(s.action_type)) : null))));
  }

  function renderEvidence(execs) {
    const slice = store.get('executions');
    if (!slice.data && slice.error) return errorState(t, slice.error, t('command.evidence_unavailable'));
    if (!slice.data) return stateBox('loading', t('state.loading'));
    if (!execs.length) return h('div', null, stateBox('empty', t('command.evidence_empty_head'), t('command.evidence_empty')), tierLegend());
    return h('div', null, tierLegend(), execs.map((x) => {
      const c = classifyExecution(x);
      const open = openExec.has(x.request_id);
      return h('div', { class: 'exec-wrap' },
        h('button', { type: 'button', class: 'exec-row', 'aria-expanded': String(open), on: { click: () => { if (open) openExec.delete(x.request_id); else openExec.add(x.request_id); renderRight(); } } },
          tierChip(t, c.tier, c.labelKey),
          h('span', { class: 'ellipsis' }, humanize(x.action_type || x.summary || x.request_id), h('span', { class: 'tiny dim' }, ` · ${t(`origin.${x.origin}`, { default: x.origin })}`)),
          h('span', { class: 'tiny dim num' }, fmtAgo(x.created_at, Date.now(), t))),
        open ? h('div', { class: 'exec-detail' },
          c.tier === 'accepted' ? h('div', { class: 'tiny dim' }, t('tier.accepted_note')) : null,
          c.tier === 'recorded' ? h('div', { class: 'tiny dim' }, t('tier.recorded_note')) : null,
          c.tier === 'uncertain' ? h('div', { class: 'tiny', style: { color: 'var(--uncertain)' } }, t('tier.uncertain_note')) : null,
          x.error ? h('div', { class: 'verbatim small' }, x.error) : null,
          h('div', { class: 'tiny dim mono' }, `${x.request_id} · ${fmtDateTime(x.created_at)} · ${x.raw_state}`),
          x.arguments ? h('details', { class: 'more' }, h('summary', null, t('command.arguments')), jsonBlock(x.arguments)) : null,
          h('details', { class: 'more' }, h('summary', null, t('events.receipt')), jsonBlock(x.receipt || {}))) : null);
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
    store.on('overview', () => { renderRoster(); renderConvoHead(); }),
    store.on('plans', () => { renderRoster(); renderRight(); }),
    store.on('executions', () => { if (tab === 'evidence') renderRight(); }),
    ctx.conversation.subscribe(() => renderRoster()),
  ];
  renderRoster(); renderConvoHead(); renderRight();

  return {
    el,
    onShow(params) {
      if (params && params[0]) panel.setRole(params[0]);
      panel.onShow();
      loadConfig();
      renderRoster(); renderConvoHead(); renderRight();
    },
    destroy() { unsubs.forEach((u) => u()); panel.destroy(); },
  };
}

function fmtVal(v) { if (v === null || v === undefined) return '—'; return typeof v === 'object' ? JSON.stringify(v) : String(v); }

// "48 months" → "4 years"; months → localized span.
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

