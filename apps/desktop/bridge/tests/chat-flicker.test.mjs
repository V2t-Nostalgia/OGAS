// DOM-stability tests for the conversation flicker fix (T-274):
// job polling must not rebuild unchanged message or job-card nodes.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './helpers/dom-shim.mjs';

installDom();

const { createConversation } = await import('../js/logic/conversation.js');
const { createConversationPanel } = await import('../js/views/command.js');
const { createI18n } = await import('../js/core/i18n.js');
const { default: en } = await import('../js/locales/en.js');

function makeCtx(convo) {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const listeners = new Map();
  const slices = {
    overview: { data: { departments: [], governance: { governed: true, delegated: true } }, error: null },
    selection: { data: { manage_player: true }, error: null },
    health: { data: {}, error: null },
    status: { data: { session: {} }, error: null },
    link: { data: null, error: null },
    executions: { data: { executions: [] }, error: null },
    plans: { data: null, error: null },
  };
  return {
    t: i18n.t,
    plural: i18n.plural,
    i18n,
    conversation: convo,
    identity: { country_id: 3 },
    api: convo.api,
    can: () => ({ ok: true }),
    sound: { play() {} },
    data: { refresh() {} },
    prefs: { get: () => ({ drawer: { role: 'economy' }, command: { role: 'economy' } }), set() {} },
    store: {
      get: (k) => slices[k] || { data: null, error: null },
      on: (k, fn) => { listeners.set(k, fn); return () => listeners.delete(k); },
    },
  };
}

function stubApi({ server, jobStates }) {
  const api = {
    polls: 0,
    async get(path) {
      if (path === 'empires/3/chat') return { ok: true, data: { messages: [...server] } };
      if (path.startsWith('jobs/')) {
        const state = jobStates[Math.min(api.polls, jobStates.length - 1)];
        api.polls++;
        return { ok: true, data: { job: { job_id: 'j1', state } } };
      }
      return { ok: false, error: { message: 'unexpected' } };
    },
    async post(path, body) {
      server.push({ id: 10, role: body.role, speaker: 'user', text: body.message, client_message_id: body.client_message_id, created_at: '2026-01-01T00:00:01Z' });
      return { ok: true, data: { job: { job_id: 'j1', state: 'queued' }, messages: [...server] } };
    },
  };
  return api;
}

function flush(times = 6) {
  return (async () => { for (let i = 0; i < times; i++) await Promise.resolve(); })();
}

const msgNodes = (panel) => panel.el.querySelectorAll('.msg');
const jobCardNode = (panel) => panel.el.querySelector('.job-card');

test('ten job polls with unchanged messages keep the same message nodes', async () => {
  const server = [];
  const jobStates = Array(11).fill('running');
  const api = stubApi({ server, jobStates });
  const gates = [];
  const convo = createConversation({
    api, countryId: 3,
    sleep: () => new Promise((r) => gates.push(r)),
  });
  const ctx = makeCtx(convo);
  const panel = createConversationPanel(ctx, {});
  await convo.load();
  await convo.send('economy', 'build more alloys');
  await flush();

  const afterSend = msgNodes(panel);
  assert.equal(afterSend.length, 1, 'the user message is rendered once');

  // Ten poll cycles; the server never changes the message list.
  for (let i = 0; i < 10; i++) {
    while (gates.length <= i) await flush(2);
    gates[i]();
    await flush();
  }
  assert.ok(api.polls >= 10, `at least 10 job polls ran (got ${api.polls})`);

  const afterPolls = msgNodes(panel);
  assert.equal(afterPolls.length, 1, 'no extra nodes appeared');
  assert.equal(afterPolls[0], afterSend[0], 'the message node object is identical after ten polls');

  panel.destroy();
  convo.dispose();
  for (const release of gates) release();
});

test('a new incoming message adds exactly one node and keeps the old ones', async () => {
  const server = [];
  const jobStates = [...Array(9).fill('running'), 'completed'];
  const api = stubApi({ server, jobStates });
  const gates = [];
  const convo = createConversation({
    api, countryId: 3,
    sleep: () => new Promise((r) => gates.push(r)),
  });
  const ctx = makeCtx(convo);
  const panel = createConversationPanel(ctx, {});
  await convo.load();
  await convo.send('economy', 'how are minerals');
  await flush();
  const before = [...msgNodes(panel)];
  assert.equal(before.length, 1);

  for (let i = 0; i < 10; i++) {
    while (gates.length <= i) await flush(2);
    if (i === 9) server.push({ id: 11, role: 'economy', speaker: 'assistant', text: 'Mineral income is steady.', created_at: '2026-01-01T00:00:05Z' });
    gates[i]();
    await flush();
  }
  for (let i = 0; i < 20 && convo.state.messages.length < 2; i++) await flush(3);
  await flush(10);

  const after = [...msgNodes(panel)];
  assert.equal(after.length, 2, 'exactly one message node was added');
  assert.equal(after[0], before[0], 'the original user message node survived');
  assert.notEqual(after[1], before[0], 'the assistant reply is a new node');
  assert.ok(after[1].classList.contains('assistant'));

  panel.destroy();
  convo.dispose();
  for (const release of gates) release();
});

test('elapsed seconds update in place; the job card node is not replaced', async () => {
  const server = [];
  const jobStates = Array(20).fill('running');
  const api = stubApi({ server, jobStates });
  const gates = [];
  const convo = createConversation({
    api, countryId: 3,
    sleep: () => new Promise((r) => gates.push(r)),
  });
  const ctx = makeCtx(convo);
  const panel = createConversationPanel(ctx, {});

  const realNow = Date.now;
  let fakeNow = realNow();
  Date.now = () => fakeNow;
  try {
    await convo.load();
    await convo.send('economy', 'tick');
    await flush();
    for (let i = 0; i < 3; i++) {
      while (gates.length <= i) await flush(2);
      gates[i]();
      await flush();
    }
    const card = jobCardNode(panel);
    assert.ok(card, 'a running job card is shown');
    assert.ok(card.classList.contains('running'));

    const secondsOf = () => (card.querySelector('.row .num') || {}).textContent;
    const before5 = secondsOf();
    fakeNow += 5000;
    panel.onShow();
    await flush();
    assert.equal(jobCardNode(panel), card, 'job card node object is unchanged after 5 s');
    const after5 = secondsOf();
    assert.notEqual(after5, before5, 'the elapsed seconds text changed');
    assert.match(after5, /^\d+s$/, 'elapsed text keeps the seconds format');
  } finally {
    Date.now = realNow;
    panel.destroy();
    convo.dispose();
    for (const release of gates) release();
  }
});

test('the optimistic echo node is adopted by its server copy, not replaced', async () => {
  const server = [];
  const jobStates = Array(20).fill('running');
  const api = stubApi({ server, jobStates });
  const gates = [];
  const convo = createConversation({
    api, countryId: 3,
    sleep: () => new Promise((r) => gates.push(r)),
  });
  const ctx = makeCtx(convo);
  const panel = createConversationPanel(ctx, {});
  await convo.load();

  try {
    const sendPromise = convo.send('economy', 'echo me');
    // Emitting is synchronous: the echo is already rendered before the post resolves.
    const echoNode = msgNodes(panel)[0];
    assert.ok(echoNode, 'optimistic echo rendered');
    assert.equal(echoNode.classList.contains('local'), true, 'echo carries the local class');
    await sendPromise;
    await flush();

    const afterServer = msgNodes(panel)[0];
    assert.equal(afterServer, echoNode, 'server copy reuses the echo node instead of rebuilding it');
    assert.equal(afterServer.classList.contains('local'), false, 'local echo class is removed in place');
  } finally {
    panel.destroy();
    convo.dispose();
    for (const release of gates) release();
  }
});
