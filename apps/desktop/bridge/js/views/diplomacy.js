// Diplomacy · Galaxy Meeting — the human diplomatic workspace (brief §8, contract §5.9).
//   counterparts | Correspondence · Meetings · Rooms · Joint documents · Archive | detail / composer
// The player corresponds as a human; other OGAS-governed empires answer through
// their Diplomacy department (an LLM identity). Everything shown comes from
// GET diplomacy/{player}; every change is a POST action with a client request_id.

import { h, mount } from '../core/dom.js';
import { managedLocked } from '../logic/overview.js';
import { humanize, shortId, fmtDateTime } from '../core/format.js';
import { formatGameDate, addDays } from '../core/gamedate.js';
import {
  MSG_TYPES, FORMAL_TYPES, SINGLE_RECIPIENT_TYPES, PROPOSAL_TYPES, DECISIONS, DECLARATION_TYPES, MAX_CONTENT,
  buildNotePayloads, buildMeetingRequest, buildInviteResponse, buildSendText, buildSpeechLimit, buildDraftCreate,
  buildAdHocCommunique, buildDraftRevise, buildDraftApprove, buildDraftReject, buildDraftCancel, buildDraftPublish,
  buildMeetingComplete, buildMailRetry, createIntentLedger, draftApprovalState, draftActions, meetingRole,
  canCompleteMeeting, previewDocuments, counterparts, noteInvolves, wirePayload, identityByMxid, identityName,
  noteViews, respondableNotes, issuedUltimata, roomMessages, roomInfo, diplomacyAttention, classifyDelivery,
  MEETING_OPEN, MEETING_DONE, relationWith, commitmentsWith,
  COMMITMENT_STATES, RELATION_STATES, buildPoliticalRecord,
  buildMeetingRefresh, buildMailSubmit, fingerprint,
} from '../logic/diplomacy.js';
import { classifyExecution } from '../logic/execution.js';
import { receiptTier } from '../logic/game-diplomacy.js';
import {
  consoleEl, stateBox, errorState, staleNote, tierChip, lamp, field, select as selectField, seg, check, gameDatePicker,
  kvRows, listRows, jsonBlock, emblem, tabs, actionButton, defList,
} from './ui.js';
import { icon } from './icons.js';

const TABS = ['correspondence', 'meetings', 'rooms', 'documents', 'politics', 'archive'];

function uuid() {
  if (globalThis.crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => { const r = (Math.random() * 16) | 0; return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16); });
}
function storage() { try { return window.localStorage; } catch { return null; } }
function dateText(d) { return formatGameDate(d) || '—'; }

export function createDiplomacyPage(ctx) {
  const { t, store } = ctx;
  const countryId = ctx.identity.country_id;
  const ledger = createIntentLedger(storage(), { key: `ogas.bridge.diplomacy.intents:${ctx.identity.session_id}:${countryId}` });
  const path = `diplomacy/${countryId}`;

  const left = consoleEl({ title: t('dip.counterparts'), cls: 'dip-left' });
  const centerTabs = h('div', { class: 'dip-tabs' });
  const center = consoleEl({ title: t('dip.title'), cls: 'dip-center', headExtra: h('span', { class: 'dip-session' }) });
  const right = consoleEl({ title: t('dip.detail'), cls: 'dip-right' });
  const grid = h('div', { class: 'dip-grid' }, left, center, right);
  const unavailable = h('div', { class: 'dip-unavailable', hidden: true });
  const el = h('div', { class: 'page dip-page', id: 'page-diplomacy' }, grid, unavailable);
  center.bodyEl.before(centerTabs);

  let tab = 'correspondence';
  let shownCommitment = null;
  let filter = null;        // counterpart mxid filter for correspondence
  let sel = null;           // { kind, id }
  let mode = null;          // null | 'compose' | 'meeting' | 'draft' | 'revise'
  let form = null;          // state of the active form
  let detailSig = null;
  let unavailSig = null;
  let loadingSig;
  let leftSig;
  let centerSig;
  let roomPanel = null;     // live room view {roomId, list, update}
  let healthById = new Map();
  let healthAt = 0;
  const dev = () => ctx.prefs.get().developer.enabled;

  const view = () => store.get('diplomacy').data;
  const me = () => (view() && view().country) || null;
  const ids = () => (view() && view().identities) || [];
  const others = () => {
    const active = view()?.participant_country_ids?.map(String);
    return counterparts(active ? ids().filter(i => active.includes(String(i.country_id))) : ids(), me());
  };
  const countryOf = (mxid) => { const i = identityByMxid(ids(), mxid); return i ? Number(i.country_id) : null; };
  const nameOf = (ref) => identityName(ids(), ref);

  async function post(payload) {
    if (managedLocked(store.get('status')?.data?.session)) {
      return { ok: false, error: { message: t('execution.grant.multiplayer_locked') } };
    }
    const key = `action:${fingerprint(payload)}`;
    const [bound] = payload.request_id ? [payload] : ledger.assign(key, [payload]);
    const res = await ctx.api.post(path, wirePayload(bound), { timeoutMs: 120000 });
    const localized = {
      'In-game execution is not supported yet.': 'dip.game_effect_unsupported',
      'This empire is not connected to Galaxy Meeting.': 'dip.participant_required',
    }[res.error?.message];
    if (res.ok && !['uncertain', 'pending', 'sending', 'failed'].includes(res.data?.status)) ledger.settle(key);
    ctx.data.refresh('diplomacy');
    ctx.data.refresh('events');
    return localized ? { ...res, error: { ...res.error, message: t(localized) } } : res;
  }

  // Counterpart model health (allowed for every managed empire: configuration only).
  async function loadHealth() {
    if (Date.now() - healthAt < 60000) return;
    healthAt = Date.now();
    for (const i of others()) {
      if (i.control !== 'llm') continue;
      const r = await ctx.api.get(`empires/${encodeURIComponent(i.country_id)}/health`);
      if (r.ok) healthById.set(String(i.country_id), r.data);
    }
    if (!el.hidden) { renderLeft(); renderRight(); }
  }
  function answersState(identity) {
    if (!identity || identity.control !== 'llm') return null;
    const hth = healthById.get(String(identity.country_id));
    if (!hth) return 'unknown';
    const r = hth.roles && hth.roles.diplomacy;
    return r && r.configured ? 'configured' : 'no_model';
  }

  // ------------------------------------------------------------------ render
  function render() {
    if (managedLocked(store.get('status')?.data?.session)) {
      renderUnavailable({ reason: t('execution.grant.multiplayer_locked'), locked: true });
      return;
    }
    const ov = store.get('overview').data;
    const avail = ov && ov.diplomacy;
    if (avail && avail.available === false) { renderUnavailable(avail); return; }
    grid.hidden = false; unavailable.hidden = true;
    const slice = store.get('diplomacy');
    if (!slice.data) {
      const sig = JSON.stringify([ctx.i18n.locale, slice.error]);
      if (sig === loadingSig) return;
      loadingSig = sig;
      leftSig = centerSig = detailSig = null;
      const st = slice.error ? errorState(t, slice.error, t('dip.unavailable_view')) : stateBox('loading', t('state.loading'), t('dip.loading'));
      mount(left.bodyEl, null); mount(centerTabs); mount(center.bodyEl, st); mount(right.bodyEl, null);
      return;
    }
    loadingSig = null;
    renderLeft(); renderCenter(); renderRight();
  }

  function renderUnavailable(avail) {
    grid.hidden = true; unavailable.hidden = false;
    // The shutdown notice carries the console sheen; while diplomacy stays
    // unavailable the overview poll must not rebuild it every few seconds.
    const sig = `${ctx.i18n.locale}|${avail.reason || ''}`;
    if (sig === unavailSig) return;
    unavailSig = sig;
    if (avail.locked) {
      mount(unavailable, h('p', { class: 'console dip-off', role: 'status' }, avail.reason));
      return;
    }
    mount(unavailable, h('section', { class: 'console dip-off' },
      h('div', { class: 'console-body' },
        h('div', { class: 'dip-off-mark', 'aria-hidden': 'true' }, icon('diplomacy')),
        h('h2', null, t('dip.off.head')),
        h('p', { class: 'verbatim' }, avail.reason || t('dip.off.no_reason')),
        h('p', null, t('dip.off.explain')),
        h('ul', { class: 'dip-off-list' },
          h('li', null, t('dip.off.step_empires')),
          h('li', null, t('dip.off.step_module'))),
        h('div', { class: 'row wrap-row' },
          h('a', { href: '#/settings/empires', class: 'btn primary' }, t('dip.off.open_empires')),
          h('a', { href: '#/modules', class: 'btn' }, t('dip.off.open_modules'))))));
  }

  // ---- left: counterparts and session
  function renderLeft() {
    const v = view();
    if (!v) return;
    const my = me();
    const notes = noteViews(v);
    const people = others();
    const sig = JSON.stringify([ctx.i18n.locale, filter, my, people.map(i => [i, answersState(i)]),
      notes.map(n => n.counterparts), v.game_date, v.paused, v.status]);
    if (sig === leftSig) return;
    leftSig = sig;
    const list = people.map((i) => {
      const count = notes.filter((n) => n.counterparts.includes(i.mxid)).length;
      const ans = answersState(i);
      return h('button', { type: 'button', class: 'ident', 'aria-pressed': String(filter === i.mxid), title: i.display_name, on: { click: () => selectCounterpart(i) } },
        emblem(i.display_name, i.country_id),
        h('span', { class: 'col', style: { gap: '0' } },
          h('span', { class: 'ellipsis' }, i.display_name || t('game.unnamed_empire')),
          h('span', { class: 'ctl' }, t(`dip.control.${i.control}`, { default: i.control }), ans === 'no_model' ? h('span', { class: 'warn' }, ` · ${t('dip.no_answer_short')}`) : null)),
        count ? h('span', { class: 'num tiny dim' }, String(count)) : h('span'));
    });
    mount(left.bodyEl,
      h('button', { type: 'button', class: 'ident all', 'aria-pressed': String(filter === null), on: { click: () => { filter = null; sel = null; mode = null; tab = 'correspondence'; render(); } } },
        h('span', { class: 'emblem ghost', 'aria-hidden': 'true' }, '∗'), h('span', null, t('dip.all_correspondence')), h('span', { class: 'num tiny dim' }, String(notes.length))),
      list.length ? h('div', { class: 'col', style: { gap: '.05rem' } }, list) : stateBox('empty', null, t('dip.no_counterparts')),
      h('div', { class: 'dip-self' },
        h('div', { class: 'label' }, t('dip.you_correspond')),
        my ? h('div', { class: 'row' }, emblem(my.display_name, my.country_id), h('span', { class: 'col', style: { gap: 0 } }, h('span', null, my.display_name), h('span', { class: 'ctl' }, t(`dip.control.${my.control}`, { default: my.control })))) : null,
        h('div', { class: 'dip-actions' },
          h('button', { type: 'button', class: 'btn small primary', on: { click: () => openComposer() } }, icon('send'), t('dip.write')),
          h('button', { type: 'button', class: 'btn small', on: { click: () => openMeetingForm() } }, t('dip.request_meeting')),
          h('button', { type: 'button', class: 'btn small ghost', on: { click: () => openDraftForm() } }, t('dip.draft_statement')))),
      sessionBlock(v));
  }

  function sessionBlock(v) {
    const gd = v.game_date ? dateText(v.game_date) : null;
    return h('div', { class: 'dip-session-block' },
      h('div', { class: 'label' }, t('dip.session')),
      defList([
        [t('dip.status'), t(`dip.session_status.${v.status}`, { default: v.status || '—' })],
        [t('dip.date_sync'), gd ? `${gd}${v.paused ? ` · ${t('dip.paused')}` : ''}` : h('span', { class: 'warn' }, t('dip.no_date'))],
      ]));
  }

  // ---- center: tabs and lists
  function renderCenter() {
    const v = view();
    const sig = JSON.stringify([ctx.i18n.locale, tab, filter, v, store.get('diplomacy').error]);
    if (sig === centerSig) return;
    centerSig = sig;
    const att = diplomacyAttention(v);
    const notes = noteViews(v);
    const openMeetings = (v.meetings || []).filter((m) => MEETING_OPEN.includes(m.meeting_status));
    const openDrafts = (v.drafts || []).filter((d) => ['draft', 'approved', 'publishing'].includes(d.status));
    const counts = {
      correspondence: att.delivery.length || null,
      meetings: att.invitations.length || null,
      rooms: null,
      documents: att.toSign.length || null,
      archive: null,
    };
    mount(centerTabs, tabs(TABS.map((id) => [id, t(`dip.tab.${id}`), counts[id]]), tab, (id) => { tab = id; ctx.sound.play('tap'); history.replaceState(null, '', `#/diplomacy/${id}`); renderCenter(); }, { label: t('dip.title') }));
    const sess = center.querySelector('.dip-session');
    if (sess) mount(sess, h('span', { class: 'tiny dim mono' }, v.game_date ? dateText(v.game_date) : ''));
    let body;
    if (tab === 'correspondence') body = renderNotes(notes);
    else if (tab === 'meetings') body = renderMeetings(v, openMeetings);
    else if (tab === 'rooms') body = renderRooms(v);
    else if (tab === 'documents') body = renderDrafts(v, openDrafts);
    else if (tab === 'politics') body = renderPolitics(v);
    else body = renderArchive(v);
    const scroller = center.bodyEl;
    const top = scroller.scrollTop;
    mount(center.bodyEl, staleNote(t, store.get('diplomacy')), body);
    scroller.scrollTop = top;
  }

  function renderNotes(notes) {
    const matching = filter ? notes.filter(n => noteInvolves({ mail: n.mail }, filter)) : notes;
    const parents = new Set(matching.map(n => n.replyTo).filter(Boolean));
    const list = filter ? notes.filter(n => matching.includes(n) || parents.has(n.id)) : notes;
    const head = filter ? h('div', { class: 'row dip-filter' }, h('span', { class: 'small' }, t('dip.filtered', { name: nameOf(filter) })), h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { filter = null; renderLeft(); renderCenter(); } } }, t('dip.clear_filter'))) : null;
    if (!list.length) return h('div', null, head, stateBox('empty', t('dip.no_notes_head'), t('dip.no_notes'), null, h('button', { type: 'button', class: 'btn small', on: { click: () => openComposer(filter ? { recipients: [countryOf(filter)] } : {}) } }, t('dip.write'))));
    return h('div', null, head, list.map((n) => h('button', {
      type: 'button', class: `note${n.fromMe ? ' out' : ' in'}`, dataset: { mailId: n.id }, 'aria-selected': String(sel && sel.kind === 'note' && sel.id === n.id), on: { click: () => select({ kind: 'note', id: n.id }) },
    },
    h('span', { class: 'hd' },
      h('span', { class: `kind k-${n.msgType}` }, t(`dip.kind.${n.msgType}`, { default: humanize(n.msgType) })),
      h('span', null, n.fromMe ? t('dip.to_names', { names: n.to.map(nameOf).join(', ') }) : t('dip.from_name', { name: n.from.map(nameOf).join(', ') })),
      h('span', { class: `vis v-${n.visibility}` }, t(`dip.vis.${n.visibility}`, { default: n.visibility }))),
    n.fromMe ? tierChip(t, n.delivery.tier, n.delivery.labelKey) : h('span', { class: 'tier t-response' }, t('dip.received')),
    h('span', { class: 'ct' }, n.content || h('span', { class: 'dim' }, t('dip.no_body'))))));
  }

  function renderPolitics(v) {
    const native = store.get('overview').data?.game_diplomacy;
    const truth = value => value === true ? t('common.yes') : value === false ? t('common.no') : t('common.unknown');
    const participants = (v.participant_country_ids || []).map(String);
    const commitments = (v.commitments || []).filter(c => !shownCommitment || c.commitment_id === shownCommitment);
    return h('div', { class: 'stack' },
      h('p', { class: 'notice-line info' }, t('dip.political_scope')),
      h('p', { class: 'tiny dim' }, t(v.game_effects_supported === false ? 'dip.game_effect_unsupported' : 'dip.protocol')),
      h('div', { class: 'row wrap-row' },
        h('button', { class: 'btn small', on: { click: () => openPolitical('commitment_record') } }, t('dip.record_commitment')),
        h('button', { class: 'btn small', on: { click: () => openPolitical('relation_set') } }, t('dip.set_relation')),
        h('a', { class: 'btn small', href: '#/command/diplomacy' }, t('dip.planning'))),
      dev() ? h('button', { class: 'btn small', on: { click: () => openForm('mail_document', { text: '', confirmed: false, intentKey: `mail-document:${uuid()}` }) } }, t('dip.mail_document')) : null,
      h('h3', null, t('dip.commitments')),
      shownCommitment ? h('a', { href: '#/diplomacy/politics' }, t('dip.commitments')) : null,
      shownCommitment && !commitments.length ? h('p', { class: 'dim' }, t('gdip.commitment_unavailable')) : null,
      commitments.map(c => h('article', { class: 'console' }, h('div', { class: 'console-body stack' },
        h('p', { class: 'verbatim' }, c.text),
        defList([[t('dip.from'), nameOf(c.country_id)], [t('dip.to'), c.counterparty_ids.map(nameOf).join(', ')],
          [t('dip.state'), t(`dip.commitment.${c.state}`, { default: c.state })], [t('dip.due'), dateText(c.due_game_date)]]),
        h('details', { class: 'more' }, h('summary', null, t('dip.evidence_detail')), jsonBlock({ provenance: c.provenance, fulfillment: c.fulfillment })),
        c.state === 'active' && (!c.execution || c.execution.kind === 'vanilla_proposal') &&
          c.counterparty_ids.length === 1 &&
          [c.country_id, ...c.counterparty_ids].every(id => participants.includes(String(id)))
          ? h('a', { class: 'btn small', href: `#/game-diplomacy/${encodeURIComponent(c.commitment_id)}` },
            t('gdip.apply_commitment')) : null,
        (v.native_commitment_receipts || []).filter(r => r.related_commitment === c.commitment_id).map(r =>
          h('div', { class: 'notice-line' }, t(receiptTier(r.status).labelKey),
            h('span', { class: 'dim tiny' }, [r.request_id, r.save_date].filter(Boolean).join(' · ')))),
        c.state === 'active' && [String(c.country_id), ...c.counterparty_ids.map(String)].includes(String(me()?.country_id))
          ? h('button', { class: 'btn small', on: { click: () => openPolitical('commitment_update', c) } }, t('dip.update_commitment')) : null))),
      h('h3', null, t('dip.relation')),
      (v.relations || []).map(r => h('div', { class: 'notice-line' },
        `${nameOf(r.from_country_id)} → ${nameOf(r.to_country_id)}: ${t(`dip.rel.${r.state}`, { default: r.state })} (${r.score ?? t('common.unknown')})`,
        h('details', null, h('summary', null, t('dip.evidence_detail')), jsonBlock(r.provenance)))),
      h('h3', null, t('dip.native_state')),
      defList([[t('dip.treaties'), native?.treaty_state?.status === 'known' && native.treaty_state.terms != null ? JSON.stringify(native.treaty_state.terms) : t('common.unknown')]]),
      (native?.contacts || []).map(c => h('details', { class: 'more' }, h('summary', null, c.name || t('game.unnamed_empire')),
        defList(['contact', 'communications', 'hostile', 'borders', 'closed_borders', 'subject', 'observed_war_opponent'].map(k => [t(`dip.flag.${k}`), truth(c[k])])),
        jsonBlock({ truce_id: c.truce_id ?? null, war_ids: c.relation_war_ids ?? null, source: c.source }))),
      h('h3', null, t('dip.game_pending')),
      (v.political_context?.game_actions || []).map(a => h('details', { class: 'more' },
        h('summary', null, `${a.action_id || a.id || ''} · ${a.state || a.status || t('common.unknown')}`), jsonBlock(a))));
  }

  function openPolitical(action, commitment = null) {
    openForm('political', { action, commitmentId: commitment?.commitment_id, counterpartyIds: [], toCountryId: '',
      text: '', due: '', state: action === 'commitment_update' ? 'fulfilled' : 'neutral', score: '',
      sourceKind: '', sourceReference: '', sourceDetail: '', intentKey: `political:${uuid()}` });
  }

  function renderPoliticalForm() {
    const f = form;
    const title = f.action === 'commitment_record' ? 'dip.record_commitment' : f.action === 'commitment_update' ? 'dip.update_commitment' : 'dip.set_relation';
    setRightTitle(t(title));
    const input = (key, type = 'text') => h('input', { type, value: f[key], on: { input: e => { f[key] = e.target.value; } } });
    const states = f.action === 'relation_set' ? RELATION_STATES : COMMITMENT_STATES.filter(s => s !== 'active');
    const save = actionButton(ctx, { label: t('common.save'), kind: 'platform', cls: 'btn primary', run: async () => {
      const b = buildPoliticalRecord(f.action, f);
      if (b.errors.length) return { ok: false, error: { message: b.errors.map(e => t(e)).join(' ') } };
      const [payload] = ledger.assign(f.intentKey, [b.payload]);
      const result = await post(payload);
      if (result.ok) { ledger.settle(f.intentKey); closeForm(); }
      return result;
    } });
    mount(right.bodyEl, h('div', { class: 'stack' },
      h('p', { class: 'notice-line info' }, t('dip.assertion')),
      f.action !== 'commitment_update' ? field(t('dip.to'), h('div', { class: 'stack' }, others().map(i => h('label', { class: 'row' },
        h('input', { type: f.action === 'relation_set' ? 'radio' : 'checkbox', name: 'political-party', value: i.country_id,
          on: { change: e => { if (f.action === 'relation_set') f.toCountryId = String(i.country_id);
            else f.counterpartyIds = e.target.checked ? [...f.counterpartyIds, String(i.country_id)] : f.counterpartyIds.filter(id => id !== String(i.country_id)); } } }), i.display_name)))) : null,
      f.action === 'commitment_record' ? field(t('draft.body'), h('textarea', { rows: 4, on: { input: e => { f.text = e.target.value; } } })) : null,
      f.action === 'commitment_record' ? field(t('dip.due'), input('due')) : field(t('dip.state'), h('select', { on: { change: e => { f.state = e.target.value; } } }, states.map(s => h('option', { value: s, selected: s === f.state }, t(`${f.action === 'relation_set' ? 'dip.rel' : 'dip.commitment'}.${s}`))))),
      f.action === 'relation_set' ? field(t('dip.score'), input('score', 'number')) : null,
      field(t('dip.evidence_kind'), input('sourceKind')), field(t('dip.evidence_reference'), input('sourceReference')),
      field(t('dip.evidence_detail'), input('sourceDetail')),
      h('div', { class: 'row wrap-row' }, h('button', { class: 'btn', on: { click: () => closeForm({ abandon: true }) } }, t('common.cancel')), save)));
  }

  function renderMeetings(v, open) {
    const my = me();
    const all = (v.meetings || []).slice().sort((a, b) => (MEETING_OPEN.includes(a.meeting_status) ? 0 : 1) - (MEETING_OPEN.includes(b.meeting_status) ? 0 : 1));
    const actions = h('div', { class: 'row' }, h('button', { type: 'button', class: 'btn small', on: { click: () => openMeetingForm() } }, t('dip.request_meeting')), h('span', { class: 'tiny dim grow' }, ctx.plural('dip.open_meetings', open.length)));
    if (!all.length) return h('div', null, actions, stateBox('empty', t('dip.no_meetings_head'), t('dip.no_meetings')));
    return h('div', null, actions, all.map((m) => {
      const r = meetingRole(m, my);
      const awaiting = r.invited && !(m.invitation_approvals || []).includes(my && my.mxid);
      return h('button', { type: 'button', class: 'op-card dip-meeting', 'aria-selected': String(sel && sel.kind === 'meeting' && sel.id === m.meeting_session_id), on: { click: () => select({ kind: 'meeting', id: m.meeting_session_id }) } },
        h('span', { class: 'row' }, h('span', { class: 'nm grow ellipsis' }, m.topic || t('dip.meeting_untitled')), meetingChip(m)),
        h('span', { class: 'tiny dim' }, [t(`meeting.mode.${m.mode}`, { default: m.mode }), t(`meeting.urgency.${m.urgency}`, { default: String(m.urgency) }), (m.participants || []).map(nameOf).join(', ')].join(' · ')),
        awaiting ? h('span', { class: 'tier t-caution' }, t('meeting.awaiting_you')) : r.chairman ? h('span', { class: 'tiny ink2' }, t('meeting.you_chair')) : null);
    }));
  }

  function meetingChip(m) {
    const st = m.meeting_status;
    const tier = st === 'active' ? 'verified' : st === 'completed' ? 'recorded' : ['rejected', 'cancelled'].includes(st) ? 'cancelled' : 'submitted';
    return h('span', { class: `tier t-${tier}` }, t(`meeting.status.${st}`, { default: st }));
  }

  function renderRooms(v) {
    const rooms = (v.rooms || []).map((r) => roomInfo(v, r));
    if (!rooms.length) return stateBox('empty', t('dip.no_rooms_head'), t('dip.no_rooms'));
    const order = { lobby: 0, meeting: 1, ad_hoc: 2, private: 3 };
    rooms.sort((a, b) => (order[a.kind] ?? 9) - (order[b.kind] ?? 9));
    return h('div', null, h('p', { class: 'tiny dim' }, t('dip.rooms_note')), rooms.map((r) => {
      const msgs = roomMessages(v, r.room_id);
      const last = msgs[msgs.length - 1];
      return h('button', { type: 'button', class: 'op-card dip-room', 'aria-selected': String(sel && sel.kind === 'room' && sel.id === r.room_id), on: { click: () => select({ kind: 'room', id: r.room_id }) } },
        h('span', { class: 'row' }, h('span', { class: 'nm grow ellipsis' }, roomTitle(r)), h('span', { class: 'badge-s' }, t(`dip.room.${r.kind}`, { default: r.kind })), r.closed ? h('span', { class: 'tier t-muted' }, t('dip.room_closed')) : null),
        h('span', { class: 'tiny dim ellipsis' }, last ? `${nameOf(last.sender)}: ${(last.content && last.content.body) || ''}` : t('dip.room_quiet')),
        h('span', { class: 'tiny dim' }, ctx.plural('dip.messages_n', msgs.length)));
    }));
  }

  function roomTitle(r) {
    if (r.kind === 'lobby') return r.name || t('dip.galaxy_hall');
    if (r.meeting && r.meeting.topic) return r.meeting.topic;
    return t('dip.channel_with', { names: r.others.join(', ') || '—' });
  }

  function renderDrafts(v, open) {
    const my = me();
    const actions = h('div', { class: 'row' }, h('button', { type: 'button', class: 'btn small', on: { click: () => openDraftForm() } }, t('dip.draft_statement')), h('span', { class: 'tiny dim grow' }, ctx.plural('dip.open_drafts', open.length)));
    const list = (v.drafts || []).filter((d) => d.status !== 'published' && d.status !== 'cancelled');
    if (!list.length) return h('div', null, actions, stateBox('empty', t('dip.no_drafts_head'), t('dip.no_drafts')));
    return h('div', null, actions, list.map((d) => {
      const st = draftApprovalState(d);
      const acts = draftActions(d, my);
      const approved = st.rows.filter((r) => r.state === 'approved').length;
      return h('button', { type: 'button', class: 'op-card dip-draft', 'aria-selected': String(sel && sel.kind === 'draft' && sel.id === d.draft_id), on: { click: () => select({ kind: 'draft', id: d.draft_id }) } },
        h('span', { class: 'row' }, h('span', { class: 'nm grow ellipsis' }, d.title || shortId(d.draft_id)), draftChip(d)),
        h('span', { class: 'tiny dim' }, [t(`draft.type.${d.publication_type}`, { default: d.publication_type }), t('draft.revision_n', { n: d.revision }), t('draft.approved_of', { n: approved, total: st.rows.length })].join(' · ')),
        acts.approve ? h('span', { class: 'tier t-caution' }, t('draft.awaiting_you')) : null);
    }));
  }

  function draftChip(d) {
    const tier = d.status === 'published' ? 'verified' : d.status === 'approved' ? 'accepted' : d.status === 'cancelled' ? 'cancelled' : d.status === 'publishing' ? 'submitted' : 'proposal';
    return h('span', { class: `tier t-${tier}` }, t(`draft.status.${d.status}`, { default: d.status }));
  }

  function renderArchive(v) {
    const done = (v.meetings || []).filter((m) => MEETING_DONE.includes(m.meeting_status));
    const published = (v.drafts || []).filter((d) => ['published', 'cancelled'].includes(d.status));
    const groups = [
      ['meetings', done, (m) => h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'meeting', id: m.meeting_session_id }) } }, h('span', { class: 'row' }, h('span', { class: 'nm grow ellipsis' }, m.topic || t('dip.meeting_untitled')), meetingChip(m)), h('span', { class: 'tiny dim' }, (m.participants || []).map(nameOf).join(', ')))],
      ['documents', published, (d) => h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'draft', id: d.draft_id }) } }, h('span', { class: 'row' }, h('span', { class: 'nm grow ellipsis' }, d.title), draftChip(d)), h('span', { class: 'tiny dim' }, t(`draft.type.${d.publication_type}`, { default: d.publication_type })))],
      ['signed', v.signed_documents || [], (s, i) => h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'archive', id: `signed:${i}` }) } }, h('span', { class: 'nm' }, (s.document && (s.document.title || s.document.name)) || shortId(s.document_id)), h('span', { class: 'tiny dim' }, (s.signed_by_country_ids || []).map(nameOf).join(', ')))],
      ['meeting_archives', v.archives || [], (a, i) => h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'archive', id: `archive:${i}` }) } }, h('span', { class: 'nm' }, archiveTitle(a)), h('span', { class: 'tiny dim' }, archiveSub(a)))],
      ['room_archives', v.room_archives || [], (a, i) => h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'archive', id: `room:${i}` }) } }, h('span', { class: 'nm' }, archiveTitle(a)), h('span', { class: 'tiny dim' }, archiveSub(a)))],
      ['game_actions', v.game_executions || [], (x, i) => { const c = classifyExecution(x); return h('button', { type: 'button', class: 'op-card', on: { click: () => select({ kind: 'archive', id: `exec:${i}` }) } }, h('span', { class: 'row' }, h('span', { class: 'nm grow' }, humanize(x.action_type || x.kind || x.action || 'action')), tierChip(t, c.tier, c.labelKey))); }],
    ];
    const any = groups.some(([, list]) => list.length);
    if (!any) return stateBox('empty', t('dip.archive_empty_head'), t('dip.archive_empty'));
    return h('div', null, groups.filter(([, list]) => list.length).map(([key, list, fn]) => h('section', { class: 'dip-arch-group' },
      h('div', { class: 'label' }, t(`dip.archive.${key}`), h('span', { class: 'num dim' }, ` ${list.length}`)),
      list.map((x, i) => fn(x, i)))));
  }

  function archiveTitle(a) { return (a && (a.title || a.topic || (a.room && a.room.name) || (a.meeting && a.meeting.topic) || a.id)) || t('dip.archive_record'); }
  function archiveSub(a) { const m = a && (a.members || (a.room && a.room.members) || (a.meeting && (a.meeting.participants || []).map((p) => p.mxid))); return Array.isArray(m) ? m.map(nameOf).join(', ') : ''; }

  // ---- right: detail / composer
  function select(s) {
    mode = null; form = null;
    sel = s;
    detailSig = null;
    ctx.sound.play('tap');
    renderCenter(); renderRight(true);
  }

  function selectCounterpart(i) {
    filter = i.mxid;
    tab = 'correspondence';
    sel = { kind: 'counterpart', id: i.mxid };
    mode = null; form = null; detailSig = null;
    ctx.sound.play('tap');
    renderLeft(); renderCenter(); renderRight(true);
  }

  function renderRight(force = false) {
    const v = view();
    if (!v) return;
    if (mode) {
      const signature = formContextSignature(v);
      if (force || signature !== formContext) renderForm();
      return;
    }
    const entity = currentEntity(v);
    const gate = ctx.can('platform');
    const rightData = !entity ? diplomacyAttention(v)
      : sel.kind === 'meeting' ? [(v.drafts || []).filter(d => d.meeting_session_id === entity.meeting_session_id),
        (entity.participants || []).map(p => answersState(identityByMxid(ids(), p.mxid)))]
      : sel.kind === 'draft' ? [v.game_effects_supported, (v.meetings || []).find(m => m.meeting_session_id === entity.meeting_session_id)]
      : sel.kind === 'counterpart' ? [relationWith(v, entity.country_id), commitmentsWith(v, entity.country_id), healthById.get(String(entity.country_id)), noteViews(v).map(n => n.counterparts)]
      : sel.kind === 'room' ? [roomInfo(v, entity.room), noteViews(v).filter(n => n.room === sel.id)] : null;
    const sig = JSON.stringify([ctx.i18n.locale, sel, entity?.room || entity, ids(), me(), gate.ok, gate.reason, dev(), rightData]);
    if (!force && sig === detailSig) {
      if (sel?.kind === 'room') roomPanel?.update();
      return;
    }
    detailSig = sig;
    const roomText = sel?.kind === 'room' && roomPanel?.roomId === sel.id ? roomPanel.draft() : '';
    roomPanel = null;
    setRightTitle(t('dip.detail'));
    let body;
    if (!sel || !entity) body = homeDetail(v);
    else if (sel.kind === 'note') body = noteDetail(v, entity);
    else if (sel.kind === 'meeting') body = meetingDetail(v, entity);
    else if (sel.kind === 'room') body = roomDetail(v, entity, roomText);
    else if (sel.kind === 'draft') body = draftDetail(v, entity);
    else if (sel.kind === 'counterpart') body = counterpartDetail(v, entity);
    else body = archiveDetail(v, entity);
    mount(right.bodyEl, body);
  }

  function setRightTitle(text) { const hEl = right.querySelector('.console-head h2'); if (hEl) hEl.textContent = text; }

  function currentEntity(v) {
    if (!sel) return null;
    if (sel.kind === 'note') return noteViews(v).find((n) => n.id === sel.id) || null;
    if (sel.kind === 'meeting') return (v.meetings || []).find((m) => m.meeting_session_id === sel.id) || null;
    if (sel.kind === 'room') { const r = (v.rooms || []).find((x) => x.room_id === sel.id); return r ? { room: r, messages: roomMessages(v, r.room_id) } : null; }
    if (sel.kind === 'draft') return (v.drafts || []).find((d) => d.draft_id === sel.id) || null;
    if (sel.kind === 'counterpart') return identityByMxid(ids(), sel.id);
    if (sel.kind === 'archive') {
      const [k, i] = String(sel.id).split(':');
      const src = { signed: v.signed_documents, archive: v.archives, room: v.room_archives, exec: v.game_executions }[k] || [];
      return src[Number(i)] ? { k, item: src[Number(i)] } : null;
    }
    return null;
  }

  function homeDetail(v) {
    const att = diplomacyAttention(v);
    const items = [
      ...att.invitations.map((m) => h('button', { type: 'button', class: 'attn-item', on: { click: () => { tab = 'meetings'; select({ kind: 'meeting', id: m.meeting_session_id }); } } }, lamp('caution'), h('span', { class: 'ttl' }, t('meeting.invitation_from', { name: nameOf(m.chairman_mxid) })), h('span', { class: 'det' }, m.topic || ''))),
      ...att.toSign.map((d) => h('button', { type: 'button', class: 'attn-item', on: { click: () => { tab = 'documents'; select({ kind: 'draft', id: d.draft_id }); } } }, lamp('caution'), h('span', { class: 'ttl' }, t('draft.sign_request')), h('span', { class: 'det' }, d.title || ''))),
      ...att.delivery.map((n) => h('button', { type: 'button', class: 'attn-item', on: { click: () => { tab = 'correspondence'; select({ kind: 'note', id: n.id }); } } }, lamp(n.status === 'failed' ? 'alert' : 'uncertain'), h('span', { class: 'ttl' }, t(n.delivery.labelKey)), h('span', { class: 'det' }, t('dip.to_names', { names: n.to.map(nameOf).join(', ') })))),
    ];
    return h('div', { class: 'stack' },
      h('div', { class: 'label' }, t('dip.awaiting_you')),
      items.length ? h('div', null, items) : stateBox('empty', null, t('dip.nothing_awaiting')),
      h('div', { class: 'sep' }),
      h('div', { class: 'label' }, t('dip.begin')),
      h('div', { class: 'dip-start' },
        startCard('send', t('dip.write'), t('dip.write_desc'), () => openComposer()),
        startCard('diplomacy', t('dip.request_meeting'), t('dip.meeting_desc'), () => openMeetingForm()),
        startCard('layers', t('dip.draft_statement'), t('dip.statement_desc'), () => openDraftForm())),
      h('p', { class: 'tiny dim' }, t('dip.truth_note')));
  }
  function startCard(ic, title, desc, fn) {
    return h('button', { type: 'button', class: 'dip-start-card', on: { click: fn } }, icon(ic), h('span', { class: 'col', style: { gap: '.15rem' } }, h('span', { class: 'nm' }, title), h('span', { class: 'tiny dim' }, desc)));
  }

  // ---- formal document rendering (state paper)
  function documentEl({ kind, title = null, rows = [], body = '', sections = [], seal = null, signatories = null, stamp = null }) {
    return h('article', { class: 'doc', 'aria-label': kind },
      h('div', { class: 'kind' }, kind),
      title ? h('h3', { class: 'doc-title' }, title) : null,
      rows.length ? h('dl', { class: 'hdr' }, rows.filter(Boolean).flatMap(([k, val]) => [h('dt', null, k), h('dd', null, val === null || val === undefined || val === '' ? '—' : val)])) : null,
      h('div', { class: 'body' }, body || h('span', { class: 'dim' }, t('dip.no_body'))),
      sections.map((s) => sectionEl(s)),
      signatories ? h('div', { class: 'signatories' }, h('div', { class: 'k' }, t('draft.signatories')), signatories) : null,
      stamp,
      seal ? h('div', { class: 'seal' }, seal) : null);
  }

  function sectionValue(key, value) {
    if (key === 'proposalType') return t(`dip.ptype.${value}`, { default: humanize(value) });
    if (key === 'decision') return t(`dip.decision.${value}`, { default: humanize(value) });
    if (key === 'declarationType') return t(`dip.dtype.${value}`, { default: humanize(value) });
    return String(value ?? '—');
  }
  function sectionEl(s) {
    const label = t(`dip.sec.${s.key}`, { default: humanize(s.key) });
    if (s.entries) return h('div', { class: 'sec' }, h('div', { class: 'k' }, label), s.entries.length ? h('dl', { class: 'terms' }, s.entries.flatMap(([k, val]) => [h('dt', null, k === 'ultimatum_id' || k === 'war_goal_id' ? t(`dip.param.${k}`) : k), h('dd', null, typeof val === 'object' ? JSON.stringify(val) : String(val))])) : h('div', { class: 'dim small' }, t('dip.none')));
    if (s.list) return h('div', { class: 'sec' }, h('div', { class: 'k' }, label), s.list.length ? h('ol', null, s.list.map((x) => h('li', null, x))) : h('div', { class: 'dim small' }, t('dip.none')));
    if (s.date) return h('div', { class: 'sec' }, h('div', { class: 'k' }, label), h('div', { class: 'num' }, dateText(s.date)));
    return h('div', { class: 'sec' }, h('div', { class: 'k' }, label), h('div', null, sectionValue(s.key, s.value)));
  }

  function noteSections(n) {
    const prev = previewDocuments([{ msg_type: n.msgType, payload: n.payload, recipients: [], content: n.content }], {});
    return (prev[0] && prev[0].sections) || [];
  }

  function noteDetail(v, n) {
    setRightTitle(t(`dip.kind.${n.msgType}`, { default: humanize(n.msgType) }));
    const replied = n.replyTo ? noteViews(v).find((x) => x.id === n.replyTo) : null;
    const sender = n.from[0] && n.from[0].mxid;
    const senderCountry = countryOf(sender);
    const doc = documentEl({
      kind: `${t(n.formal ? 'dip.formal_doc' : 'dip.note_doc')} · ${t(`dip.kind.${n.msgType}`, { default: humanize(n.msgType) })}`,
      title: n.payload && n.payload.subject ? n.payload.subject : null,
      rows: [
        [t('dip.from'), n.from.map(nameOf).join(', ')],
        [t('dip.to'), n.to.map(nameOf).join(', ')],
        [t('dip.visibility'), t(`dip.vis.${n.visibility}`, { default: n.visibility })],
        v.game_effects_supported === false && ['proposal', 'response', 'ultimatum'].includes(n.msgType)
          ? [t('dip.state'), t('dip.game_effect_not_executed')] : null,
        n.replyTo ? [t('dip.in_reply_to'), replied ? h('button', { type: 'button', class: 'linkish', on: { click: () => select({ kind: 'note', id: replied.id }) } }, `${t(`dip.kind.${replied.msgType}`)} · ${replied.from.map(nameOf).join(', ')}`) : shortId(n.replyTo)] : null,
      ],
      body: n.content,
      sections: n.msgType === 'meeting_request' ? [] : noteSections(n).filter((s) => !['subject'].includes(s.key)),
      seal: `${t('dip.delivery_id')} ${n.id}${n.eventId ? ` · ${n.eventId}` : ''}`,
    });
    const delivery = n.fromMe ? h('div', { class: 'row wrap-row' }, tierChip(t, n.delivery.tier, n.delivery.labelKey), h('span', { class: 'tiny dim' }, t(`delivery_desc.${n.status}`, { default: '' }))) : h('div', { class: 'tiny dim' }, t('dip.received_note'));
    const acts = [];
    if (respondableNotes([n]).length && others().some(i => Number(i.country_id) === senderCountry)) {
      acts.push(h('button', { type: 'button', class: 'btn small', on: { click: () => openComposer({ msgType: 'message', recipients: [senderCountry], replyTo: n.id, visibility: n.visibility === 'public' ? 'public' : 'private', step: 3 }) } }, t('dip.reply')));
      if (['proposal', 'ultimatum', 'declaration', 'message'].includes(n.msgType)) acts.push(h('button', { type: 'button', class: 'btn small primary', on: { click: () => openComposer({ msgType: 'response', recipients: [senderCountry], replyTo: n.id, step: 3 }) } }, t('dip.respond_formally')));
    }
    if (n.fromMe && ['uncertain', 'failed'].includes(n.status)) {
      acts.push(actionButton(ctx, {
        label: t('dip.reconcile'), kind: 'platform', cls: 'btn small',
        title: t('dip.reconcile_hint'),
        run: () => { const b = buildMailRetry(n.id); return post(b.payload); },
        classify: classifyDelivery,
      }));
    }
    return h('div', { class: 'stack' }, delivery, doc, acts.length ? h('div', { class: 'row wrap-row' }, acts) : null,
      n.fromMe && ['uncertain', 'failed'].includes(n.status) ? h('p', { class: 'tiny dim' }, t('dip.reconcile_hint')) : null,
      dev() ? h('details', { class: 'more' }, h('summary', null, t('dip.raw')), jsonBlock(n.mail)) : null);
  }

  function meetingDetail(v, m) {
    setRightTitle(t('dip.meeting'));
    const my = me();
    const r = meetingRole(m, my);
    const approvals = new Set(m.invitation_approvals || []);
    const joined = new Set(m.joined_mxids || []);
    const parts = h('table', { class: 'data dip-parts' },
      h('thead', null, h('tr', null, h('th', null, t('dip.participant')), h('th', null, t('meeting.invitation')), h('th', null, t('meeting.joined')))),
      h('tbody', null, (m.participants || []).map((p) => {
        const idn = identityByMxid(ids(), p.mxid);
        const ans = answersState(idn);
        return h('tr', null,
          h('td', null, nameOf(p), p.mxid === m.chairman_mxid ? h('span', { class: 'badge-s on', style: { marginLeft: '.4rem' } }, t('meeting.chair')) : null,
            ans === 'no_model' ? h('div', { class: 'tiny warn' }, t('dip.no_answer')) : null),
          h('td', null, m.mode === 'ad_hoc' ? '—' : approvals.has(p.mxid) ? h('span', { class: 'tier t-verified' }, t('meeting.accepted')) : m.meeting_status === 'rejected' ? h('span', { class: 'tier t-rejected' }, t('meeting.declined')) : h('span', { class: 'tier t-submitted' }, t('meeting.pending'))),
          h('td', null, joined.has(p.mxid) ? '●' : '—'));
      })));
    const drafts = (v.drafts || []).filter((d) => d.meeting_session_id === m.meeting_session_id);
    const acts = [];
    if (r.participant && !MEETING_DONE.includes(m.meeting_status)) acts.push(actionButton(ctx, {
      label: t('common.refresh'), kind: 'platform', cls: 'btn small', run: () => post(buildMeetingRefresh(m.meeting_session_id).payload),
    }));
    if (r.invited && !approvals.has(my && my.mxid) && m.meeting_status === 'requested') {
      acts.push(actionButton(ctx, { label: t('meeting.accept'), kind: 'platform', cls: 'btn small primary', run: () => post(buildInviteResponse(m.meeting_session_id, true).payload) }));
      acts.push(actionButton(ctx, { label: t('meeting.decline'), confirmLabel: t('meeting.decline_confirm'), kind: 'platform', cls: 'btn small danger', run: () => post(buildInviteResponse(m.meeting_session_id, false).payload) }));
    }
    if (m.room_id) acts.push(h('button', { type: 'button', class: 'btn small', on: { click: () => { tab = 'rooms'; select({ kind: 'room', id: m.room_id }); } } }, t('meeting.open_room')));
    if (m.meeting_status === 'active' && m.room_id && (m.mode === 'ad_hoc' ? r.participant : r.chairman)) {
      acts.push(h('button', { type: 'button', class: 'btn small', on: { click: () => openDraftForm({ meeting: m }) } }, t('meeting.draft_communique')));
    }
    if (canCompleteMeeting(m, my)) {
      const completion = () => {
        const latest = view();
        return buildMeetingComplete(latest?.meetings?.find(item => item.meeting_session_id === m.meeting_session_id), latest?.drafts || []);
      };
      acts.push(actionButton(ctx, {
        label: t('meeting.complete'), confirmLabel: t('meeting.complete_confirm'), kind: 'platform', cls: 'btn small',
        disabled: () => {
          const chk = completion();
          return chk.errors.length ? t('meeting.complete_blocked', { n: chk.openDrafts.length }) : null;
        },
        run: () => post(completion().payload),
      }));
    }
    let limitCtl = null;
    if (r.chairman && m.mode === 'formal' && !MEETING_DONE.includes(m.meeting_status)) {
      let val = String(m.speech_limit ?? 30);
      const input = h('input', { type: 'number', min: 1, max: 999, value: val, 'aria-label': t('meeting.speech_limit'), on: { input: (e) => { val = e.target.value; } } });
      limitCtl = h('div', { class: 'dip-limit' }, field(t('meeting.speech_limit'), input, { help: t('meeting.speech_limit_help', { used: m.speech_count ?? 0 }) }),
        actionButton(ctx, { label: t('common.apply'), kind: 'platform', cls: 'btn small', run: () => { const b = buildSpeechLimit(m.meeting_session_id, Math.round(Number(val))); if (b.errors.length) return { ok: false, error: { message: t(b.errors[0]) } }; return post(b.payload); } }));
    }
    const wait = m.meeting_status === 'requested' ? h('div', { class: 'notice-line info' }, t('meeting.wait_explain')) : null;
    return h('div', { class: 'stack' },
      h('div', { class: 'doc meeting-doc' },
        h('div', { class: 'kind' }, `${t(`meeting.mode.${m.mode}`, { default: m.mode })} · ${t(`meeting.urgency.${m.urgency}`, { default: String(m.urgency) })}`),
        h('h3', { class: 'doc-title' }, m.topic || t('dip.meeting_untitled')),
        h('div', { class: 'row', style: { justifyContent: 'center' } }, meetingChip(m)),
        defList([
          [t('meeting.chair'), m.chairman_mxid ? nameOf(m.chairman_mxid) : t('meeting.no_chair')],
          [t('meeting.your_role'), r.chairman ? t('meeting.role_chair') : r.participant ? t('meeting.role_participant') : '—'],
          [t('meeting.speech'), m.mode === 'formal' ? `${m.speech_count ?? 0} / ${m.speech_limit ?? '—'}` : '—'],
          m.room_id ? [t('meeting.room'), h('span', { class: 'mono tiny' }, m.room_id)] : null,
        ]),
        h('div', { class: 'seal' }, `${t('meeting.session')} ${m.meeting_session_id}`)),
      wait, parts,
      acts.length ? h('div', { class: 'row wrap-row' }, acts) : null,
      limitCtl,
      drafts.length ? h('div', null, h('div', { class: 'label' }, t('meeting.drafts')), drafts.map((d) => h('button', { type: 'button', class: 'op-card', on: { click: () => { tab = 'documents'; select({ kind: 'draft', id: d.draft_id }); } } }, h('span', { class: 'row' }, h('span', { class: 'nm grow' }, d.title), draftChip(d))))) : null,
      dev() ? h('details', { class: 'more' }, h('summary', null, t('dip.raw')), jsonBlock(m)) : null);
  }

  function roomDetail(v, ent, initialText) {
    const info = roomInfo(v, ent.room);
    setRightTitle(roomTitle(info));
    const list = h('div', { class: 'room-msgs', role: 'log', 'aria-live': 'polite' });
    const my = me();
    let lastMessages;
    let text = initialText;
    function update() {
      const vv = view();
      const msgs = roomMessages(vv, ent.room.room_id);
      const signature = JSON.stringify(msgs.map(m => [m, nameOf(m.sender)]));
      if (signature === lastMessages) return;
      lastMessages = signature;
      const stick = list.scrollTop + list.clientHeight >= list.scrollHeight - 20;
      mount(list, msgs.length ? msgs.map((m) => h('div', { class: `room-msg${my && m.sender === my.mxid ? ' me' : ''}` },
        h('div', { class: 's' }, `${nameOf(m.sender)}${m.event_id ? ` · ${m.event_id}` : ''}`),
        h('div', { class: 'wrap' }, (m.content && m.content.body) || ''))) : h('div', { class: 'tiny dim' }, t('dip.room_quiet')));
      if (stick || msgs.length <= 1) list.scrollTop = list.scrollHeight;
    }
    update();
    roomPanel = { roomId: ent.room.room_id, update, draft: () => text };
    const area = h('textarea', { rows: 3, maxLength: MAX_CONTENT, value: text, placeholder: t('dip.room_placeholder'),
      'aria-label': t('dip.room_compose'), on: { input: (e) => { text = e.target.value; sendBtn.refresh(); } } });
    const sendBtn = actionButton(ctx, {
      label: t('chat.send'), kind: 'platform', cls: 'btn small primary',
      disabled: () => {
        const current = view()?.rooms?.find(room => room.room_id === ent.room.room_id);
        if (!current || roomInfo(view(), current).closed) return t('dip.room_closed');
        const [error] = buildSendText(ent.room.room_id, text).errors;
        return error ? t(error) : null;
      },
      run: async () => {
        const b = buildSendText(ent.room.room_id, text);
        if (b.errors.length) return { ok: false, error: { message: t(b.errors[0]) } };
        const res = await post({ ...b.payload, request_id: uuid() });
        if (res.ok) { text = ''; area.value = ''; sendBtn.refresh(); }
        return res;
      },
      classify: classifyDelivery,
    });
    area.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendBtn.button.click(); } });
    const roomNotes = noteViews(v).filter((n) => n.room === ent.room.room_id);
    return h('div', { class: 'stack room-detail' },
      h('div', { class: 'tiny dim' }, `${t(`dip.room.${info.kind}`, { default: info.kind })} · ${t('dip.members', { names: (ent.room.members || []).map(nameOf).join(', ') })}`),
      list,
      h('div', { class: 'dip-room-compose' }, area, h('div', { class: 'row' }, h('span', { class: 'tiny dim grow' }, t('dip.room_hint')), sendBtn)),
      info.canAdHoc ? h('div', { class: 'row wrap-row' }, h('button', { type: 'button', class: 'btn small', on: { click: () => openDraftForm({ adhocRoom: ent.room }) } }, t('dip.adhoc_communique')), h('span', { class: 'tiny dim' }, t('dip.adhoc_hint'))) : null,
      roomNotes.length ? h('details', { class: 'more' }, h('summary', null, ctx.plural('dip.room_notes', roomNotes.length)), roomNotes.map((n) => h('button', { type: 'button', class: 'linkish block', on: { click: () => { tab = 'correspondence'; select({ kind: 'note', id: n.id }); } } }, `${t(`dip.kind.${n.msgType}`)} · ${n.content.slice(0, 80)}`))) : null);
  }

  function draftDetail(v, d) {
    setRightTitle(t(`draft.type.${d.publication_type}`, { default: d.publication_type }));
    const my = me();
    const st = draftApprovalState(d);
    const acts = draftActions(d, my);
    const sigs = h('div', { class: 'approvals' }, st.rows.map((r) => h('div', { class: 'r' },
      h('span', null, nameOf(r.mxid)),
      h('span', { class: `tier t-${{ approved: 'verified', pending: 'submitted', rejected: 'rejected', stale: 'uncertain' }[r.state]}` }, t(`draft.approval.${r.state}`)))));
    const meeting = d.meeting_session_id ? (v.meetings || []).find((m) => m.meeting_session_id === d.meeting_session_id) : null;
    const doc = documentEl({
      kind: `${t(`draft.type.${d.publication_type}`, { default: d.publication_type })} · ${t('draft.revision_n', { n: d.revision })}`,
      title: d.title,
      rows: [
        [t('draft.status_label'), draftChip(d)],
        v.game_effects_supported === false ? [t('dip.state'), t('dip.game_effect_not_executed')] : null,
        meeting ? [t('dip.meeting'), h('button', { type: 'button', class: 'linkish', on: { click: () => { tab = 'meetings'; select({ kind: 'meeting', id: meeting.meeting_session_id }); } } }, meeting.topic || t('dip.meeting_untitled'))] : null,
      ],
      body: d.body,
      signatories: sigs,
      seal: `${t('draft.hash')} ${d.document_hash || '—'}`,
    });
    const submitDraft = (action, build) => {
      const latest = view()?.drafts?.find(draft => draft.draft_id === d.draft_id);
      if (!latest || latest.revision !== d.revision || latest.document_hash !== d.document_hash ||
          !draftActions(latest, me())[action]) return staleDocument();
      const result = build(latest);
      return result.errors.length ? { ok: false, error: { message: t(result.errors[0]) } } : post(result.payload);
    };
    const buttons = [];
    if (acts.approve) buttons.push(actionButton(ctx, { label: t('draft.approve_rev', { n: d.revision }), kind: 'platform', cls: 'btn small primary', title: t('draft.approve_hint'), run: () => submitDraft('approve', buildDraftApprove) }));
    if (acts.publish) buttons.push(actionButton(ctx, { label: t('draft.publish'), confirmLabel: t('draft.publish_confirm'), kind: 'platform', cls: 'btn small primary', run: () => submitDraft('publish', buildDraftPublish), classify: classifyDelivery }));
    if (acts.revise) buttons.push(h('button', { type: 'button', class: 'btn small', on: { click: () => openReviseForm(d) } }, t('draft.revise')));
    if (acts.reject) buttons.push(actionButton(ctx, { label: t('draft.reject'), confirmLabel: t('draft.reject_confirm'), kind: 'platform', cls: 'btn small', run: () => post(buildDraftReject(d.draft_id).payload) }));
    if (acts.cancel) buttons.push(actionButton(ctx, { label: t('draft.withdraw'), confirmLabel: t('draft.withdraw_confirm'), kind: 'platform', cls: 'btn small danger', run: () => post(buildDraftCancel(d.draft_id).payload) }));
    const pending = st.rows.filter((r) => r.state !== 'approved' && (!my || r.mxid !== my.mxid));
    const waitNote = ['draft', 'approved'].includes(d.status) && !st.allApproved && pending.length
      ? h('div', { class: 'notice-line info' }, t('draft.waiting_on', { names: pending.map((r) => nameOf(r.mxid)).join(', ') })) : null;
    return h('div', { class: 'stack' },
      doc, waitNote,
      st.rows.some((r) => r.state === 'stale') ? h('div', { class: 'tiny dim' }, t('draft.stale_note')) : null,
      buttons.length ? h('div', { class: 'row wrap-row' }, buttons) : (['published', 'cancelled'].includes(d.status) ? null : h('div', { class: 'tiny dim' }, t('draft.no_actions'))),
      (d.history || []).length ? h('details', { class: 'more' }, h('summary', null, t('draft.history')), h('ol', { class: 'dip-history' }, d.history.map((x) => h('li', null,
        h('span', { class: 'mono tiny' }, `r${x.revision}`), ' ', t(`draft.event.${x.action}`, { default: humanize(x.action) }), ' · ', nameOf(x.actor), x.at ? h('span', { class: 'dim tiny' }, ` · ${fmtDateTime(x.at)}`) : null)))) : null,
      dev() ? h('details', { class: 'more' }, h('summary', null, t('dip.raw')), jsonBlock(d)) : null);
  }

  function counterpartDetail(v, i) {
    setRightTitle(i.display_name || t('game.unnamed_empire'));
    const notes = noteViews(v).filter((n) => n.counterparts.includes(i.mxid));
    const rel = relationWith(v, i.country_id);
    const com = commitmentsWith(v, i.country_id);
    const ans = answersState(i);
    const hth = healthById.get(String(i.country_id));
    return h('div', { class: 'stack' },
      h('div', { class: 'dip-dossier' }, emblem(i.display_name, i.country_id), h('div', { class: 'col', style: { gap: '.1rem' } }, h('strong', null, i.display_name), h('span', { class: 'ctl' }, t(`dip.control.${i.control}`, { default: i.control })), h('span', { class: 'tiny dim mono' }, `#${i.country_id}`))),
      i.control === 'llm' ? h('div', { class: `notice-line ${ans === 'no_model' ? '' : 'info'}` },
        ans === 'no_model' ? t('dip.no_answer_long') : ans === 'configured' ? t('dip.answers_model') : t('dip.answers_unknown')) : null,
      defList([
        [t('dip.correspondence_n'), String(notes.length)],
        [t('dip.relation'), rel.length ? rel.map((r) => `${t(`dip.rel.${r.state}`, { default: humanize(r.state) })} (${r.score ?? t('common.unknown')})`).join(', ') : t('dip.none_recorded')],
        [t('dip.commitments'), com.length ? String(com.length) : t('dip.none_recorded')],
        hth ? [t('dip.governed'), hth.governed ? t('common.yes') : t('common.no')] : null,
      ]),
      h('p', { class: 'tiny dim' }, t('dip.privacy_note')),
      h('div', { class: 'row wrap-row' },
        h('button', { type: 'button', class: 'btn small primary', on: { click: () => openComposer({ recipients: [Number(i.country_id)] }) } }, t('dip.write')),
        h('button', { type: 'button', class: 'btn small', on: { click: () => openMeetingForm({ recipients: [Number(i.country_id)] }) } }, t('dip.request_meeting'))),
      com.length ? h('details', { class: 'more' }, h('summary', null, t('dip.commitments')), jsonBlock(com)) : null);
  }

  function archiveDetail(v, ent) {
    if (ent.k === 'exec') {
      const x = ent.item; const c = classifyExecution(x);
      setRightTitle(t('dip.archive.game_actions'));
      return h('div', { class: 'stack' }, h('div', { class: 'row' }, tierChip(t, c.tier, c.labelKey)),
        c.tier === 'accepted' ? h('div', { class: 'tiny dim' }, t('tier.accepted_note')) : null,
        c.tier === 'recorded' ? h('div', { class: 'tiny dim' }, t('tier.recorded_note')) : null,
        defList([[t('dip.action'), humanize(x.action_type || x.kind || x.action)], [t('dip.state'), x.raw_state || x.state || x.phase || '—'], x.error ? [t('state.error'), x.error] : null]),
        h('details', { class: 'more', open: true }, h('summary', null, t('events.receipt')), jsonBlock(x)));
    }
    const a = ent.item;
    setRightTitle(t(`dip.archive.${ent.k === 'signed' ? 'signed' : ent.k === 'room' ? 'room_archives' : 'meeting_archives'}`));
    const body = (a.document && (a.document.body || a.document.content)) || a.body || a.content || null;
    return h('div', { class: 'stack' },
      ent.k === 'signed' ? h('p', { class: 'notice-line info' }, t('dip.approval_scope')) : null,
      ent.k === 'signed' && v.game_effects_supported === false
        ? h('p', { class: 'notice-line' }, t('dip.game_effect_not_executed')) : null,
      documentEl({
        kind: t(`dip.archive.${ent.k === 'signed' ? 'signed' : ent.k === 'room' ? 'room_archives' : 'meeting_archives'}`),
        title: archiveTitle(a.document || a),
        rows: [
          a.signed_by_country_ids ? [t('draft.signatories'), a.signed_by_country_ids.map(nameOf).join(', ')] : null,
          a.recipient_country_ids && a.recipient_country_ids.length ? [t('dip.to'), a.recipient_country_ids.map(nameOf).join(', ')] : null,
        ],
        body: typeof body === 'string' ? body : '',
        seal: a.signature ? `${t('dip.signature')} ${a.signature}` : a.id ? String(a.id) : null,
      }),
      h('details', { class: 'more' }, h('summary', null, t('dip.full_record')), jsonBlock(a)));
  }

  // ------------------------------------------------------------------ forms
  function openForm(m, f) { mode = m; form = f; sel = null; detailSig = null; roomPanel = null; ctx.sound.play('open'); renderCenter(); renderForm(); }
  function closeForm({ abandon = false } = {}) {
    if (abandon && form && form.intentKey) ledger.abandon(form.intentKey);
    mode = null; form = null; detailSig = null;
    renderRight(true);
  }

  let formContext;
  function formContextSignature(v) {
    const preview = mode === 'compose' && form?.step === 4;
    const recipients = mode === 'meeting' || mode === 'draft' || (mode === 'compose' && form?.step >= 2);
    return JSON.stringify([ctx.i18n.locale, mode, recipients ? others() : null,
      preview ? [v.game_date, v.game_effects_supported, ids()] : null]);
  }

  function currentParticipants(countryIds) {
    const available = new Set(others().map(identity => Number(identity.country_id)));
    available.add(Number(me()?.country_id));
    return [...countryIds].every(id => available.has(Number(id)));
  }

  function staleDocument() { return { ok: false, error: { message: t('dip.document_changed') } }; }

  function renderForm() {
    formContext = formContextSignature(view());
    if (mode === 'compose') renderComposer();
    else if (mode === 'meeting') renderMeetingForm();
    else if (mode === 'draft') renderDraftForm();
    else if (mode === 'revise') renderReviseForm();
    else if (mode === 'political') renderPoliticalForm();
    else if (mode === 'mail_document') {
      const f = form;
      setRightTitle(t('dip.mail_document'));
      mount(right.bodyEl, h('div', { class: 'stack' }, h('p', { class: 'tiny dim' }, t('dip.mail_document_help')),
        field(t('dip.full_record'), h('textarea', { rows: 14, value: f.text, on: { input: e => { f.text = e.target.value; f.confirmed = false; } } })),
        h('button', { class: 'btn', on: { click: () => { const b = buildMailSubmit(f.text, me()); if (b.errors.length) ctx.flash(t(b.errors[0])); else { f.confirmed = true; renderForm(); } } } }, t('dip.compose.step4')),
        f.confirmed ? jsonBlock(buildMailSubmit(f.text, me()).payload.mail) : null,
        actionButton(ctx, { label: t('common.confirm'), kind: 'platform', cls: 'btn primary', run: async () => {
          const built = buildMailSubmit(f.text, me());
          if (!f.confirmed) return { ok: false, error: { message: t('dip.compose.step4') } };
          if (built.errors.length) return { ok: false, error: { message: built.errors.map(e => t(e)).join(' ') } };
          const [payload] = ledger.assign(f.intentKey, [built.payload]);
          const result = await post(payload);
          if (result.ok) { ledger.settle(f.intentKey); closeForm(); }
          return result;
        }, classify: classifyDelivery }),
        h('button', { class: 'btn', on: { click: () => closeForm({ abandon: true }) } }, t('common.cancel'))));
    }
  }

  // ---- note composer: kind → recipients → content → preview & confirm
  function openComposer(init = {}) {
    const v = view();
    const gd = v && v.game_date;
    const nextYear = gd ? addDays(gd, 360) : null;
    const f = {
      step: init.step || 1,
      msgType: init.msgType || 'message',
      visibility: init.visibility || 'private',
      recipients: new Set((init.recipients || []).filter((x) => x !== null && x !== undefined).map(Number)),
      content: '', subject: '', topic: '',
      replyTo: init.replyTo || null,
      proposal: { proposalType: 'non_aggression', terms: [{ key: '', value: '' }], expiresAfter: nextYear },
      response: { decision: 'acknowledge', reason: '', counterTerms: [{ key: '', value: '' }] },
      declaration: { declarationType: 'close_borders', effectiveAt: null, parameters: [], ultimatumId: '' },
      ultimatum: { demands: [''], deadline: nextYear, consequences: [''] },
      confirmFormal: false,
      intentKey: `note:${uuid()}`,
      results: {},
      done: false,
      showErrors: false,
    };
    if (FORMAL_TYPES.includes(f.msgType)) f.visibility = 'private';
    openForm('compose', f);
  }

  function composerBuild() {
    const f = form;
    return buildNotePayloads({
      msgType: f.msgType, visibility: f.visibility, recipients: [...f.recipients], content: f.content,
      replyTo: f.replyTo, subject: f.subject, topic: f.topic,
      proposal: f.proposal, response: f.response, declaration: f.declaration, ultimatum: f.ultimatum,
    });
  }

  const STEP_ERRORS = {
    1: ['dip.err.msg_type'],
    2: ['dip.err.no_recipient', 'dip.err.single_recipient'],
  };
  function stepErrors(step, errors) {
    if (step === 1) return errors.filter((e) => STEP_ERRORS[1].includes(e));
    if (step === 2) return errors.filter((e) => STEP_ERRORS[2].includes(e));
    if (step === 3) return errors.filter((e) => !STEP_ERRORS[1].includes(e) && !STEP_ERRORS[2].includes(e));
    return errors;
  }

  function renderComposer() {
    const f = form;
    setRightTitle(t('dip.compose.title'));
    const built = composerBuild();
    const blocked = () => stepErrors(f.step, composerBuild().errors).length > 0;
    const steps = [1, 2, 3, 4].map((n) => h('button', {
      type: 'button', class: `dip-step${n === f.step ? ' active' : ''}${n < f.step ? ' done' : ''}`, 'data-n': n,
      disabled: n > f.step && stepErrors(f.step, built.errors).length > 0, 'aria-current': n === f.step ? 'step' : null,
      on: { click: () => { if (n < f.step || !blocked()) { f.step = n; f.showErrors = false; renderComposer(); } } },
    }, h('span', { class: 'n' }, String(n)), h('span', null, t(`dip.compose.step${n}`))));
    let body;
    if (f.step === 1) body = composeKind(f);
    else if (f.step === 2) body = composeRecipients(f, built);
    else if (f.step === 3) body = composeContent(f);
    else body = composePreview(f, built);
    const errs = stepErrors(f.step, built.errors);
    const nav = f.done ? null : h('div', { class: 'row dip-nav' },
      h('button', { type: 'button', class: 'btn small ghost', on: { click: () => closeForm({ abandon: true }) } }, t('dip.compose.discard')),
      h('span', { class: 'grow' }),
      f.step > 1 ? h('button', { type: 'button', class: 'btn small', on: { click: () => { f.step -= 1; f.showErrors = false; renderComposer(); } } }, t('common.back')) : null,
      f.step < 4 ? h('button', { type: 'button', class: 'btn small primary', on: { click: () => { if (blocked()) { f.showErrors = true; ctx.sound.play('deny'); renderComposer(); return; } f.step += 1; f.showErrors = false; ctx.sound.play('tap'); renderComposer(); } } }, t('common.next')) : null);
    const errorList = f.showErrors && errs.length ? h('ul', { class: 'dip-errors', role: 'alert' }, errs.map((e) => h('li', null, t(e)))) : null;
    const refreshSteps = () => {
      const hasErrors = blocked();
      steps.forEach((step, i) => { step.disabled = i + 1 > f.step && hasErrors; });
    };
    mount(right.bodyEl, h('div', { class: 'dip-composer', on: { input: refreshSteps, change: refreshSteps } },
      h('nav', { class: 'dip-steps', 'aria-label': t('dip.compose.title') }, steps), body, errorList, nav));
  }

  function composeKind(f) {
    const kinds = [...MSG_TYPES];
    return h('div', { class: 'stack' },
      h('div', { class: 'dip-kinds', role: 'radiogroup', 'aria-label': t('dip.compose.kind') }, kinds.map((k) => h('button', {
        type: 'button', class: 'dip-kind', role: 'radio', 'aria-checked': String(f.msgType === k),
        on: { click: () => { f.msgType = k; if (FORMAL_TYPES.includes(k)) { f.visibility = 'private'; if (f.recipients.size > 1) f.recipients = new Set([...f.recipients].slice(0, 1)); } f.confirmFormal = false; renderComposer(); } },
      }, h('span', { class: 'nm' }, t(`dip.kind.${k}`)), FORMAL_TYPES.includes(k) ? h('span', { class: 'badge-s warn' }, t('dip.formal')) : null, h('span', { class: 'tiny dim' }, t(`dip.kind_desc.${k}`))))),
      field(t('dip.visibility'), seg([['private', t('dip.vis.private')], ['public', t('dip.vis.public')]], f.visibility, (val) => { f.visibility = val; renderComposer(); }, { label: t('dip.visibility') }),
        { help: t(`dip.vis_desc.${f.visibility}`) }),
      f.replyTo ? h('div', { class: 'tiny dim' }, t('dip.compose.replying')) : null);
  }

  function composeRecipients(f, built) {
    const single = SINGLE_RECIPIENT_TYPES.includes(f.msgType);
    const opts = others();
    const list = h('div', { class: 'recip', role: single ? 'radiogroup' : 'group', 'aria-label': t('dip.recipients') }, opts.map((i) => {
      const cid = Number(i.country_id);
      const checked = f.recipients.has(cid);
      return h('label', { class: 'check' },
        h('input', { type: single ? 'radio' : 'checkbox', name: 'dip-recip', checked, on: { change: (e) => { if (single) f.recipients = new Set([cid]); else if (e.target.checked) f.recipients.add(cid); else f.recipients.delete(cid); renderComposer(); } } }),
        emblem(i.display_name, i.country_id), h('span', { class: 'grow' }, i.display_name), h('span', { class: 'ctl' }, t(`dip.control.${i.control}`, { default: i.control })));
    }));
    const n = f.recipients.size;
    const fan = f.visibility === 'private' && n > 1
      ? h('div', { class: 'fanout', role: 'note' }, t('dip.compose.fanout', { n }))
      : f.visibility === 'public' && n ? h('div', { class: 'tiny dim' }, t('dip.compose.public_one')) : null;
    return h('div', { class: 'stack' },
      h('div', { class: 'label' }, single ? t('dip.compose.one_recipient') : t('dip.recipients')),
      opts.length ? list : stateBox('empty', null, t('dip.no_counterparts')),
      fan,
      built.count ? h('div', { class: 'tiny dim' }, ctx.plural('dip.compose.will_send', built.count)) : null);
  }

  function composeContent(f) {
    const v = view();
    const notes = noteViews(v);
    const changed = () => { /* form state mutated in place; preview is built at step 4 */ };
    const parts = [];
    const typeLabel = t(`dip.kind.${f.msgType}`);
    if (f.msgType === 'message') {
      parts.push(field(t('dip.sec.subject'), h('input', { type: 'text', value: f.subject, maxLength: 200, on: { input: (e) => { f.subject = e.target.value; } } })));
      parts.push(field(t('dip.sec.topic'), h('input', { type: 'text', value: f.topic, maxLength: 200, on: { input: (e) => { f.topic = e.target.value; } } }), { help: t('dip.optional') }));
    } else if (f.msgType === 'proposal') {
      parts.push(field(t('dip.sec.proposalType'), selectField(PROPOSAL_TYPES.map((p) => [p, t(`dip.ptype.${p}`)]), f.proposal.proposalType, (val) => { f.proposal.proposalType = val; })));
      parts.push(field(t('dip.sec.terms'), kvRows(t, f.proposal.terms, changed), { help: t('dip.terms_help') }));
      parts.push(field(t('dip.sec.expiresAfter'), gameDatePicker(t, f.proposal.expiresAfter, (d) => { f.proposal.expiresAfter = d; })));
    } else if (f.msgType === 'response') {
      const opts = respondableNotes(notes);
      parts.push(field(t('dip.in_reply_to'), selectField([['', t('dip.choose_note')], ...opts.map((n) => [n.id, `${t(`dip.kind.${n.msgType}`)} · ${n.from.map(nameOf).join(', ')} · ${n.content.slice(0, 48)}`])], f.replyTo || '', (val) => {
        f.replyTo = val || null;
        const n = opts.find((x) => x.id === val);
        const sc = n && countryOf(n.from[0] && n.from[0].mxid);
        if (sc !== null && sc !== undefined) f.recipients = new Set([sc]);
      }), { help: opts.length ? t('dip.reply_help') : t('dip.nothing_to_answer') }));
      parts.push(field(t('dip.sec.decision'), seg(DECISIONS.map((d) => [d, t(`dip.decision.${d}`)]), f.response.decision, (val) => { f.response.decision = val; renderComposer(); })));
      parts.push(field(t('dip.sec.reason'), h('input', { type: 'text', value: f.response.reason, maxLength: 500, on: { input: (e) => { f.response.reason = e.target.value; } } }), { help: t('dip.optional') }));
      if (f.response.decision === 'counter') parts.push(field(t('dip.sec.counterTerms'), kvRows(t, f.response.counterTerms, changed)));
    } else if (f.msgType === 'declaration') {
      parts.push(field(t('dip.sec.declarationType'), selectField(DECLARATION_TYPES.map((d) => [d, t(`dip.dtype.${d}`)]), f.declaration.declarationType, (val) => { f.declaration.declarationType = val; renderComposer(); })));
      parts.push(field(t('dip.sec.effectiveAt'), gameDatePicker(t, f.declaration.effectiveAt, (d) => { f.declaration.effectiveAt = d; }), { help: t('dip.optional') }));
      if (f.declaration.declarationType === 'war') {
        const rec = [...f.recipients][0];
        const target = rec !== undefined ? others().find((i) => Number(i.country_id) === rec) : null;
        const ults = issuedUltimata(notes, target && target.mxid);
        parts.push(field(t('dip.param.ultimatum_id'), ults.length
          ? selectField([['', t('dip.choose_ultimatum')], ...ults.map((u) => [u.id, `${dateText(u.payload.deadline)} · ${(u.payload.demands || []).join('; ').slice(0, 60)}`])], f.declaration.ultimatumId, (val) => { f.declaration.ultimatumId = val; })
          : h('div', { class: 'notice-line' }, t('dip.war_needs_ultimatum')), { help: t('dip.war_goal_note') }));
      }
      parts.push(field(t('dip.sec.parameters'), kvRows(t, f.declaration.parameters, changed), { help: t('dip.optional') }));
    } else if (f.msgType === 'ultimatum') {
      parts.push(field(t('dip.sec.demands'), listRows(t, f.ultimatum.demands, changed, { placeholder: t('dip.demand_ph') })));
      parts.push(field(t('dip.sec.deadline'), gameDatePicker(t, f.ultimatum.deadline, (d) => { f.ultimatum.deadline = d; })));
      parts.push(field(t('dip.sec.consequenceSequence'), listRows(t, f.ultimatum.consequences, changed, { placeholder: t('dip.consequence_ph') })));
    }
    const counter = h('span', { class: 'tiny dim num' }, `${f.content.length} / ${MAX_CONTENT}`);
    const body = h('textarea', { rows: 6, maxLength: MAX_CONTENT, value: f.content, placeholder: t('dip.body_ph'), 'aria-label': t('dip.body'), on: { input: (e) => { f.content = e.target.value; counter.textContent = `${f.content.length} / ${MAX_CONTENT}`; } } });
    return h('div', { class: 'stack' },
      h('div', { class: 'label' }, typeLabel),
      parts,
      field(t('dip.body'), body),
      h('div', { class: 'row' }, h('span', { class: 'grow tiny dim' }, FORMAL_TYPES.includes(f.msgType) ? t('dip.formal_note') : ''), counter));
  }

  function composePreview(f, built) {
    const v = view();
    if (built.errors.length) return h('div', { class: 'stack' }, h('div', { class: 'notice-line alert' }, t('dip.compose.fix_first')), h('ul', { class: 'dip-errors' }, built.errors.map((e) => h('li', null, t(e)))));
    const copyKey = p => f.visibility === 'private' ? String(p.recipients[0]) : 'all';
    const payloads = ledger.assign(f.intentKey, built.payloads, copyKey);
    const docs = previewDocuments(payloads, { identities: ids().map((i) => ({ ...i, country_id: Number(i.country_id) })), me: me(), gameDate: v.game_date ? dateText(v.game_date) : null });
    const formal = FORMAL_TYPES.includes(f.msgType);
    const results = f.results;
    const docEls = docs.map((d, i) => {
      const subKey = f.visibility === 'private' ? String(payloads[i].recipients[0]) : 'all';
      const r = results[subKey];
      const status = r ? (r.ok ? (() => { const c = classifyDelivery(r.data); return tierChip(t, c.tier, c.labelKey); })() : h('span', { class: 'refused tiny' }, `${t('state.refused')}: ${r.error && r.error.message}`)) : null;
      return h('div', { class: 'dip-preview-item' },
        docs.length > 1 ? h('div', { class: 'row' }, h('span', { class: 'label grow' }, t('dip.compose.copy_n', { n: i + 1, total: docs.length })), status) : status,
        documentEl({
          kind: `${t(formal ? 'dip.formal_doc' : 'dip.note_doc')} · ${t(`dip.kind.${d.msgType}`)}`,
          title: f.msgType === 'message' && f.subject ? f.subject : null,
          rows: [
            [t('dip.from'), d.from],
            [t('dip.to'), d.to.join(', ')],
            [t('dip.visibility'), t(`dip.vis.${d.visibility}`)],
            d.replyTo ? [t('dip.in_reply_to'), (() => { const n = noteViews(v).find((x) => x.id === d.replyTo); return n ? `${t(`dip.kind.${n.msgType}`)} · ${n.from.map(nameOf).join(', ')}` : shortId(d.replyTo); })()] : null,
            [t('dip.game_date'), d.gameDate || '—'],
          ],
          body: d.content,
          sections: d.sections.filter((s) => s.key !== 'subject'),
          seal: `${t('dip.delivery_id')} ${d.request_id}`,
        }));
    });
    const done = f.done;
    const confirm = formal && !done ? check(t('dip.compose.confirm_formal'), f.confirmFormal, (val) => { f.confirmFormal = val; renderComposer(); }) : null;
    const sendBtn = done ? null : actionButton(ctx, {
      label: Object.keys(results).length ? t('dip.compose.retry_failed') : (built.count > 1 ? t('dip.compose.send_n', { n: built.count }) : t('dip.compose.send')),
      kind: 'platform', cls: 'btn primary',
      disabled: () => (formal && !f.confirmFormal ? t('dip.compose.confirm_first') : null),
      run: async () => {
        if (form !== f || !currentParticipants(f.recipients)) return staleDocument();
        const latest = composerBuild();
        if (latest.errors.length) return { ok: false, error: { message: latest.errors.map(key => t(key)).join(' ') } };
        const out = { ...f.results };
        let okAll = true;
        let last = null;
        // Already-filed copies are never resent; failed ones retry with the SAME request_id.
        for (const p of ledger.assign(f.intentKey, latest.payloads, copyKey)) {
          const subKey = f.visibility === 'private' ? String(p.recipients[0]) : 'all';
          if (out[subKey] && out[subKey].ok) continue;
          const res = await post(p);
          out[subKey] = res;
          ledger.mark(f.intentKey, subKey, res.ok ? 'sent' : 'failed', res.ok ? res.data : null);
          if (!res.ok) okAll = false; else last = res.data;
        }
        f.results = out;
        if (okAll) { ledger.settle(f.intentKey); f.done = true; }
        setTimeout(() => renderComposer(), 50);
        return okAll ? { ok: true, data: last } : { ok: false, error: { message: t('dip.compose.partial') } };
      },
      classify: classifyDelivery,
    });
    const after = done ? h('div', { class: 'row wrap-row' },
      h('span', { class: 'grow small' }, t('dip.compose.sent_all')),
      h('button', { type: 'button', class: 'btn small', on: { click: () => { closeForm(); tab = 'correspondence'; renderCenter(); } } }, t('common.close')),
      h('button', { type: 'button', class: 'btn small primary', on: { click: () => openComposer() } }, t('dip.compose.another'))) : null;
    return h('div', { class: 'stack' },
      built.fanOut ? h('div', { class: 'fanout', role: 'note' }, t('dip.compose.fanout', { n: built.count })) : null,
      v.game_effects_supported === false && f.msgType !== 'message'
        ? h('div', { class: 'notice-line', role: 'note' }, t(f.msgType === 'declaration' ? 'dip.game_effect_unsupported' : 'dip.game_effect_not_executed'))
        : formal ? h('div', { class: 'notice-line' }, t('dip.compose.formal_warning', { date: v.game_date ? dateText(v.game_date) : t('dip.no_date') })) : null,
      docEls,
      dev() ? h('details', { class: 'more' }, h('summary', null, t('dip.raw_payloads')), jsonBlock(payloads.map(wirePayload))) : null,
      confirm,
      sendBtn ? h('div', { class: 'row' }, sendBtn) : null,
      after);
  }

  // ---- meeting request
  function openMeetingForm(init = {}) {
    openForm('meeting', { recipients: new Set((init.recipients || []).map(Number)), content: '', urgency: 2, intentKey: `meeting:${uuid()}`, showErrors: false, done: null });
  }
  function renderMeetingForm() {
    const f = form;
    setRightTitle(t('dip.request_meeting'));
    const built = buildMeetingRequest({ recipients: [...f.recipients], content: f.content, urgency: f.urgency });
    const list = h('div', { class: 'recip', role: 'group', 'aria-label': t('dip.recipients') }, others().map((i) => {
      const cid = Number(i.country_id);
      return h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: f.recipients.has(cid), on: { change: (e) => { if (e.target.checked) f.recipients.add(cid); else f.recipients.delete(cid); } } }),
        emblem(i.display_name, i.country_id), h('span', { class: 'grow' }, i.display_name), h('span', { class: 'ctl' }, t(`dip.control.${i.control}`, { default: i.control })));
    }));
    const send = actionButton(ctx, {
      label: t('dip.meeting_send'), kind: 'platform', cls: 'btn primary',
      run: async () => {
        if (form !== f || !currentParticipants(f.recipients)) return staleDocument();
        const b = buildMeetingRequest({ recipients: [...f.recipients], content: f.content, urgency: f.urgency });
        if (b.errors.length) { f.showErrors = true; renderMeetingForm(); return { ok: false, error: { message: b.errors.map((e) => t(e)).join(' ') } }; }
        const [p] = ledger.assign(f.intentKey, [b.payload]);
        const res = await post(p);
        if (res.ok) {
          ledger.settle(f.intentKey);
          const mid = res.data && res.data.meeting_session_id;
          setTimeout(() => { mode = null; form = null; tab = 'meetings'; if (mid) sel = { kind: 'meeting', id: mid }; detailSig = null; renderCenter(); renderRight(true); }, 900);
        }
        return res;
      },
      classify: classifyDelivery,
    });
    mount(right.bodyEl, h('div', { class: 'stack' },
      h('p', { class: 'small dim' }, t('dip.meeting_desc_long')),
      field(t('dip.participants'), list, { help: t('dip.meeting_chair_note') }),
      field(t('dip.agenda'), h('textarea', { rows: 4, maxLength: MAX_CONTENT, value: f.content, placeholder: t('dip.agenda_ph'), on: { input: (e) => { f.content = e.target.value; } } })),
      field(t('meeting.urgency_label'), seg([[0, t('meeting.urgency.0')], [1, t('meeting.urgency.1')], [2, t('meeting.urgency.2')]], f.urgency, (val) => { f.urgency = Number(val); renderMeetingForm(); })),
      f.showErrors && built.errors.length ? h('ul', { class: 'dip-errors' }, built.errors.map((e) => h('li', null, t(e)))) : null,
      h('div', { class: 'row dip-nav' }, h('button', { type: 'button', class: 'btn small ghost', on: { click: () => closeForm({ abandon: true }) } }, t('dip.compose.discard')), h('span', { class: 'grow' }), send)));
  }

  // ---- joint document creation (statement, meeting communiqué, ad-hoc communiqué)
  function openDraftForm(init = {}) {
    const my = me();
    const meeting = init.meeting || null;
    const adhocRoom = init.adhocRoom || null;
    let signatories = new Set(my ? [Number(my.country_id)] : []);
    if (meeting) for (const p of meeting.participants || []) { const c = countryOf(p.mxid); if (c !== null) signatories.add(c); }
    if (adhocRoom) for (const mx of adhocRoom.members || []) { const c = countryOf(mx); if (c !== null) signatories.add(c); }
    openForm('draft', {
      kind: adhocRoom ? 'adhoc' : meeting ? 'communique' : 'statement',
      meeting, adhocRoom, title: '', body: '', signatories, intentKey: `draft:${uuid()}`, showErrors: false,
    });
  }
  function draftBuild(f) {
    if (f.kind === 'adhoc') return buildAdHocCommunique({ roomId: f.adhocRoom.room_id, signatories: [...f.signatories], title: f.title, body: f.body });
    return buildDraftCreate({
      publicationType: f.kind === 'communique' ? 'joint_communique' : 'joint_statement',
      title: f.title, body: f.body, signatories: [...f.signatories],
      meetingSessionId: f.meeting ? f.meeting.meeting_session_id : null, roomId: f.meeting ? f.meeting.room_id : null,
    });
  }
  function renderDraftForm() {
    const f = form;
    const my = me();
    setRightTitle(t(f.kind === 'statement' ? 'dip.draft_statement' : 'dip.adhoc_communique'));
    const built = draftBuild(f);
    const fixed = f.kind !== 'statement';
    const sigs = h('div', { class: 'recip' }, [my, ...others()].filter(Boolean).map((i) => {
      const cid = Number(i.country_id);
      const isMe = my && i.mxid === my.mxid;
      const inScope = !fixed || f.signatories.has(cid);
      if (!inScope) return null;
      return h('label', { class: `check${isMe || fixed ? ' disabled' : ''}` },
        h('input', { type: 'checkbox', checked: f.signatories.has(cid), disabled: isMe || fixed, on: { change: (e) => { if (e.target.checked) f.signatories.add(cid); else f.signatories.delete(cid); } } }),
        emblem(i.display_name, i.country_id), h('span', { class: 'grow' }, i.display_name, isMe ? h('span', { class: 'dim tiny' }, ` · ${t('dip.you')}`) : null));
    }));
    const create = actionButton(ctx, {
      label: t('draft.create'), kind: 'platform', cls: 'btn primary',
      run: async () => {
        if (form !== f || !currentParticipants(f.signatories)) return staleDocument();
        const b = draftBuild(f);
        if (b.errors.length) { f.showErrors = true; renderDraftForm(); return { ok: false, error: { message: b.errors.map((e) => t(e)).join(' ') } }; }
        const [p] = ledger.assign(f.intentKey, [b.payload]);
        const res = await post(p);
        if (res.ok) {
          ledger.settle(f.intentKey);
          const did = res.data && res.data.draft_id;
          setTimeout(() => { mode = null; form = null; tab = 'documents'; if (did) sel = { kind: 'draft', id: did }; detailSig = null; renderCenter(); renderRight(true); }, 900);
        }
        return res;
      },
    });
    const context = f.kind === 'communique' ? t('draft.ctx_meeting', { topic: f.meeting.topic || t('dip.meeting_untitled') })
      : f.kind === 'adhoc' ? t('draft.ctx_adhoc') : t('draft.ctx_statement');
    mount(right.bodyEl, h('div', { class: 'stack' },
      h('p', { class: 'small dim' }, context),
      field(t('draft.title'), h('input', { type: 'text', value: f.title, maxLength: 200, on: { input: (e) => { f.title = e.target.value; } } })),
      field(t('draft.body'), h('textarea', { rows: 8, value: f.body, maxLength: MAX_CONTENT, on: { input: (e) => { f.body = e.target.value; } } })),
      field(t('draft.signatories'), sigs, { help: fixed ? t('draft.signatories_fixed') : t('draft.signatories_help') }),
      h('p', { class: 'tiny dim' }, t('draft.flow_note')),
      f.showErrors && built.errors.length ? h('ul', { class: 'dip-errors' }, built.errors.map((e) => h('li', null, t(e)))) : null,
      h('div', { class: 'row dip-nav' }, h('button', { type: 'button', class: 'btn small ghost', on: { click: () => closeForm({ abandon: true }) } }, t('dip.compose.discard')), h('span', { class: 'grow' }), create)));
  }

  function openReviseForm(d) { openForm('revise', { draft: d, title: d.title || '', body: d.body || '' }); }
  function renderReviseForm() {
    const f = form;
    setRightTitle(t('draft.revise'));
    const save = actionButton(ctx, {
      label: t('draft.save_revision', { n: (f.draft.revision || 0) + 1 }), kind: 'platform', cls: 'btn primary',
      run: async () => {
        const latest = view()?.drafts?.find(draft => draft.draft_id === f.draft.draft_id);
        if (form !== f || !latest || latest.revision !== f.draft.revision) return staleDocument();
        const b = buildDraftRevise(latest.draft_id, { title: f.title, body: f.body });
        if (b.errors.length) return { ok: false, error: { message: b.errors.map((e) => t(e)).join(' ') } };
        const res = await post(b.payload);
        if (res.ok) setTimeout(() => { const id = f.draft.draft_id; mode = null; form = null; sel = { kind: 'draft', id }; detailSig = null; renderRight(true); }, 900);
        return res;
      },
    });
    mount(right.bodyEl, h('div', { class: 'stack' },
      h('div', { class: 'notice-line' }, t('draft.revise_warning')),
      field(t('draft.title'), h('input', { type: 'text', value: f.title, maxLength: 200, on: { input: (e) => { f.title = e.target.value; } } })),
      field(t('draft.body'), h('textarea', { rows: 9, value: f.body, maxLength: MAX_CONTENT, on: { input: (e) => { f.body = e.target.value; } } })),
      h('div', { class: 'row dip-nav' }, h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { const id = f.draft.draft_id; mode = null; form = null; sel = { kind: 'draft', id }; renderRight(true); } } }, t('common.cancel')), h('span', { class: 'grow' }), save)));
  }

  // ------------------------------------------------------------------ lifecycle
  const unsubs = [
    store.on('status', () => { if (!el.hidden && managedLocked(store.get('status')?.data?.session)) render(); }),
    store.on('diplomacy', () => { if (!el.hidden) render(); }),
    store.on('overview', () => { if (!el.hidden) { const ov = store.get('overview').data; if (ov && ov.diplomacy && ov.diplomacy.available === false) render(); else if (!grid.hidden) renderLeft(); else render(); } }),
    store.on('link', () => { if (!el.hidden && !mode && !grid.hidden) renderRight(); }),
  ];

  render();
  return {
    el,
    onShow(params) {
      if (params && params[0] && TABS.includes(params[0])) tab = params[0];
      shownCommitment = params?.[0] === 'politics' ? params[1] : null;
      ctx.data.refresh('diplomacy');
      render();
      loadHealth();
    },
    destroy() { unsubs.forEach((u) => u()); },
  };
}

