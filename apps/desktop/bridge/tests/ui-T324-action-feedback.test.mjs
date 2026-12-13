import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, ElementShim } from './helpers/dom-shim.mjs';
installDom();
// Native replaceChildren converts non-Node arguments, including null, to text.
const replaceChildren = ElementShim.prototype.replaceChildren;
ElementShim.prototype.replaceChildren = function (...nodes) {
  return replaceChildren.call(this, ...nodes.map((node) => node instanceof Node ? node : document.createTextNode(String(node))));
};
const { actionButton } = await import('../js/views/ui.js');

function fixture(t, opts = {}) {
  const timeout = globalThis.setTimeout;
  globalThis.setTimeout = () => 0;
  t.after(() => { globalThis.setTimeout = timeout; });
  const ctx = { t: (key) => key, sound: { play() {} }, store: { on: () => () => {} } };
  const action = actionButton(ctx, { label: 'Save', run: async () => ({ ok: true }), ...opts });
  t.after(() => action.dispose());
  return action;
}

test('T324 action success without optional note/detail never renders literal null', (t) => {
  const action = fixture(t, { detail: false }), button = action.button;
  action.show({ ok: true, data: { operation_id: 'op-a' } });
  assert.equal(action.querySelector('.act-status').textContent.includes('null'), false);
  assert.equal(action.querySelector('.act-status').children.length, 1);
  assert.match(action.textContent, /tier.recorded/); assert.equal(action.button, button);
  action.show({ ok: true }); assert.equal(action.textContent.includes('null'), false);
});

test('T324 action success keeps its supplied tier, note and data details', (t) => {
  const action = fixture(t, { classify: () => ({ tier: 'recorded', labelKey: 'tier.recorded', note: 'Planning only' }) });
  action.show({ ok: true, data: { operation_id: 'op-a' } });
  assert.match(action.textContent, /Planning only/);
  assert.match(action.querySelector('details pre').textContent, /"operation_id": "op-a"/);
  assert.equal(action.textContent.includes('null'), false);
});

test('T324 action refusal remains verbatim and clearing removes only feedback', (t) => {
  const action = fixture(t);
  action.show({ ok: false, error: { message: 'Engine refused this actual request' } });
  assert.match(action.querySelector('.act-status.refused').textContent, /Engine refused this actual request/);
  action.show(null); assert.equal(action.querySelector('.act-status').childNodes.length, 0); assert.equal(action.button.textContent, 'Save');
});
