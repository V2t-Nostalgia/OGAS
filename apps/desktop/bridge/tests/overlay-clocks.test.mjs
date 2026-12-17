import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { installDom } from './helpers/dom-shim.mjs';

test('expanded overlay ages the last sync and notice in place while status is offline', async t => {
  installDom();
  document.body.append = (...nodes) => nodes.forEach(node => document.body.appendChild(node));
  const start = Date.parse('2026-12-11T10:00:00Z');
  t.mock.timers.enable({ apis: ['Date', 'setInterval', 'setTimeout'], now: start });
  const identity = { session_id: 'test', country_id: 3, verified: true, name: 'Fixture' };
  const event = { seq: 1, title: 'First notice', severity: 'notice', category: 'system', created_at: new Date(start).toISOString() };
  let offline = false;
  globalThis.window = {
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    ogasDesktop: {
      preferences: { get: async () => ({ ok: true, data: { locale: 'en' } }) },
      packs: { list: async () => ({ ok: true, data: { themes: [], cinematics: [] } }) },
      overlay: { state: async () => ({ expanded: false }), onState() {}, setExpanded: async expanded => ({ expanded }) },
      backend: {
        state: async () => ({ phase: 'ready' }),
        async request({ path }) {
          if (path.endsWith('/status')) return offline
            ? { ok: false, error: { status: 0, message: 'offline' } }
            : { ok: true, data: { session: { session_id: 'test' } } };
          if (path.endsWith('/identity')) return { ok: true, data: { identity } };
          if (path.includes('/agent/events')) return new Promise(() => {});
          if (path.includes('/events?')) return { ok: true, data: { events: [event] } };
          if (path.includes('/chat?role=')) {
            const role = new URLSearchParams(path.split('?')[1]).get('role');
            return { ok: true, data: { role, session_id: `s-${role}`, items: [], turns: [],
              live: { epoch: 1, cursor: 0, turn_id: null, items: [] }, running: null, queued: [] } };
          }
          if (path.includes('/plans')) return { ok: true, data: { plans: [], intents: [] } };
          if (path.includes('/executions')) return { ok: true, data: { executions: [] } };
          throw Error('Unexpected request ' + path);
        },
      },
    },
  };
  await import('../js/overlay.js');
  async function advance(ms) {
    t.mock.timers.tick(ms);
    await setImmediate();
  }
  await advance(0);
  await advance(0);
  const overlay = window.__ogasOverlay;
  offline = true;
  await advance(10000);
  await overlay.setExpanded(true);
  overlay.setTab('notices');
  await advance(0);
  const banner = document.body.querySelector('.p-banner');
  const notice = document.body.querySelector('.n-item');
  assert.match(banner.textContent, /last sync 10s ago/);
  assert.match(notice.textContent, /10s ago/);
  await advance(180000);
  assert.deepEqual([banner, notice].map(node => node.textContent.split(' · ').at(-1)),
    ['last sync 3 min ago', '3 min ago']);
  assert.equal(document.body.querySelector('.n-item'), notice);
  assert.equal(document.body.querySelector('.p-banner'), banner);
});
