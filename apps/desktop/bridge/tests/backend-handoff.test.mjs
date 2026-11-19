import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CHAT_ROLES, chatReadiness, createConversation } from '../js/logic/conversation.js';
import { normalizePrefs } from '../js/logic/prefs.js';
import { researchDisplay } from '../js/logic/research.js';
import { buildPoliticalRecord, buildMailSubmit, roomMessages, commitmentsWith, wirePayload, draftActions, respondableNotes, issuedUltimata } from '../js/logic/diplomacy.js';
import { classifyExecution, summarizeTick } from '../js/logic/execution.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

test('four roles; obsolete preferences remain blocked until explicit selection, never forwarded', async () => {
  assert.deepEqual(CHAT_ROLES, ['supreme_leader', 'economy', 'diplomacy', 'military']);
  let calls = 0;
  const c = createConversation({ countryId: 0, api: { post() { calls++; } } });
  for (const role of ['coordinator', 'research']) {
    const p = normalizePrefs({ drawer: { role }, command: { role } });
    assert.equal(p.drawer.role, role);
    assert.equal(chatReadiness({ countryId: 0, role }).code, 'role_retired');
    assert.equal((await c.send(role, 'preserve this text')).ok, false);
    assert.equal(en[`role.${role}`], undefined);
    assert.equal(zh[`role.${role}`], undefined);
  }
  assert.equal(calls, 0);
});

test('research separates selection, raw amount, reserves and verified start date', () => {
  const selected = { slot_status: 'selected', progress_quality: 'observed', current: { technology_id: 'tech_a', progress_points: 0, queue_date_raw: '2200.01.01' }, stored_research_points: 20 };
  assert.deepEqual(researchDisplay(selected), { status: 'selected', technology: 'tech_a', progress: 0, quality: 'observed', reserve: 20, started: null });
  assert.equal(researchDisplay({ ...selected, current: { progress_points: null } }).progress, null);
  assert.equal(researchDisplay({ ...selected, progress_quality: 'unknown' }).progress, null);
  assert.equal(researchDisplay({}).status, 'unknown');
  assert.equal(researchDisplay({ slot_status: 'empty' }).status, 'empty');
});

test('political assertions require sources and exact persistent parties', () => {
  const source = { sourceKind: 'published_document', sourceReference: 'persistent-doc-id' };
  const b = buildPoliticalRecord('commitment_record', { ...source, text: 'Supply minerals', counterpartyIds: ['12'], due: '2231.05.01' });
  assert.deepEqual(b.errors, []);
  assert.deepEqual(wirePayload(b.payload).counterparty_ids, ['12']);
  assert.equal(b.payload.provenance.reference, 'persistent-doc-id');
  assert.ok(buildPoliticalRecord('commitment_update', { commitmentId: 'id', state: 'fulfilled' }).errors.includes('dip.err.evidence'));
  assert.ok(buildPoliticalRecord('relation_set', { ...source, toCountryId: '12', score: '', state: 'friendly' }).errors.length);
  assert.deepEqual(buildPoliticalRecord('relation_set', { ...source, toCountryId: '12', score: 25, state: 'friendly' }).errors, []);
  assert.equal(commitmentsWith({ commitments: [{ country_id: '1', counterparty_ids: ['2'], text: '"12"' }] }, 12).length, 0);
});

test('room messages use visible seq-ordered political context, not unscoped historical rows', () => {
  const v = { messages: [{ room_id: 'secret', seq: 1 }], political_context: { messages: [{ room_id: 'r', seq: 9 }, { room_id: 'r', seq: 3 }] } };
  assert.deepEqual(roomMessages(v, 'r').map(m => m.seq), [3, 9]);
  assert.deepEqual(roomMessages(v, 'secret'), []);
});

test('mail document submission retains exact identity and requires one own sender', () => {
  const mail = { id: 'durable-id', fromPoliticalEntityRef: [{ mxid: '@self', uuid: 'identity-id' }], payload: {} };
  assert.deepEqual(buildMailSubmit(JSON.stringify(mail), { mxid: '@self' }).payload.mail, mail);
  assert.ok(buildMailSubmit(JSON.stringify(mail), { mxid: '@other' }).errors.length);
});

test('political verification never becomes a Stellaris effect; held triggers remain failures', () => {
  assert.equal(classifyExecution({ phase: 'verified' }).effect, false);
  assert.equal(classifyExecution({ phase: 'verified', verification_tier: 'packet', native_effect_verified: false }).effect, false);
  assert.equal(classifyExecution({ phase: 'verified', verification_tier: 'save' }).effect, true);
  const rows = summarizeTick({ verified: [{ verified: true, evidence: { effect_scope: 'galaxy_meeting', native_effect_verified: false } }], diplomacy_triggers: [{ trigger_id: 't', status: 'held', error: 'invalid plan' }] });
  assert.deepEqual(rows.map(r => r.tier), ['recorded', 'failed']);
});

test('publication requires independent exact revision approvals, never signs for others', () => {
  const d = { status: 'draft', document_hash: 'revision2', signatories: [{ mxid: 'self' }, { mxid: 'peer' }], approvals: { self: 'revision2', peer: 'revision1' } };
  assert.equal(draftActions(d, { mxid: 'self' }).publish, false);
  assert.equal(draftActions(d, { mxid: 'self' }).approve, false);
  assert.equal(draftActions(d, { mxid: 'outsider' }).approve, false);
});

test('visible public mail is not a reply authorization; unsettled ultimata are not war prerequisites', () => {
  const note = { id: 'delivered', mailType: 'Diplomatic_note', msgType: 'proposal', fromMe: false, toMe: true, status: 'sent' };
  assert.deepEqual(respondableNotes([note, { ...note, toMe: false }, { ...note, status: 'uncertain' }]), [note]);
  const ultimatum = { ...note, msgType: 'ultimatum', fromMe: true, to: [{ mxid: '@peer' }] };
  assert.deepEqual(issuedUltimata([ultimatum, { ...ultimatum, status: 'pending' }], '@peer'), [ultimatum]);
  assert.deepEqual(issuedUltimata([ultimatum], '@outsider'), []);
});
