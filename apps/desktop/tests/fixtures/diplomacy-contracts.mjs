// Payloads produced by the real UI builders, validated by Python contracts.
import * as d from '../../bridge/js/logic/diplomacy.js';
const id = '8b8a1d0e-6a4b-4b1e-9a43-6a1d2c3e4f50';
const draft = { draft_id: id, revision: 1, document_hash: 'current-document-digest', signatories: [{ mxid: '@self' }, { mxid: '@peer' }], approvals: { '@self': 'current-document-digest', '@peer': 'current-document-digest' } };
let input = '';
for await (const chunk of process.stdin) input += chunk;
const { mail, me } = JSON.parse(input);
const source = { sourceKind: 'operator_record', sourceReference: id };
const payloads = [
  d.buildNotePayloads({ msgType: 'message', visibility: 'private', recipients: [1], content: 'A real UI contract.' }).payloads[0],
  d.buildMailSubmit(JSON.stringify(mail), me).payload,
  d.buildSendText('!room', 'text').payload,
  d.buildMailRetry(id).payload,
  d.buildMeetingRequest({ recipients: [1], content: 'Agenda' }).payload,
  d.buildInviteResponse(id, true).payload,
  d.buildMeetingRefresh(id).payload,
  d.buildSpeechLimit(id, 30).payload,
  d.buildMeetingComplete({ meeting_session_id: id }, []).payload,
  d.buildDraftCreate({ publicationType: 'joint_statement', title: 'Title', body: 'Body', signatories: [0, 1] }).payload,
  d.buildAdHocCommunique({ roomId: '!room', signatories: [0, 1], title: 'Title', body: 'Body' }).payload,
  d.buildDraftRevise(id, { title: 'Revision', body: 'Body' }).payload,
  d.buildDraftApprove(draft).payload,
  d.buildDraftReject(id).payload,
  d.buildDraftCancel(id).payload,
  d.buildDraftPublish(draft).payload,
  d.buildPoliticalRecord('commitment_record', { ...source, counterpartyIds: ['1'], text: 'Intent' }).payload,
  d.buildPoliticalRecord('commitment_update', { ...source, commitmentId: id, state: 'fulfilled' }).payload,
  d.buildPoliticalRecord('relation_set', { ...source, toCountryId: '1', state: 'neutral', score: 0 }).payload,
];
process.stdout.write(JSON.stringify(payloads.map(d.wirePayload)));
