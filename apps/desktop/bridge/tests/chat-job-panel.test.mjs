import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, domStats } from './helpers/dom-shim.mjs';
installDom();
const { createConversation } = await import('../js/logic/conversation.js');
const { createConversationPanel } = await import('../js/views/command.js');
const { createI18n } = await import('../js/core/i18n.js');
const { default: en } = await import('../js/locales/en.js');

const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const flush = async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); };

function context(conversation) {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const handlers = new Map();
  const data = { status: { data: { session: {}, jobs: [] } },
    overview: { data: { departments: [], governance: { delegated: true } } },
    selection: { data: { manage_player: true } }, health: { data: {} } };
  return { conversation, i18n, t: i18n.t, plural: i18n.plural, identity: { country_id: 0 },
    can: () => ({ ok: true }), sound: { play() {} }, data: { refresh() {} },
    prefs: { get: () => ({ drawer: { role: 'military' }, command: { role: 'military' } }), set() {} },
    store: { get: (key) => data[key] || { data: null },
      on(key, fn) { if (!handlers.has(key)) handlers.set(key, new Set()); handlers.get(key).add(fn); return () => handlers.get(key).delete(fn); },
      emit(key) { for (const fn of handlers.get(key) || []) fn(); }, data },
  };
}

test('two accepted same-role jobs render queued/running separately and quiet polls keep nodes', async () => {
  const gate = deferred();
  const msgs = [3, 4].map(id => ({ id, text: 'Same message', speaker: 'user', role: 'military' }));
  const conv = createConversation({ api: { get: async () => ({ ok: true, data: { messages: msgs } }) },
    countryId: 0, sleep: () => gate.promise });
  const ctx = context(conv);
  ctx.store.data.status.data.jobs = [
    { job_id: 'one', kind: 'chat', country_id: 0, state: 'running', role: 'military', user_message_id: 3 },
    { job_id: 'two', kind: 'chat', country_id: 0, state: 'queued', role: 'military', user_message_id: 4 },
  ];
  const panel = createConversationPanel(ctx);
  try {
    const slot = panel.el.querySelector('.job-slot');
    assert.equal(slot.children.length, 2);
    await conv.load();
    const messages = panel.el.querySelectorAll('.msg-delivery');
    assert.equal(messages[0].textContent, 'Department processing');
    assert.equal(messages[1].textContent, 'Received · queued');
    assert.match(slot.textContent, /queued/i);
    const nodes = [...slot.children];
    domStats.reset();
    for (let i = 0; i < 4; i++) {
      ctx.store.data.status.data.jobs = structuredClone(ctx.store.data.status.data.jobs);
      ctx.store.emit('status');
    }
    assert.deepEqual([...slot.children], nodes);
    assert.equal(domStats.structural(), 0);
    panel.setRole('economy');
    assert.match(slot.textContent, /Military/);
    panel.setRole('military');
    assert.equal(slot.children.length, 2);
  } finally { panel.destroy(); conv.dispose(); gate.resolve(); await flush(); }
});

test('a late POST failure restores its original role draft without replacing the new role draft', async () => {
  const post = deferred();
  const conv = createConversation({ api: { post: () => post.promise }, countryId: 0 });
  const panel = createConversationPanel(context(conv));
  try {
    const area = panel.el.querySelector('textarea');
    area.value = 'military request';
    area.dispatch('input');
    area.dispatch('keydown', { key: 'Enter', ctrlKey: true });
    assert.match(panel.el.querySelector('.job-slot').textContent, /sending/i);
    panel.setRole('economy');
    area.value = 'economy draft';
    area.dispatch('input');
    post.resolve({ ok: false, error: { message: 'offline refusal' } });
    await flush();
    assert.equal(area.value, 'economy draft');
    panel.setRole('military');
    assert.equal(area.value, 'military request');
    panel.setRole('economy');
    assert.equal(area.value, 'economy draft');
  } finally { panel.destroy(); conv.dispose(); }
});

test('failed job details and reply association stay visible in the addressed role', () => {
  const conv = createConversation({ api: {}, countryId: 0 });
  const ctx = context(conv);
  ctx.store.data.status.data.jobs = [{ job_id: 'failed', kind: 'chat', country_id: 0, role: 'military', state: 'failed',
    error: 'offline completion failure', user_message_id: 3, reply_message_id: 5,
    reply_message: { id: 5, role: 'military', speaker: 'system', text: 'Department could not complete this request.', reply_to: 3, job_id: 'failed' } }];
  const panel = createConversationPanel(ctx);
  try {
    assert.match(panel.el.querySelector('.job-slot').textContent, /offline completion failure/);
    const reply = panel.el.querySelector('.msg');
    assert.equal(reply.getAttribute('data-message-id'), '5');
    assert.equal(reply.getAttribute('data-job-id'), 'failed');
    assert.equal(reply.getAttribute('data-reply-to'), '3');
  } finally { panel.destroy(); conv.dispose(); }
});
