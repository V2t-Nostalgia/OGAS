import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createConversation, mergeMessages } from '../js/logic/conversation.js';

const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };

test('pending POST is busy immediately; a second view cannot replace the first request', async () => {
  const response = deferred();
  let posts = 0;
  const conv = createConversation({ api: {
    post() { posts++; return response.promise; },
    async get() { return { ok: true, data: { messages: [] } }; },
  }, countryId: 0 });
  const first = conv.send('military', '现有舰队前进到盖尔多');
  try {
    assert.equal(conv.busy(), true);
    const second = conv.send('military', '现有舰队前进到盖尔多');
    assert.equal(posts, 1);
    assert.equal((await second).ok, false);
  } finally {
    response.resolve({ ok: false, error: { message: 'offline request refused' } });
    await first;
    conv.dispose();
  }
});

test('an old identical message does not consume a new optimistic echo on a quiet poll', () => {
  const old = { id: 3, role: 'military', speaker: 'user', text: '现有舰队前进到盖尔多', created_at: '2026-12-05T04:29:04Z' };
  const echo = { ...old, id: undefined, local: true, created_at: '2026-12-05T04:31:24Z' };
  const quiet = mergeMessages([old, echo], [old]);
  assert.equal(quiet.length, 2);
  assert.equal(quiet[1], echo);
  const newer = { ...old, id: 4, created_at: echo.created_at };
  assert.deepEqual(mergeMessages(quiet, [old, newer]).map((m) => m.id), [3, 4]);
});

test('two accepted jobs retain separate polls and reply links through reverse completion order', async () => {
  const first = deferred(), second = deferred();
  const conv = createConversation({ api: {
    async get(path) {
      if (path === 'jobs/one') return first.promise;
      if (path === 'jobs/two') return second.promise;
      return { ok: true, data: { messages: [] } };
    },
  }, countryId: 0, sleep: async () => {} });
  const trackingOne = conv.trackJob({ job_id: 'one', state: 'running', role: 'military', user_message_id: 3 });
  const trackingTwo = conv.trackJob({ job_id: 'two', state: 'queued', role: 'military', user_message_id: 4 });
  second.resolve({ ok: true, data: { job_id: 'two', state: 'failed', role: 'military', user_message_id: 4,
    reply_message_id: 6, error: 'offline second failure', reply_message: { id: 6, role: 'military', speaker: 'system', text: 'Second failed', reply_to: 4, job_id: 'two' } } });
  await trackingTwo;
  first.resolve({ ok: true, data: { job_id: 'one', state: 'completed', role: 'military', user_message_id: 3,
    reply_message_id: 5, result: {}, reply_message: { id: 5, role: 'military', speaker: 'assistant', text: 'First reply', reply_to: 3, job_id: 'one' } } });
  await trackingOne;
  await flush();
  assert.deepEqual(conv.state.jobs.map((j) => [j.job_id, j.state]), [['one', 'completed'], ['two', 'failed']]);
  assert.deepEqual(conv.messagesFor('military').map((m) => [m.id, m.reply_to]), [[5, 3], [6, 4]]);
  assert.equal(conv.busy(), false);
  conv.dispose();
});

test('status discovery resumes both role jobs without changing their owner or message identity', async () => {
  const gate = deferred();
  const conv = createConversation({ api: { async get(path) {
    if (path.startsWith('jobs/')) return gate.promise;
    return { ok: true, data: { messages: [] } };
  } }, countryId: 0, sleep: async () => {} });
  conv.syncJobs([
    { job_id: 'one', kind: 'chat', country_id: 0, state: 'running', role: 'military', user_message_id: 3 },
    { job_id: 'two', kind: 'chat', country_id: 0, state: 'queued', role: 'economy', user_message_id: 4 },
    { job_id: 'foreign', kind: 'chat', country_id: 7, state: 'running', role: 'military' },
  ]);
  assert.deepEqual(conv.state.jobs.filter(j => j.role === 'military').map((j) => j.job_id), ['one']);
  assert.deepEqual(conv.state.jobs.filter(j => j.role === 'economy').map((j) => j.job_id), ['two']);
  conv.dispose();
  gate.resolve({ ok: false, error: { kind: 'unavailable', message: 'disposed test' } });
  await flush();
});

test('loss of job status stays an observable polling error and never invents completion', async () => {
  const conv = createConversation({ api: { async get(path) {
    return path.startsWith('jobs/') ? { ok: false, error: { kind: 'unavailable', message: 'Job status unavailable' } }
      : { ok: true, data: { messages: [] } };
  } }, countryId: 0, sleep: async () => {} });
  await conv.trackJob({ job_id: 'one', state: 'running', role: 'military', user_message_id: 3 });
  assert.equal(conv.state.jobs[0].state, 'running');
  assert.equal(conv.state.jobs[0].pollError.message, 'Job status unavailable');
  assert.equal(conv.state.jobs[0].finishedAt, undefined);
  assert.equal(conv.state.lastJob, null);
  conv.dispose();
});

test('a previous country response cannot add a message or a job to the new country', async () => {
  const response = deferred();
  const conv = createConversation({ api: { post: () => response.promise }, countryId: 0 });
  const sending = conv.send('military', 'first country');
  conv.setCountry(7);
  response.resolve({ ok: true, data: { user_message: { id: 3, role: 'military', speaker: 'user' },
    job: { job_id: 'old', state: 'completed' } } });
  await sending;
  assert.equal(conv.state.countryId, 7);
  assert.deepEqual(conv.state.messages, []);
  assert.deepEqual(conv.state.jobs, []);
  conv.dispose();
});
