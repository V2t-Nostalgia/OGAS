import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createConversation, validateMessage } from '../js/logic/conversation.js';

// A scripted backend: transcripts per role, one pending long-poll at a time.
const emptyLive = () => ({ epoch: 1, cursor: 0, turn_id: null, items: [] });

function fakeBackend({ transcripts = {} } = {}) {
  const data = { transcripts, posts: [], batches: [], pending: null };
  for (const role of ['supreme_leader', 'economy', 'diplomacy', 'military']) {
    if (!data.transcripts[role]) {
      data.transcripts[role] = { role, session_id: `s-${role}`, items: [], turns: [], live: emptyLive(), running: null, queued: [] };
    }
  }
  const api = {
    async get(path) {
      if (path.includes('/chat?')) {
        const role = new URLSearchParams(path.split('?')[1]).get('role');
        return { ok: true, data: structuredClone(data.transcripts[role]) };
      }
      if (path.includes('/agent/events')) {
        if (data.batches.length) return { ok: true, data: data.batches.shift() };
        return new Promise((resolve) => { data.pending = resolve; });
      }
      return { ok: false, error: { kind: 'validation', message: `unexpected GET ${path}` } };
    },
    async post(path, body) {
      data.posts.push([path, body]);
      return data.postHandler ? data.postHandler(path, body) : { ok: true, data: { input_id: `in-${data.posts.length}`, kind: 'user' } };
    },
  };
  function emit(events, { epoch = 1, cursor = 0, reset = false } = {}) {
    const payload = { ok: true, data: { epoch, cursor, reset, events } };
    if (data.pending) {
      const resolve = data.pending;
      data.pending = null;
      resolve(payload);
    } else data.batches.push(payload);
  }
  return { api, data, emit };
}

async function settle(times = 25) {
  for (let i = 0; i < times; i++) await new Promise((r) => setImmediate(r));
}

function harness(t, options) {
  const backend = fakeBackend(options);
  const conv = createConversation({ api: backend.api, countryId: 3 });
  t.after(() => conv.dispose());
  return { ...backend, conv };
}

test('a handoff stays after the department report when the conversation is restored', async t => {
  const { conv, data } = harness(t);
  const history = data.transcripts.economy;
  history.items = ['a', 'b'].map(id => ({turn_id:id,item_id:id,item_type:'agent_message',text:id}));
  history.turns = [{type:'review.handoff',turn_id:'a'}, {type:'turn.completed',turn_id:'a'}];
  conv.start();
  await settle();
  assert.deepEqual(conv.roleState('economy').entries.map(e => e.key), ['item:a','handoff:a','item:b']);
});

test('validateMessage', () => {
  assert.equal(validateMessage('economy', ''), 'chat.err.empty');
  assert.equal(validateMessage('economy', '   '), 'chat.err.empty');
  assert.equal(validateMessage('research', 'x'), 'chat.err.role');
  assert.equal(validateMessage('economy', 'x'.repeat(12001)), 'chat.err.long');
  assert.equal(validateMessage('economy', 'hello'), null);
  assert.equal(validateMessage('supreme_leader', 'hello'), null);
});

test('boot loads all four transcripts; turn-end marks attach to the last item of their turn', async t => {
  const transcripts = {
    economy: {
      role: 'economy', session_id: 's-economy',
      items: [
        { item_id: 'm1', item_type: 'user_message', kind: 'user', turn_id: 't1', at: '2026-01-01T00:00:00Z', text: 'More alloys' },
        { item_id: 'r1', item_type: 'reasoning', turn_id: 't1', at: '2026-01-01T00:00:01Z', text: 'thinking' },
        { item_id: 'a1', item_type: 'agent_message', turn_id: 't1', at: '2026-01-01T00:00:02Z', text: 'Done.', partial: false },
      ],
      turns: [
        { type: 'turn.completed', turn_id: 't0', at: '2025-12-31T23:00:00Z' },
        { type: 'turn.failed', turn_id: 't1', at: '2026-01-01T00:00:03Z', error: 'model went away' },
        { type: 'turn.interrupted', turn_id: 't9', at: '2026-01-01T00:10:00Z' },
      ],
      live: emptyLive(), running: null, queued: [],
    },
  };
  const { conv } = harness(t, { transcripts });
  conv.start();
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.loaded, true);
  assert.deepEqual(st.entries.map((e) => e.key), ['item:m1', 'item:r1', 'item:a1', 'mark:turn.interrupted:t9']);
  // turn.failed attaches to the final item of its own turn; turn.completed leaves no mark;
  // a turn that wrote nothing gets a standalone mark.
  assert.equal(st.entries[2].endMark.type, 'turn.failed');
  assert.equal(st.entries[2].endMark.error, 'model went away');
  assert.equal(st.entries[0].endMark, undefined);
  assert.equal(conv.roleState('military').loaded, true);
  assert.equal(st.lastAgentAt, '2026-01-01T00:00:02Z');
});

test('transcript live items stream in place and prefer the longer text', async t => {
  const transcripts = {
    economy: {
      role: 'economy', session_id: 's-economy',
      items: [{ item_id: 'a1', item_type: 'agent_message', turn_id: 't1', at: '2026-01-01T00:00:02Z', text: 'Half', partial: true }],
      turns: [],
      live: { epoch: 7, cursor: 42, turn_id: 't1', items: [
        { item_id: 'a1', item_type: 'agent_message', text: 'Half of the reply already' },
        { item_id: 'tool1', item_type: 'tool_call', name: 'observe_empire', arguments: '{}' },
      ] },
      running: 'in-1', queued: [{ input_id: 'in-2', text: 'next', kind: 'user', at: 'x' }],
    },
  };
  const { conv } = harness(t, { transcripts });
  conv.start();
  await settle();
  const st = conv.roleState('economy');
  const agent = st.entries.find((e) => e.key === 'item:a1');
  assert.equal(agent.item.text, 'Half of the reply already');
  assert.equal(agent.streaming, true);
  const tool = st.entries.find((e) => e.key === 'item:tool1');
  assert.equal(tool.streaming, true);
  assert.equal(st.running, 'in-1');
  assert.deepEqual(st.queued.map((q) => q.input_id), ['in-2']);
});

test('stream events append deltas, dedupe by item_id and complete exactly once', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([
    { seq: 1, role: 'economy', type: 'input.queued', input_id: 'in-1', text: 'hi', kind: 'user' },
    { seq: 2, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'user' },
    { seq: 3, role: 'economy', type: 'item.started', item_id: 'a1', item_type: 'agent_message', turn_id: 't1' },
    { seq: 4, role: 'economy', type: 'item.delta', item_id: 'a1', item_type: 'agent_message', turn_id: 't1', delta: 'Hel' },
  ]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.running, 'in-1');
  assert.equal(st.queued.length, 0);
  assert.equal(st.entries.length, 1);
  assert.equal(st.entries[0].item.text, 'Hel');
  assert.equal(st.entries[0].streaming, true);

  emit([{ seq: 5, role: 'economy', type: 'item.delta', item_id: 'a1', item_type: 'agent_message', turn_id: 't1', delta: 'lo.' }]);
  await settle();
  assert.equal(st.entries.length, 1, 'no duplicate row for the same item');
  assert.equal(st.entries[0].item.text, 'Hello.');

  emit([
    { seq: 6, role: 'economy', type: 'item.completed', turn_id: 't1', at: '2026-01-01T00:00:05Z',
      item: { item_id: 'a1', item_type: 'agent_message', turn_id: 't1', text: 'Hello.', partial: false } },
    { seq: 7, role: 'economy', type: 'turn.completed', turn_id: 't1', rounds: 1, tool_calls: 0, usage: {} },
  ]);
  await settle();
  assert.equal(st.entries.length, 1);
  assert.equal(st.entries[0].streaming, false);
  assert.equal(st.running, null);
  assert.equal(st.entries[0].endMark, undefined, 'a normal completion carries no visible mark');
  assert.equal(st.lastAgentAt, '2026-01-01T00:00:05Z');
});

test('a tool call runs, then completes with its verdict on the same timeline position', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([
    { seq: 1, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'user' },
    { seq: 2, role: 'economy', type: 'item.started', item_id: 'c1', item_type: 'tool_call', turn_id: 't1', name: 'observe_empire', arguments: '{"focus":"colonies"}' },
  ]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.entries.length, 1);
  assert.equal(st.entries[0].item.item_type, 'tool_call');
  assert.equal(st.entries[0].streaming, true);

  emit([{ seq: 3, role: 'economy', type: 'item.completed', turn_id: 't1', at: 'x',
    item: { item_id: 'c1', item_type: 'tool_call', turn_id: 't1', name: 'observe_empire', arguments: '{"focus":"colonies"}', ok: false, seconds: 2.2, result: 'backend exploded' } }]);
  await settle();
  assert.equal(st.entries.length, 1, 'the tool row keeps its position');
  assert.equal(st.entries[0].streaming, false);
  assert.equal(st.entries[0].item.ok, false);
  assert.equal(st.entries[0].item.result, 'backend exploded');
});

test('a second message queues behind the running turn and the queue drains in order', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([
    { seq: 1, role: 'economy', type: 'input.queued', input_id: 'in-1', text: 'first', kind: 'user' },
    { seq: 2, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'user' },
    { seq: 3, role: 'economy', type: 'input.queued', input_id: 'in-2', text: 'second', kind: 'user' },
  ]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.running, 'in-1');
  assert.deepEqual(st.queued.map((q) => q.text), ['second']);
  emit([{ seq: 4, role: 'economy', type: 'input.queued', input_id: 'in-2', text: 'second', kind: 'user' }]);
  await settle();
  assert.equal(st.queued.length, 1, 'the same input never piles up twice');
  emit([
    { seq: 5, role: 'economy', type: 'turn.completed', turn_id: 't1' },
    { seq: 6, role: 'economy', type: 'turn.started', turn_id: 't2', kind: 'user' },
  ]);
  await settle();
  assert.deepEqual(st.queued, []);
  assert.equal(st.running, 'in-2');
});

test('turn failure and interruption land on the timeline with their cause', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([
    { seq: 1, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'user' },
    { seq: 2, role: 'economy', type: 'item.started', item_id: 'a1', item_type: 'agent_message', turn_id: 't1' },
    { seq: 3, role: 'economy', type: 'item.delta', item_id: 'a1', item_type: 'agent_message', turn_id: 't1', delta: 'partial' },
    { seq: 4, role: 'economy', type: 'turn.interrupted', turn_id: 't1' },
  ]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.entries[0].endMark.type, 'turn.interrupted');
  assert.equal(st.entries[0].streaming, false, 'streaming stops when the turn ends');
  assert.equal(st.running, null);

  emit([
    { seq: 5, role: 'economy', type: 'turn.started', turn_id: 't2', kind: 'user' },
    { seq: 6, role: 'economy', type: 'turn.failed', turn_id: 't2', error: 'provider refused the key' },
  ]);
  await settle();
  const mark = st.entries.at(-1);
  assert.equal(mark.event.type, 'turn.failed');
  assert.equal(mark.event.error, 'provider refused the key');
});

test('the retrying banner shows once and retires when the turn moves on', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([
    { seq: 1, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'user' },
    { seq: 2, role: 'economy', type: 'turn.retrying', turn_id: 't1', error: 'connection reset', delay_seconds: 4 },
  ]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.entries.at(-1).event.type, 'turn.retrying');
  emit([{ seq: 3, role: 'economy', type: 'item.started', item_id: 'a1', item_type: 'agent_message', turn_id: 't1' }]);
  await settle();
  assert.equal(st.entries.length, 1);
  assert.equal(st.entries[0].item.item_type, 'agent_message', 'the retrying banner is gone');
});

test('unread marks accumulate on unviewed roles and clear when viewed', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  conv.markViewed('economy', true);
  emit([
    { seq: 1, role: 'economy', type: 'item.delta', item_id: 'a1', item_type: 'agent_message', turn_id: 't1', delta: 'x' },
    { seq: 2, role: 'military', type: 'item.delta', item_id: 'b1', item_type: 'agent_message', turn_id: 'm1', delta: 'y' },
  ]);
  await settle();
  assert.equal(conv.roleState('economy').unread, false, 'the viewed role does not go unread');
  assert.equal(conv.roleState('military').unread, true);
  conv.markViewed('military', true);
  assert.equal(conv.roleState('military').unread, false);
});

test('send is never gated: the echo covers the post and disappears on acceptance', async t => {
  const { conv, data } = harness(t);
  conv.start();
  await settle();
  let releasePost;
  data.postHandler = () => new Promise((r) => { releasePost = r; });
  const sending = conv.send('economy', 'Build more alloys');
  assert.equal(conv.roleState('economy').echo.text, 'Build more alloys');
  releasePost({ ok: true, data: { input_id: 'in-1', kind: 'user' } });
  const res = await sending;
  assert.equal(res.ok, true);
  assert.deepEqual(data.posts[0], ['empires/3/chat', { role: 'economy', message: 'Build more alloys' }]);
  assert.equal(conv.roleState('economy').echo, null);
  assert.equal(data.posts.length, 1, 'the player text is never re-posted');
});

test('send failure keeps the echo with the backend reason and never reposts', async t => {
  const { conv, data } = harness(t);
  conv.start();
  await settle();
  data.postHandler = () => ({ ok: false, error: { kind: 'validation', status: 400, message: 'empire is not governed by OGAS' } });
  const res = await conv.send('economy', 'hello');
  assert.equal(res.ok, false);
  const echo = conv.roleState('economy').echo;
  assert.equal(echo.text, 'hello');
  assert.equal(echo.error.message, 'empire is not governed by OGAS');
  assert.equal(data.posts.length, 1);
});

test('a reset reloads the transcripts with live text and continues from the new cursor', async t => {
  const { conv, data, emit } = harness(t);
  conv.start();
  await settle();
  data.transcripts.economy.items = [
    { item_id: 'm1', item_type: 'user_message', kind: 'user', turn_id: 't1', at: 'a', text: 'hi' },
    { item_id: 'a1', item_type: 'agent_message', turn_id: 't1', at: 'b', text: 'partial reply', partial: true },
  ];
  data.transcripts.economy.live = { epoch: 2, cursor: 12, turn_id: 't1',
    items: [{ item_id: 'a1', item_type: 'agent_message', text: 'partial reply and more' }] };
  emit([], { epoch: 1, cursor: 9, reset: true });
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.entries.length, 2);
  assert.equal(st.entries[1].item.text, 'partial reply and more', 'live text wins over the persisted prefix');
  assert.equal(st.entries[1].streaming, true);
  emit([{ seq: 13, role: 'economy', type: 'item.delta', item_id: 'a1', item_type: 'agent_message', turn_id: 't1', delta: ' onward' }], { epoch: 2, cursor: 13 });
  await settle();
  assert.equal(st.entries.length, 2);
  assert.equal(st.entries[1].item.text, 'partial reply and more onward');
});

test('wake inputs queue invisibly but land as separators once written', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([{ seq: 1, role: 'economy', type: 'input.queued', input_id: 'w1', text: 'monthly review', kind: 'wake' }]);
  await settle();
  const st = conv.roleState('economy');
  assert.equal(st.queued.length, 1);
  assert.equal(st.queued[0].kind, 'wake', 'the store keeps the kind; the view filters the pill');
  emit([
    { seq: 2, role: 'economy', type: 'turn.started', turn_id: 't1', kind: 'wake' },
    { seq: 3, role: 'economy', type: 'item.completed', turn_id: 't1', at: 'a',
      item: { item_id: 'm1', item_type: 'user_message', kind: 'wake', turn_id: 't1', text: 'monthly review' } },
  ]);
  await settle();
  assert.equal(st.entries.at(-1).item.kind, 'wake');
});

test('context compaction is a mark, not a message', async t => {
  const { conv, emit } = harness(t);
  conv.start();
  await settle();
  emit([{ seq: 1, role: 'economy', type: 'context.compacted', turn_id: 't1', at: 'a' }]);
  await settle();
  const entry = conv.roleState('economy').entries.at(-1);
  assert.equal(entry.event.type, 'context.compacted');
  assert.equal(entry.item, null);
});
