// BYOA credential visibility: POST byoa/tokens returns one-time data to the
// caller only; it must not land in lastResponses() or reach the onResult
// observer. Listing and DELETE of tokens/registrations stay visible as usual.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createApi } from '../js/core/api.js';

const SENTINEL = 'ogas-sentinel-FAKE-token-4f8c2b1d0e9a7643';

function fakeDesktop(handlers) {
  const seen = [];
  const request = async (req) => {
    seen.push(req);
    for (const h of handlers) {
      if (h.method === req.method && h.re.test(req.path)) return h.reply(req);
    }
    return { ok: false, error: { message: `unhandled ${req.method} ${req.path}`, status: 404 } };
  };
  return { desktop: { backend: { request } }, seen };
}

test('POST byoa/tokens returns one-time data to caller only: no lastResponses, no onResult', async () => {
  const { desktop, seen } = fakeDesktop([
    { method: 'POST', re: /^\/api\/platform\/byoa\/tokens$/, reply: () => ({ ok: true, data: { bearer: SENTINEL, token: { token_id: 'tok-1' } } }) },
    { method: 'GET', re: /^\/api\/platform\/byoa\/tokens$/, reply: () => ({ ok: true, data: { tokens: [{ token_id: 'tok-1' }] } }) },
  ]);
  const observed = [];
  const api = createApi(desktop, { onResult: (path, method, out) => observed.push({ path, method, out }) });

  const issued = await api.post('byoa/tokens', { country_id: 0, profile: 'empire_read' });
  assert.equal(issued.ok, true);
  assert.equal(issued.data.bearer, SENTINEL, 'caller receives the one-time token');
  assert.deepEqual(seen[0], { path: '/api/platform/byoa/tokens', method: 'POST', body: { country_id: 0, profile: 'empire_read' } });

  assert.equal(observed.length, 0, 'onResult observer must not see token issuance');
  const last = api.lastResponses();
  assert.equal(last.length, 0, 'lastResponses() must not cache token issuance');
  assert.equal(JSON.stringify(last).includes(SENTINEL), false, 'sentinel must not be cached');
  assert.equal(JSON.stringify(observed).includes(SENTINEL), false, 'sentinel must not reach observer');

  // Baseline visibility: a normal request IS cached and observed.
  const listed = await api.get('byoa/tokens');
  assert.equal(listed.ok, true);
  assert.deepEqual(listed.data, { tokens: [{ token_id: 'tok-1' }] });
  assert.equal(api.lastResponses().length, 1);
  assert.equal(api.lastResponses()[0].path, '/api/platform/byoa/tokens');
  assert.equal(observed.length, 1);
  assert.equal(observed[0].path, '/api/platform/byoa/tokens');
});

test('failed POST byoa/tokens is also hidden from lastResponses and onResult', async () => {
  const { desktop } = fakeDesktop([
    { method: 'POST', re: /^\/api\/platform\/byoa\/tokens$/, reply: () => ({ ok: false, error: { message: 'backend secret denial ' + SENTINEL, status: 400 } }) },
  ]);
  const observed = [];
  const api = createApi(desktop, { onResult: (path, method, out) => observed.push({ path, method, out }) });
  const res = await api.post('byoa/tokens', {});
  assert.equal(res.ok, false);
  assert.equal(observed.length, 0, 'observer must not see failed issuance either');
  assert.equal(api.lastResponses().length, 0);
  assert.equal(JSON.stringify(api.lastResponses()).includes(SENTINEL), false);
  assert.equal(JSON.stringify(observed).includes(SENTINEL), false);
});

test('GET tokens and DELETE tokens/registrations flow through injected desktop', async () => {
  const { desktop, seen } = fakeDesktop([
    { method: 'GET', re: /^\/api\/platform\/byoa\/tokens$/, reply: () => ({ ok: true, data: { tokens: [{ token_id: 'tok-1' }, { token_id: 'tok-2' }] } }) },
    { method: 'DELETE', re: /^\/api\/platform\/byoa\/tokens\/tok-1$/, reply: () => ({ ok: true, data: { token_id: 'tok-1', state: 'revoked' } }) },
    { method: 'DELETE', re: /^\/api\/platform\/byoa\/registrations\/reg-9$/, reply: () => ({ ok: true, data: { registration_id: 'reg-9', state: 'revoked' } }) },
  ]);
  const api = createApi(desktop);

  const list = await api.get('byoa/tokens');
  assert.equal(list.ok, true);
  assert.equal(list.data.tokens.length, 2);

  const delToken = await api.request('byoa/tokens/tok-1', { method: 'DELETE' });
  assert.equal(delToken.ok, true);
  assert.equal(delToken.data.state, 'revoked');

  const delReg = await api.request('byoa/registrations/reg-9', { method: 'DELETE' });
  assert.equal(delReg.ok, true);
  assert.equal(delReg.data.registration_id, 'reg-9');

  assert.deepEqual(seen.map((r) => `${r.method} ${r.path}`), [
    'GET /api/platform/byoa/tokens',
    'DELETE /api/platform/byoa/tokens/tok-1',
    'DELETE /api/platform/byoa/registrations/reg-9',
  ]);
  // Non-issuance BYOA traffic remains inspectable.
  assert.equal(api.lastResponses().length, 3);
});
