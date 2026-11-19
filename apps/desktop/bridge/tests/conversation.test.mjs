import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createConversation, mergeMessages, validateMessage, chatReadiness } from '../js/logic/conversation.js';

function stubApi(script) {
  const calls = [];
  return {
    calls,
    async get(path) { calls.push(['GET', path]); return script.get(path, calls); },
    async post(path, body) { calls.push(['POST', path, body]); return script.post(path, body, calls); },
  };
}

test('mergeMessages dedupes by id and orders by time, replacing optimistic echoes', () => {
  const a = [{ id: 1, speaker: 'user', role: 'economy', text: 'hi', created_at: '2026-01-01T00:00:01Z' }];
  const b = [{ id: 2, speaker: 'assistant', role: 'economy', text: 'ok', created_at: '2026-01-01T00:00:02Z' }, { id: 1, speaker: 'user', role: 'economy', text: 'hi', created_at: '2026-01-01T00:00:01Z' }];
  assert.deepEqual(mergeMessages(a, b).map((m) => m.id), [1, 2]);
  const echo = { local: true, speaker: 'user', role: 'economy', text: 'new', created_at: '2026-01-01T00:00:03Z' };
  assert.equal(mergeMessages([echo], []).length, 1);
  assert.equal(mergeMessages([echo], [{ id: 5, speaker: 'user', role: 'economy', text: 'new', created_at: '2026-01-01T00:00:03Z' }]).length, 1);
});

test('validateMessage', () => {
  assert.equal(validateMessage('economy', ''), 'chat.err.empty');
  assert.equal(validateMessage('research', 'x'), 'chat.err.role');
  assert.equal(validateMessage('economy', 'x'.repeat(12001)), 'chat.err.long');
  assert.equal(validateMessage('economy', 'hello'), null);
});

test('chatReadiness gives the real reason', () => {
  assert.equal(chatReadiness({ countryId: 3, selection: { manage_player: false }, role: 'economy' }).code, 'not_delegated');
  assert.equal(chatReadiness({ countryId: 3, selection: { manage_player: true }, health: { config_setup_errors: ['model_not_configured:economy'] }, role: 'economy' }).code, 'model_not_configured');
  assert.equal(chatReadiness({ countryId: 3, selection: { manage_player: true }, role: 'economy', linkOk: false }).code, 'link_down');
  assert.equal(chatReadiness({ countryId: 3, selection: { manage_player: true }, role: 'economy' }).ok, true);
});

test('two views share one state: send → job → poll → reload', async () => {
  let jobPolls = 0;
  const server = [];
  const api = stubApi({
    async get(path) {
      if (path === 'empires/3/chat') return { ok: true, data: { messages: server } };
      if (path === 'jobs/j1') {
        jobPolls++;
        if (jobPolls < 2) return { ok: true, data: { job: { job_id: 'j1', state: 'running' } } };
        server.push({ id: 11, role: 'economy', speaker: 'assistant', text: 'Done.', created_at: '2026-01-01T00:00:02Z' });
        return { ok: true, data: { job: { job_id: 'j1', state: 'completed', result: { role_responses: [{ role: 'economy', message: 'Done.' }], deferred: [{ reason: 'session_write_denied' }] } } } };
      }
      return { ok: false, error: { message: 'unexpected' } };
    },
    async post(path, body) {
      server.push({ id: 10, role: body.role, speaker: 'user', text: body.message, created_at: '2026-01-01T00:00:01Z' });
      return { ok: true, data: { job: { job_id: 'j1', state: 'queued' }, messages: [...server] } };
    },
  });
  const conv = createConversation({ api, countryId: 3, sleep: async () => {}, jobIntervalMs: 0 });
  const seenA = [], seenB = [];
  conv.subscribe((s) => seenA.push(s));
  conv.subscribe((s) => seenB.push(s));
  await conv.send('economy', 'Build more alloys');
  // wait for the background job tracker
  for (let i = 0; i < 20 && !(conv.state.lastJob); i++) await new Promise((r) => setImmediate(r));
  for (let i = 0; i < 20 && conv.state.messages.length < 2; i++) await new Promise((r) => setImmediate(r));
  assert.equal(conv.state.lastJob.state, 'completed');
  assert.deepEqual(conv.state.lastJob.outcome.map((o) => o.tier), ['response', 'deferred']);
  assert.deepEqual(conv.messagesFor('economy').map((m) => m.id), [10, 11]);
  assert.equal(seenA.at(-1), seenB.at(-1), 'both views see the identical state object');
  assert.equal(conv.busy(), false);
});

test('send failure removes the optimistic echo and reports the backend error verbatim', async () => {
  const api = stubApi({
    async get() { return { ok: true, data: { messages: [] } }; },
    async post() { return { ok: false, error: { message: 'empire is not governed by OGAS', status: 400, kind: 'validation' } }; },
  });
  const conv = createConversation({ api, countryId: 3 });
  const res = await conv.send('economy', 'hello');
  assert.equal(res.ok, false);
  assert.equal(conv.state.messages.length, 0);
  assert.equal(conv.state.sendError.message, 'empire is not governed by OGAS');
});

test('a second send while a job runs is refused locally', async () => {
  const api = stubApi({
    async get(path) { return path.startsWith('jobs/') ? { ok: true, data: { job: { job_id: 'j', state: 'running' } } } : { ok: true, data: { messages: [] } }; },
    async post() { return { ok: true, data: { job: { job_id: 'j', state: 'queued' }, messages: [] } }; },
  });
  let release;
  const gate = new Promise((r) => { release = r; });
  const conv = createConversation({ api, countryId: 3, sleep: () => gate });
  await conv.send('economy', 'first');
  const second = await conv.send('economy', 'second');
  assert.equal(second.error, 'chat.err.busy');
  conv.dispose();
  release();
});
