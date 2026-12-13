"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const settle = require("./stability-readiness.cjs");

function start(t, { loading = [], tab, state } = {}) {
  let time = 0;
  let tick;
  let stopped = false;
  t.mock.method(performance, "now", () => time);
  t.mock.method(global, "setInterval", callback => { tick = callback; return 1; });
  t.mock.method(global, "clearInterval", () => { stopped = true; });
  global.MutationObserver = class { observe() {} disconnect() {} };
  global.document = { body: {}, querySelector: () => ({ querySelectorAll: () => loading }) };
  global.window = { __ogasOverlay: { S: state } };
  t.after(() => { delete global.MutationObserver; delete global.document; delete global.window; });
  const result = settle({ cap: 15000, tab });
  return { result, at(ms) { time = ms; tick(); return stopped; } };
}

test("a quiet loading page is not measured until its first visible payload arrives", async t => {
  const loading = [{ checkVisibility: () => false }, { checkVisibility: () => true, textContent: "Loading" }];
  const probe = start(t, { loading });
  assert.equal(probe.at(5000), false);
  loading.pop(); // An inactive tab still has a hidden placeholder.
  assert.equal(probe.at(10000), true);
  assert.equal((await probe.result).ready, true);
});

test("a loading timeout is reported as unmeasured, with its visible placeholder", async t => {
  const probe = start(t, { loading: [{ checkVisibility: () => true, textContent: "Loading plans" }] });
  assert.equal(probe.at(15000), true);
  const result = await probe.result;
  assert.equal(result.ready, false);
  assert.equal(result.loadingLeft, "Loading plans");
});

test("overlay tasks wait for both plans and receipts, including an empty receipt list", async t => {
  const state = { plansAt: 1, executions: null };
  const probe = start(t, { tab: "tasks", state });
  assert.equal(probe.at(5000), false);
  state.executions = [];
  assert.equal(probe.at(10000), true);
  assert.equal((await probe.result).ready, true);
});
