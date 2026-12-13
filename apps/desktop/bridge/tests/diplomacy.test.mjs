import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildNotePayloads, createIntentLedger, buildDraftCreate, buildAdHocCommunique, buildDraftApprove, buildDraftPublish,
  draftApprovalState, draftActions, buildMeetingComplete, meetingRole, buildMeetingRequest, previewDocuments, fingerprint, WAR_GOAL_ID,
} from '../js/logic/diplomacy.js';

const memStorage = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k), m }; };

test('private multirecipient note fans out into one bilateral note per recipient', () => {
  const r = buildNotePayloads({ msgType: 'message', visibility: 'private', recipients: [4, 7, 4], content: 'Greetings', subject: 'Hello' });
  assert.deepEqual(r.errors, []);
  assert.equal(r.fanOut, true);
  assert.equal(r.payloads.length, 2);
  assert.deepEqual(r.payloads.map((p) => p.recipients), [[4], [7]]);
  for (const p of r.payloads) {
    assert.equal(p.action, 'mail_send');
    assert.equal(p.visibility, 'private');
    assert.deepEqual(p.payload, { subject: 'Hello' });
  }
});

test('public note keeps all recipients in one note', () => {
  const r = buildNotePayloads({ msgType: 'message', visibility: 'public', recipients: [4, 7], content: 'To all' });
  assert.equal(r.payloads.length, 1);
  assert.deepEqual(r.payloads[0].recipients, [4, 7]);
  assert.equal(r.fanOut, false);
});

test('formal types require exactly one recipient', () => {
  const r = buildNotePayloads({ msgType: 'ultimatum', visibility: 'private', recipients: [4, 7], content: 'x', ultimatum: { demands: ['a'], deadline: '2240.01.01', consequences: ['war'] } });
  assert.ok(r.errors.includes('dip.err.single_recipient'));
});

test('proposal form → payload with terms rows and GameDate expiry', () => {
  const r = buildNotePayloads({ msgType: 'proposal', visibility: 'private', recipients: [4], content: 'Pact', proposal: { proposalType: 'trade', terms: [{ key: 'energy', value: '20' }, { key: '', value: 'x' }], expiresAfter: '2235.03.01' } });
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.payloads[0].payload, { proposalType: 'trade', terms: { energy: '20' }, expiresAfter: { year: 2235, month: 3, day: 1 } });
});

test('response requires reply_to and decision; counter requires terms', () => {
  assert.ok(buildNotePayloads({ msgType: 'response', recipients: [4], content: 'x', response: { decision: 'accept' } }).errors.includes('dip.err.reply_to'));
  const c = buildNotePayloads({ msgType: 'response', recipients: [4], content: 'x', replyTo: 'u1', response: { decision: 'counter', counterTerms: [] } });
  assert.ok(c.errors.includes('dip.err.counter_terms'));
  const ok = buildNotePayloads({ msgType: 'response', recipients: [4], content: 'x', replyTo: 'u1', response: { decision: 'accept', reason: 'fair' } });
  assert.deepEqual(ok.errors, []);
  assert.equal(ok.payloads[0].reply_to, 'u1');
});

test('war declaration cites the ultimatum and the enforce-demands war goal', () => {
  const bad = buildNotePayloads({ msgType: 'declaration', recipients: [4], content: 'War', declaration: { declarationType: 'war' } });
  assert.ok(bad.errors.includes('dip.err.war_ultimatum'));
  const ok = buildNotePayloads({ msgType: 'declaration', recipients: [4], content: 'War', declaration: { declarationType: 'war', ultimatumId: 'ult-1', effectiveAt: '2236.01.01' } });
  assert.deepEqual(ok.errors, []);
  assert.equal(ok.payloads[0].payload.parameters.ultimatum_id, 'ult-1');
  assert.equal(ok.payloads[0].payload.parameters.war_goal_id, WAR_GOAL_ID);
  assert.deepEqual(ok.payloads[0].payload.effectiveAt, { year: 2236, month: 1, day: 1 });
});

test('request_id idempotency: same intent reuses ids, changed content gets new ids, settle forgets', () => {
  const storage = memStorage();
  let n = 0;
  const uuid = () => `id-${++n}`;
  const ledger = createIntentLedger(storage, { uuid });
  const { payloads } = buildNotePayloads({ msgType: 'message', visibility: 'private', recipients: [4, 7], content: 'Hi' });
  const sub = (p) => String(p.recipients[0]);
  const a = ledger.assign('intent-1', payloads, sub);
  assert.deepEqual(a.map((p) => p.request_id), ['id-1', 'id-2']);
  // reload ledger from storage (app restart) and retry the same intent
  const ledger2 = createIntentLedger(storage, { uuid });
  const b = ledger2.assign('intent-1', payloads, sub);
  assert.deepEqual(b.map((p) => p.request_id), ['id-1', 'id-2']);
  ledger2.mark('intent-1', '4', 'sent');
  assert.deepEqual(ledger2.outstanding('intent-1'), ['7']);
  const changed = buildNotePayloads({ msgType: 'message', visibility: 'private', recipients: [4, 7], content: 'Hi, edited' }).payloads;
  const c = ledger2.assign('intent-1', changed, sub);
  assert.notEqual(c[0].request_id, 'id-1');
  ledger2.settle('intent-1');
  assert.equal(ledger2.get('intent-1'), null);
  assert.equal(fingerprint({ a: 1, request_id: 'x' }), fingerprint({ request_id: 'y', a: 1 }));
});

test('joint drafts: communiqué needs a meeting; statements need ≥2 signatories; ad hoc exactly 2', () => {
  assert.ok(buildDraftCreate({ publicationType: 'joint_communique', title: 't', body: 'b', signatories: [1, 2] }).errors.includes('dip.err.communique_meeting'));
  assert.ok(buildDraftCreate({ publicationType: 'joint_statement', title: 't', body: 'b', signatories: [1] }).errors.includes('dip.err.signatories'));
  assert.deepEqual(buildDraftCreate({ publicationType: 'joint_statement', title: 't', body: 'b', signatories: [1, 2] }).errors, []);
  assert.ok(buildAdHocCommunique({ roomId: 'r', signatories: [1, 2, 3], title: 't', body: 'b' }).errors.includes('dip.err.adhoc_two'));
});

test('signatory approvals: stale approvals do not count; publish needs all current approvals', () => {
  const draft = {
    draft_id: 'd1', revision: 2, document_hash: 'h2', status: 'draft',
    signatories: [{ mxid: '@a' }, { mxid: '@b' }], approvals: { '@a': 'h2', '@b': 'h1' }, rejections: [],
  };
  const st = draftApprovalState(draft);
  assert.deepEqual(st.rows.map((r) => r.state), ['approved', 'stale']);
  assert.equal(st.allApproved, false);
  assert.ok(buildDraftPublish(draft).errors.includes('dip.err.not_all_approved'));
  assert.deepEqual(buildDraftApprove(draft).payload, { action: 'joint_draft_approve', draft_id: 'd1', revision: 2, document_hash: 'h2' });
  const acts = draftActions(draft, { mxid: '@b' });
  assert.equal(acts.approve, true);
  assert.equal(acts.publish, false);
  assert.equal(draftActions(draft, { mxid: '@z' }).signatory, false);
  draft.approvals['@b'] = 'h2';
  assert.equal(draftApprovalState(draft).allApproved, true);
  assert.deepEqual(buildDraftPublish(draft).errors, []);
});

test('meeting roles and completion rules', () => {
  const m = { meeting_session_id: 'm1', mode: 'formal', meeting_status: 'requested', participants: [{ mxid: '@a' }, { mxid: '@b' }], chairman_mxid: '@a', invitation_approvals: [] };
  assert.equal(meetingRole(m, { mxid: '@b' }).invited, true);
  assert.equal(meetingRole(m, { mxid: '@a' }).invited, false);
  const drafts = [{ meeting_session_id: 'm1', status: 'draft' }, { meeting_session_id: 'm1', status: 'published' }];
  const r = buildMeetingComplete(m, drafts);
  assert.ok(r.errors.includes('dip.err.open_drafts'));
  assert.equal(r.openDrafts.length, 1);
  assert.deepEqual(buildMeetingRequest({ recipients: [4], content: 'Border', urgency: 0 }).payload, { action: 'meeting_request', recipients: [4], content: 'Border', urgency: 0 });
});

test('preview mirrors exactly the payloads that will be sent', () => {
  const { payloads } = buildNotePayloads({ msgType: 'ultimatum', visibility: 'private', recipients: [4], content: 'Withdraw', ultimatum: { demands: ['Leave Sol'], deadline: '2240.06.01', consequences: ['Embargo', 'War'] } });
  const pv = previewDocuments(payloads, { identities: [{ country_id: 4, display_name: 'Blorg' }], me: { country_id: 3, display_name: 'Us' } });
  assert.equal(pv.length, 1);
  assert.deepEqual(pv[0].to, ['Blorg']);
  assert.equal(pv[0].formal, true);
  assert.deepEqual(pv[0].sections.find((s) => s.key === 'consequenceSequence').list, ['Embargo', 'War']);
});
