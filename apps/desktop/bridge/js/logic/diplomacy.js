// Galaxy Meeting form → action payload builders, idempotency ledger and
// document/approval helpers (contract §5.9). DOM-free.

import { parseGameDate } from '../core/gamedate.js';

export const MSG_TYPES = Object.freeze(['message', 'proposal', 'response', 'declaration', 'ultimatum']);
export const FORMAL_TYPES = Object.freeze(['response', 'declaration', 'ultimatum']);
export const SINGLE_RECIPIENT_TYPES = Object.freeze(['response', 'declaration', 'ultimatum']);
export const PROPOSAL_TYPES = Object.freeze(['non_aggression', 'alliance', 'trade', 'ceasefire', 'open_borders', 'custom']);
export const DECISIONS = Object.freeze(['accept', 'reject', 'counter', 'acknowledge']);
export const DECLARATION_TYPES = Object.freeze(['war', 'close_borders', 'open_borders', 'break_relations', 'guarantee', 'neutrality', 'custom']);
export const WAR_GOAL_ID = 'wg_ogas_enforce_demands';
export const MAX_CONTENT = 8000; // ASSUMPTION(Q8): conservative client-side bound; backend validates the real limit

// --- small utilities -------------------------------------------------------
function ids(list) { return [...new Set((list || []).filter(v => v !== null && v !== undefined && v !== '').map(Number).filter((n) => Number.isInteger(n) && n >= 0))]; }
function nonEmpty(s) { return typeof s === 'string' && s.trim().length > 0; }
function dateObj(v) { const p = parseGameDate(v); return p ? { year: p.year, month: p.month, day: p.day } : null; }
function rowsToObject(rows) {
  const out = {};
  for (const r of rows || []) {
    if (!r || !nonEmpty(r.key)) continue;
    out[r.key.trim()] = typeof r.value === 'string' ? r.value.trim() : r.value;
  }
  return out;
}
function cleanList(list) { return (list || []).map((s) => String(s || '').trim()).filter(Boolean); }

export function stableStringify(v) {
  if (v === null || typeof v !== 'object') return JSON.stringify(v);
  if (Array.isArray(v)) return `[${v.map(stableStringify).join(',')}]`;
  return `{${Object.keys(v).sort().filter((k) => v[k] !== undefined).map((k) => `${JSON.stringify(k)}:${stableStringify(v[k])}`).join(',')}}`;
}

export function fingerprint(payload) {
  const { request_id, ...rest } = payload || {};
  const s = stableStringify(rest);
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return h.toString(16).padStart(8, '0');
}

// --- mail_send -------------------------------------------------------------
// form: {msgType, visibility, recipients, content, replyTo, subject, topic,
//        proposal:{proposalType, terms:[{key,value}], expiresAfter},
//        response:{decision, reason, counterTerms:[{key,value}]},
//        declaration:{declarationType, effectiveAt, parameters:[{key,value}], ultimatumId},
//        ultimatum:{demands:[], deadline, consequences:[]}}
// Returns {payloads, errors, fanOut} — payloads have no request_id yet (see assignRequestIds).
export function buildNotePayloads(form) {
  const errors = [];
  const f = form || {};
  const msgType = f.msgType;
  const visibility = f.visibility === 'public' ? 'public' : 'private';
  const recipients = ids(f.recipients);
  const content = String(f.content || '').trim();

  if (!MSG_TYPES.includes(msgType)) errors.push('dip.err.msg_type');
  if (!recipients.length) errors.push('dip.err.no_recipient');
  if (!content) errors.push('dip.err.no_content');
  if (content.length > MAX_CONTENT) errors.push('dip.err.content_long');
  if (SINGLE_RECIPIENT_TYPES.includes(msgType) && recipients.length > 1) errors.push('dip.err.single_recipient');

  let payload = {};
  let replyTo = f.replyTo || null;
  switch (msgType) {
    case 'message': {
      payload = {};
      if (nonEmpty(f.subject)) payload.subject = f.subject.trim();
      if (nonEmpty(f.topic)) payload.topic = f.topic.trim();
      break;
    }
    case 'proposal': {
      const p = f.proposal || {};
      if (!PROPOSAL_TYPES.includes(p.proposalType)) errors.push('dip.err.proposal_type');
      const exp = dateObj(p.expiresAfter);
      if (!exp) errors.push('dip.err.expires');
      payload = { proposalType: p.proposalType, terms: rowsToObject(p.terms), expiresAfter: exp };
      break;
    }
    case 'response': {
      const r = f.response || {};
      if (!DECISIONS.includes(r.decision)) errors.push('dip.err.decision');
      if (!replyTo) errors.push('dip.err.reply_to');
      payload = { decision: r.decision };
      if (nonEmpty(r.reason)) payload.reason = r.reason.trim();
      if (r.decision === 'counter') {
        const ct = rowsToObject(r.counterTerms);
        if (!Object.keys(ct).length) errors.push('dip.err.counter_terms');
        payload.counterTerms = ct;
      }
      break;
    }
    case 'declaration': {
      const d = f.declaration || {};
      if (!DECLARATION_TYPES.includes(d.declarationType)) errors.push('dip.err.declaration_type');
      const parameters = rowsToObject(d.parameters);
      if (d.declarationType === 'war') {
        // ASSUMPTION(Q9): war_goal_id travels inside `parameters` together with ultimatum_id.
        if (!nonEmpty(d.ultimatumId)) errors.push('dip.err.war_ultimatum');
        else parameters.ultimatum_id = d.ultimatumId.trim();
        parameters.war_goal_id = WAR_GOAL_ID;
      }
      payload = { declarationType: d.declarationType, parameters };
      const eff = d.effectiveAt ? dateObj(d.effectiveAt) : null;
      if (d.effectiveAt && !eff) errors.push('dip.err.effective_at');
      if (eff) payload.effectiveAt = eff;
      break;
    }
    case 'ultimatum': {
      const u = f.ultimatum || {};
      const demands = cleanList(u.demands);
      const consequences = cleanList(u.consequences);
      const deadline = dateObj(u.deadline);
      if (!demands.length) errors.push('dip.err.demands');
      if (!deadline) errors.push('dip.err.deadline');
      if (!consequences.length) errors.push('dip.err.consequences');
      payload = { demands, deadline, consequenceSequence: consequences };
      break;
    }
    default: break;
  }

  const base = { action: 'mail_send', msg_type: msgType, visibility, content, payload };
  if (replyTo) base.reply_to = replyTo;
  let payloads;
  // Private notes are bilateral: one separate private note per recipient.
  if (visibility === 'private') payloads = recipients.map((r) => ({ ...base, recipients: [r] }));
  else payloads = recipients.length ? [{ ...base, recipients }] : [];
  return { payloads, errors: [...new Set(errors)], fanOut: visibility === 'private' && recipients.length > 1, count: payloads.length };
}

// --- other actions ---------------------------------------------------------
export function buildMeetingRequest({ recipients, content, urgency = 2 }) {
  const errors = [];
  const r = ids(recipients);
  if (!r.length) errors.push('dip.err.no_recipient');
  if (!nonEmpty(content)) errors.push('dip.err.no_agenda');
  const u = Number(urgency);
  if (![0, 1, 2].includes(u)) errors.push('dip.err.urgency');
  return { payload: { action: 'meeting_request', recipients: r, content: String(content || '').trim(), urgency: u }, errors };
}

export function buildInviteResponse(meetingId, accept) {
  return { payload: { action: 'meeting_invite_response', meeting_session_id: meetingId, accept: !!accept }, errors: meetingId ? [] : ['dip.err.meeting'] };
}

export function buildSendText(roomId, content) {
  const errors = [];
  if (!roomId) errors.push('dip.err.room');
  if (!nonEmpty(content)) errors.push('dip.err.no_content');
  return { payload: { action: 'send_text', room_id: roomId, content: String(content || '').trim() }, errors };
}

export function buildSpeechLimit(meetingId, limit) {
  const n = Number(limit);
  const errors = Number.isInteger(n) && n >= 0 ? [] : ['dip.err.limit'];
  return { payload: { action: 'meeting_speech_limit', meeting_session_id: meetingId, limit: n }, errors };
}

export function buildDraftCreate({ publicationType, title, body, signatories, meetingSessionId, roomId }) {
  const errors = [];
  const sig = ids(signatories);
  if (!['joint_statement', 'joint_communique'].includes(publicationType)) errors.push('dip.err.publication_type');
  if (!nonEmpty(title)) errors.push('dip.err.title');
  if (!nonEmpty(body)) errors.push('dip.err.body');
  if (publicationType === 'joint_communique' && !meetingSessionId) errors.push('dip.err.communique_meeting');
  if (sig.length < 2) errors.push('dip.err.signatories');
  const payload = { action: 'joint_draft_create', publication_type: publicationType, title: String(title || '').trim(), body: String(body || '').trim(), signatories: sig };
  if (meetingSessionId) payload.meeting_session_id = meetingSessionId;
  if (roomId) payload.room_id = roomId;
  return { payload, errors };
}

export function buildAdHocCommunique({ roomId, signatories, title, body }) {
  const errors = [];
  const sig = ids(signatories);
  if (!roomId) errors.push('dip.err.room');
  if (sig.length !== 2) errors.push('dip.err.adhoc_two');
  if (!nonEmpty(title)) errors.push('dip.err.title');
  if (!nonEmpty(body)) errors.push('dip.err.body');
  return { payload: { action: 'ad_hoc_communique', room_id: roomId, signatories: sig, title: String(title || '').trim(), body: String(body || '').trim() }, errors };
}

export function buildDraftRevise(draftId, { title, body }) {
  const errors = [];
  if (!draftId) errors.push('dip.err.draft');
  if (!nonEmpty(title)) errors.push('dip.err.title');
  if (!nonEmpty(body)) errors.push('dip.err.body');
  return { payload: { action: 'joint_draft_revise', draft_id: draftId, title: String(title || '').trim(), body: String(body || '').trim() }, errors };
}

export function buildDraftApprove(draft) {
  const errors = [];
  if (!draft || !draft.draft_id) errors.push('dip.err.draft');
  if (!draft || draft.revision === undefined || draft.revision === null) errors.push('dip.err.revision');
  if (!draft || !draft.document_hash) errors.push('dip.err.hash');
  return { payload: { action: 'joint_draft_approve', draft_id: draft && draft.draft_id, revision: draft && draft.revision, document_hash: draft && draft.document_hash }, errors };
}

export const buildDraftReject = (draftId) => ({ payload: { action: 'joint_draft_reject', draft_id: draftId }, errors: draftId ? [] : ['dip.err.draft'] });
export const buildDraftCancel = (draftId) => ({ payload: { action: 'joint_draft_cancel', draft_id: draftId }, errors: draftId ? [] : ['dip.err.draft'] });

export function buildDraftPublish(draft) {
  const st = draftApprovalState(draft);
  const errors = [];
  if (!draft || !draft.draft_id) errors.push('dip.err.draft');
  else if (!st.allApproved) errors.push('dip.err.not_all_approved');
  return { payload: { action: 'joint_draft_publish', draft_id: draft && draft.draft_id }, errors };
}

export function buildMeetingComplete(meeting, drafts) {
  const errors = [];
  if (!meeting || !meeting.meeting_session_id) errors.push('dip.err.meeting');
  const open = (drafts || []).filter((d) => d.meeting_session_id === (meeting && meeting.meeting_session_id) && !['published', 'cancelled'].includes(d.status));
  if (open.length) errors.push('dip.err.open_drafts');
  return { payload: { action: 'meeting_complete', meeting_session_id: meeting && meeting.meeting_session_id }, errors, openDrafts: open };
}

export const buildMailRetry = (mailId) => ({ payload: { action: 'mail_retry', mail_id: mailId }, errors: mailId ? [] : ['dip.err.mail'] });
export const buildMeetingRefresh = (meetingId) => ({ payload: { action: 'meeting_refresh', meeting_session_id: meetingId }, errors: meetingId ? [] : ['dip.err.meeting'] });

export function buildMailSubmit(text, me) {
  let mail;
  try { mail = JSON.parse(text); } catch { return { payload: null, errors: ['dip.err.mail_document'] }; }
  const senders = mail && Array.isArray(mail.fromPoliticalEntityRef) ? mail.fromPoliticalEntityRef : [];
  // The backend still validates the full discriminated Note and persistent identity.
  const errors = !mail?.id || senders.length !== 1 || senders[0].mxid !== me?.mxid ? ['dip.err.mail_document'] : [];
  return { payload: { action: 'mail_submit', mail }, errors };
}

// --- idempotency ledger ----------------------------------------------------
// Persists request_ids per intent until the player confirms (settle) or abandons.
// storage: {getItem, setItem, removeItem} (localStorage-compatible) or null (memory only).
export function createIntentLedger(storage, { key = 'ogas.bridge.diplomacy.intents', uuid = defaultUuid, now = () => Date.now() } = {}) {
  let data = {};
  try { data = JSON.parse((storage && storage.getItem(key)) || '{}') || {}; } catch { data = {}; }
  const save = () => { try { if (storage) storage.setItem(key, JSON.stringify(data)); } catch { /* storage full or blocked: memory only */ } };

  return {
    // Give each payload a request_id. subKey distinguishes fan-out items (e.g. recipient id).
    // The same intent + subKey + unchanged payload reuses the same id (safe retry).
    assign(intentKey, payloads, subKeyFn = (p, i) => String(i)) {
      const entry = data[intentKey] || { createdAt: now(), items: {} };
      const out = payloads.map((p, i) => {
        const sk = subKeyFn(p, i);
        const fp = fingerprint(p);
        let item = entry.items[sk];
        if (!item || item.fingerprint !== fp) item = { request_id: uuid(), fingerprint: fp, status: 'pending', result: null };
        entry.items[sk] = item;
        return { ...p, request_id: item.request_id };
      });
      data[intentKey] = entry;
      save();
      return out;
    },
    mark(intentKey, subKey, status, result = null) {
      const e = data[intentKey];
      if (!e || !e.items[subKey]) return;
      e.items[subKey] = { ...e.items[subKey], status, result };
      save();
    },
    get(intentKey) { return data[intentKey] || null; },
    // Items still needing a (re)send: pending or failed. Sent ones are not resent.
    outstanding(intentKey) {
      const e = data[intentKey];
      if (!e) return [];
      return Object.entries(e.items).filter(([, v]) => v.status !== 'sent').map(([k]) => k);
    },
    settle(intentKey) { delete data[intentKey]; save(); },
    abandon(intentKey) { delete data[intentKey]; save(); },
    keys: () => Object.keys(data),
  };
}

function defaultUuid() {
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function') return globalThis.crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

// --- documents, meetings, identities ---------------------------------------
export function refMxid(ref) {
  if (!ref) return null;
  if (typeof ref === 'string') return ref;
  return ref.mxid || null;
}

// Signatory approval matrix. A stale approval (hash ≠ current) counts as pending.
export function draftApprovalState(draft) {
  if (!draft) return { rows: [], allApproved: false, anyRejected: false };
  const approvals = draft.approvals || {};
  const rejections = new Set((draft.rejections || []).map(String));
  const rows = (draft.signatories || []).map((s) => {
    const mx = refMxid(s) || (s && s.country_id !== undefined ? `country:${s.country_id}` : String(s));
    const approvedHash = approvals[mx];
    let state = 'pending';
    if (rejections.has(mx)) state = 'rejected';
    else if (approvedHash && approvedHash === draft.document_hash) state = 'approved';
    else if (approvedHash) state = 'stale';
    return { mxid: mx, name: (s && s.name) || mx, state };
  });
  return {
    rows,
    allApproved: rows.length > 0 && rows.every((r) => r.state === 'approved'),
    anyRejected: rows.some((r) => r.state === 'rejected'),
  };
}

// Which draft actions the local player could take (backend still enforces).
export function draftActions(draft, me) {
  const none = { approve: false, reject: false, revise: false, cancel: false, publish: false, signatory: false };
  if (!draft || !me) return none;
  const mine = (draft.signatories || []).some((s) => refMxid(s) === me.mxid);
  const st = draftApprovalState(draft);
  const myRow = st.rows.find((r) => r.mxid === me.mxid);
  const open = draft.status === 'draft' || draft.status === 'approved';
  return {
    signatory: mine,
    approve: mine && open && (!myRow || myRow.state !== 'approved') && !st.anyRejected,
    reject: mine && open && (!myRow || myRow.state !== 'rejected'),
    revise: mine && open,
    cancel: mine && open,
    publish: mine && open && st.allApproved,
  };
}

export function meetingRole(meeting, me) {
  if (!meeting || !me) return { participant: false, chairman: false, invited: false, joined: false };
  const participant = (meeting.participants || []).some((p) => refMxid(p) === me.mxid);
  const chairman = meeting.chairman_mxid === me.mxid;
  const approved = (meeting.invitation_approvals || []).includes(me.mxid);
  const invited = participant && !chairman && !approved && ['requested', 'scheduled'].includes(meeting.meeting_status);
  return { participant, chairman, invited, joined: (meeting.joined_mxids || []).includes(me.mxid), approved };
}

export function canCompleteMeeting(meeting, me) {
  const r = meetingRole(meeting, me);
  if (!['accepted', 'convening', 'active', 'closing'].includes(meeting && meeting.meeting_status)) return false;
  return meeting.mode === 'formal' ? r.chairman : r.participant;
}

export const DELIVERY = Object.freeze({
  pending: { tier: 'submitted', labelKey: 'delivery.pending' },
  sending: { tier: 'submitted', labelKey: 'delivery.sending' },
  sent: { tier: 'verified', labelKey: 'delivery.sent' },
  local: { tier: 'recorded', labelKey: 'delivery.local' },
  failed: { tier: 'failed', labelKey: 'delivery.failed' },
  uncertain: { tier: 'uncertain', labelKey: 'delivery.uncertain' },
});
export function deliveryInfo(status) { return DELIVERY[status] || { tier: 'unknown', labelKey: 'delivery.unknown' }; }

// Preview model of exactly what will be sent (one per payload).
export function previewDocuments(payloads, { identities = [], me = null, gameDate = null } = {}) {
  const byId = new Map(identities.map((i) => [Number(i.country_id), i]));
  return payloads.map((p) => {
    const to = (p.recipients || []).map((id) => (byId.get(Number(id)) || { country_id: id, display_name: `#${id}` }));
    const sections = [];
    const pl = p.payload || {};
    if (p.msg_type === 'message') {
      if (pl.subject) sections.push({ key: 'subject', value: pl.subject });
      if (pl.topic) sections.push({ key: 'topic', value: pl.topic });
    } else if (p.msg_type === 'proposal') {
      sections.push({ key: 'proposalType', value: pl.proposalType });
      sections.push({ key: 'terms', entries: Object.entries(pl.terms || {}) });
      sections.push({ key: 'expiresAfter', date: pl.expiresAfter });
    } else if (p.msg_type === 'response') {
      sections.push({ key: 'decision', value: pl.decision });
      if (pl.reason) sections.push({ key: 'reason', value: pl.reason });
      if (pl.counterTerms) sections.push({ key: 'counterTerms', entries: Object.entries(pl.counterTerms) });
    } else if (p.msg_type === 'declaration') {
      sections.push({ key: 'declarationType', value: pl.declarationType });
      if (pl.effectiveAt) sections.push({ key: 'effectiveAt', date: pl.effectiveAt });
      sections.push({ key: 'parameters', entries: Object.entries(pl.parameters || {}) });
    } else if (p.msg_type === 'ultimatum') {
      sections.push({ key: 'demands', list: pl.demands || [] });
      sections.push({ key: 'deadline', date: pl.deadline });
      sections.push({ key: 'consequenceSequence', list: pl.consequenceSequence || [] });
    }
    return {
      request_id: p.request_id || null,
      msgType: p.msg_type,
      formal: FORMAL_TYPES.includes(p.msg_type),
      visibility: p.visibility,
      from: me ? (me.display_name || `#${me.country_id}`) : null,
      to: to.map((i) => i.display_name || `#${i.country_id}`),
      replyTo: p.reply_to || null,
      gameDate,
      content: p.content,
      sections,
    };
  });
}

export function counterparts(identities, me) {
  return (identities || []).filter((i) => !me || Number(i.country_id) !== Number(me.country_id));
}

// Notes involving an identity (by mxid) for filtering correspondence.
export function noteInvolves(note, mxid) {
  const m = note && note.mail;
  if (!m || !mxid) return false;
  return [...(m.fromPoliticalEntityRef || []), ...(m.toPoliticalEntityRef || [])].some((r) => refMxid(r) === mxid);
}

// ===========================================================================
// View helpers for the Diplomacy workspace (DOM-free, additive).

// The Galaxy Meeting service keys identities by STRING country ids ("3"); the
// form builders above work with numbers. Normalize at the wire boundary.
export function wirePayload(payload) {
  const out = { ...(payload || {}) };
  for (const k of ['recipients', 'signatories', 'counterparty_ids']) {
    if (Array.isArray(out[k])) out[k] = out[k].map((v) => String(v));
  }
  return out;
}

export function identityByMxid(identities, mxid) {
  return (identities || []).find((i) => i.mxid === mxid) || null;
}

export function identityName(identities, ref) {
  if (ref === null || ref === undefined) return '—';
  if (typeof ref === 'object') {
    const byMx = ref.mxid ? identityByMxid(identities, ref.mxid) : null;
    return (byMx && byMx.display_name) || ref.name || ref.display_name || ref.mxid || '—';
  }
  const s = String(ref);
  const hit = (identities || []).find((i) => i.mxid === s || String(i.country_id) === s);
  return hit ? (hit.display_name || s) : s;
}

function refs(v) { return Array.isArray(v) ? v : v ? [v] : []; }

// A visible note with derived, presentation-ready fields. Newest first.
export function noteViews(view) {
  const me = view && view.country;
  const seen = new Set();
  const out = [];
  for (const n of ((view && view.notes) || [])) {
    const m = n && n.mail;
    if (!m || seen.has(String(m.id))) continue;
    seen.add(String(m.id));
    const from = refs(m.fromPoliticalEntityRef);
    const to = refs(m.toPoliticalEntityRef);
    const fromMe = !!(me && from.some((r) => r.mxid === me.mxid));
    const toMe = !!(me && to.some((r) => r.mxid === me.mxid));
    out.push({
      id: String(m.id),
      mail: m,
      mailType: m.mailType || 'Diplomatic_note',
      msgType: m.mailType === 'meeting_request' ? 'meeting_request' : (m.msgType || 'message'),
      formal: FORMAL_TYPES.includes(m.msgType),
      visibility: m.visibility || (m.mailType === 'meeting_request' ? 'public' : 'private'),
      from, to, fromMe, toMe,
      counterparts: [...from, ...to].map((r) => r.mxid).filter((x) => !me || x !== me.mxid),
      content: m.content || '',
      replyTo: m.replyTo || null,
      payload: m.payload || {},
      status: n.status || null,
      eventId: n.event_id || null,
      delivery: deliveryInfo(n.status),
      room: (m.selectedRoom && m.selectedRoom.room) || null,
    });
  }
  return out.reverse();
}

// Notes the player could answer formally (received proposals / ultimata / declarations / messages).
export function respondableNotes(notes) {
  return (notes || []).filter((n) => n.toMe && !n.fromMe && n.mailType === 'Diplomatic_note' && ['proposal', 'ultimatum', 'declaration', 'message'].includes(n.msgType) && [null, 'sent', 'local'].includes(n.status));
}

// Ultimata the player has issued (a war declaration must cite one), optionally to one recipient.
export function issuedUltimata(notes, recipientMxid = null) {
  return (notes || []).filter((n) => n.fromMe && n.msgType === 'ultimatum' && ['sent', 'local'].includes(n.status) && (!recipientMxid || n.to.some((r) => r.mxid === recipientMxid)));
}

export function roomMessages(view, roomId) {
  // The political context is permission-filtered by the service and carries
  // persistent sequence numbers. Never merge an unscoped history into it.
  return (view?.political_context?.messages || []).filter((m) => m.room_id === roomId)
    .slice().sort((a, b) => a.seq - b.seq);
}

// Human label of a room: the Galaxy Hall lobby, a bilateral channel or a meeting room.
export function roomInfo(view, room) {
  const me = view && view.country;
  const ids = (view && view.identities) || [];
  const meeting = ((view && view.meetings) || []).find((m) => m.room_id === room.room_id) || null;
  const others = (room.members || []).filter((mx) => !me || mx !== me.mxid).map((mx) => identityName(ids, mx));
  let kind = room.kind || (meeting ? 'meeting' : 'private');
  if (meeting && kind !== 'lobby') kind = meeting.mode === 'ad_hoc' ? 'ad_hoc' : 'meeting';
  return {
    room_id: room.room_id, kind, meeting, others,
    name: room.name || null,
    closed: !!(room.dissolved || room.closing),
    canAdHoc: room.kind === 'private' && (room.members || []).length === 2 && !room.dissolved,
  };
}

// What needs the player's answer: invitations, signatures, deliveries.
export function diplomacyAttention(view) {
  const me = view && view.country && view.country.mxid;
  const invitations = ((view && view.meetings) || []).filter((m) => meetingRole(m, view.country).invited && !(m.invitation_approvals || []).includes(me));
  const toSign = ((view && view.drafts) || []).filter((d) => ['draft', 'approved'].includes(d.status) && draftActions(d, view.country).approve);
  const delivery = noteViews(view).filter((n) => n.fromMe && ['uncertain', 'failed'].includes(n.status));
  return { invitations, toSign, delivery, total: invitations.length + toSign.length + delivery.length };
}

// Classify a successful diplomacy action response for compact feedback.
// sent → delivered through the session transport; local → filed locally only.
export function classifyDelivery(result) {
  const st = result && result.status;
  if (st === 'sent') return { tier: 'verified', labelKey: 'delivery.sent' };
  if (st === 'local') return { tier: 'recorded', labelKey: 'delivery.local' };
  if (st === 'uncertain') return { tier: 'uncertain', labelKey: 'delivery.uncertain' };
  if (st === 'failed') return { tier: 'failed', labelKey: 'delivery.failed' };
  if (st === 'pending' || st === 'sending') return { tier: 'submitted', labelKey: `delivery.${st}` };
  return { tier: 'recorded', labelKey: 'tier.recorded' };
}

export const MEETING_OPEN = Object.freeze(['requested', 'scheduled', 'accepted', 'convening', 'active', 'closing']);
export const MEETING_DONE = Object.freeze(['completed', 'rejected', 'cancelled']);

export function relationWith(view, countryId) {
  const id = String(countryId);
  return ((view && view.relations) || []).filter((r) => String(r.to_country_id) === id || String(r.from_country_id) === id);
}

export function commitmentsWith(view, countryId) {
  const id = String(countryId);
  return ((view && view.commitments) || []).filter((c) => String(c.country_id) === id || (c.counterparty_ids || []).map(String).includes(id));
}

export const COMMITMENT_STATES = Object.freeze(['active', 'fulfilled', 'broken', 'cancelled']);
export const RELATION_STATES = Object.freeze(['hostile', 'neutral', 'friendly', 'allied']);

export function buildPoliticalRecord(action, form) {
  const errors = [];
  const source = { kind: String(form.sourceKind || '').trim(), reference: String(form.sourceReference || '').trim() };
  if (form.sourceDetail) source.detail = form.sourceDetail;
  if (!source.kind || !source.reference || source.kind === 'casual_chat') errors.push('dip.err.evidence');
  let payload;
  if (action === 'commitment_record') {
    const parties = cleanList(form.counterpartyIds);
    if (!parties.length || !nonEmpty(form.text)) errors.push('dip.err.political_state');
    const due = form.due ? dateObj(form.due) : null;
    if (form.due && !due) errors.push('dip.err.political_state');
    payload = { action, counterparty_ids: parties, text: String(form.text || '').trim(), due_game_date: due, provenance: source };
  } else if (action === 'commitment_update') {
    if (!form.commitmentId || !COMMITMENT_STATES.includes(form.state)) errors.push('dip.err.political_state');
    payload = { action, commitment_id: form.commitmentId, state: form.state, evidence: source };
  } else if (action === 'relation_set') {
    const score = Number(form.score);
    if (!form.toCountryId || !RELATION_STATES.includes(form.state) || form.score === '' || !Number.isInteger(score) || score < -100 || score > 100) errors.push('dip.err.political_state');
    payload = { action, to_country_id: String(form.toCountryId), state: form.state, score, provenance: source };
  } else throw new Error(`Unsupported political record action: ${action}`);
  return { payload, errors };
}
