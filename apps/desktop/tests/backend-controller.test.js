"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const os = require("node:os");
const fs = require("node:fs");
const {
  BackendController,
  JsonLineDecoder,
  assertApiPath,
  parseReadiness,
  sanitizeLogLine,
} = require("../src/backend-controller");

const fixture = path.join(__dirname, "fixtures", "fake_backend.js");

test("parses split readiness lines and rejects malformed readiness", () => {
  const decoder = new JsonLineDecoder();
  assert.deepEqual(decoder.push('{"event":"sta'), []);
  assert.deepEqual(decoder.push('rted"}\n{"event":"ready","port":43210,"token":"12345678"}\n'), [
    '{"event":"started"}',
    '{"event":"ready","port":43210,"token":"12345678"}',
  ]);
  assert.equal(parseReadiness('{"event":"ready","port":43210,"token":"12345678"}').port, 43210);
  assert.equal(parseReadiness('{"event":"ready","port":43210,"token":"12345678","desktop_build":"rc10"}').desktopBuild, "rc10");
  assert.equal(parseReadiness('{"event":"ready","port":43210,"token":"12345678","desktop_build":"rc11-stellaris-4.6.1"}').desktopBuild, "rc11-stellaris-4.6.1");
  assert.throws(() => parseReadiness('{"event":"ready","port":0,"token":"12345678"}'), /Invalid port/);
  assert.throws(() => parseReadiness('{"event":"ready","port":1234,"token":"x"}'), /Invalid access token/);
});

test("API path and log restrictions remain local and redact credentials", () => {
  assert.equal(assertApiPath("/api/platform/status?x=1"), "/api/platform/status?x=1");
  assert.throws(() => assertApiPath("https://evil.invalid/api/platform/status"), /only permits/);
  assert.throws(() => assertApiPath("/api/platform/../secret"), /local relative paths/);
  assert.equal(
    sanitizeLogLine('Authorization: Bearer supersecrettoken api_key=abc123', ["supersecrettoken"]),
    "Authorization: Bearer [REDACTED] api_key=[REDACTED]",
  );
});

test("desktop DELETE is limited to external-token and assignment revocation", async () => {
  const calls = [];
  const controller = new BackendController({
    commandFactory() {},
    fetchImpl: async (url, request) => {
      calls.push([url, request.method]);
      return { ok: true, text: async () => "{}" };
    },
  });
  controller.child = {};
  controller.state.phase = "ready";
  controller.origin = "http://127.0.0.1:43120";
  controller.token = "desktop-test-secret";
  const id = "a".repeat(32);
  await controller.request("/api/platform/byoa/tokens/" + id, { method: "DELETE" });
  await controller.request("/api/platform/byoa/registrations/" + id, { method: "DELETE" });
  await assert.rejects(controller.request("/api/platform/identity", { method: "DELETE" }), /method/i);
  await assert.rejects(controller.request("/api/platform/byoa/tokens/unknown", { method: "DELETE" }), /method/i);
  assert.equal(calls.length, 2);
  assert.equal(controller.publicState().byoaBaseUrl, controller.origin);
  assert.equal(JSON.stringify(controller.publicState()).includes(controller.token), false);
});

test("desktop main asks an opt-in backend to finish its automatic pause before stopping", async () => {
  const calls = [];
  const controller = new BackendController({
    commandFactory() { throw new Error("This test uses an already running child"); },
    fetchImpl: async (url, config) => calls.push([url, config.method]),
  });
  assert.throws(() => assertApiPath("/internal/prepare-shutdown"), /only permits/);
  const ready = parseReadiness('{"event":"ready","port":12345,"token":"fixture-token","automatic_pause_cleanup":true}');
  controller.child = {};
  controller.origin = "http://127.0.0.1:12345";
  controller.token = ready.token;
  controller.automaticPauseCleanup = ready.automaticPauseCleanup;
  controller._terminateChild = async () => { calls.push("terminate"); };
  await controller.stop();
  assert.deepEqual(calls, [["http://127.0.0.1:12345/internal/prepare-shutdown", "POST"], "terminate"]);
});

test("starts, authenticates, restarts, and stops a real child HTTP backend", async (t) => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-desktop-controller-"));
  t.after(() => fs.rmSync(dataDir, { recursive: true, force: true }));
  const controller = new BackendController({
    commandFactory: async () => ({
      command: process.execPath,
      args: [fixture, "--data-dir", dataDir, "--port", "0"],
      cwd: __dirname,
      env: {},
    }),
    startupTimeoutMs: 10_000,
    stopTimeoutMs: 3_000,
    autoRestart: false,
  });
  t.after(() => controller.dispose());
  const ready = await controller.start();
  assert.equal(ready.phase, "ready");
  const status = await controller.request("/api/platform/status");
  assert.equal(status.session.session_id, "desktop-fixture");
  assert.equal(status.empires.length, 2);
  const updated = await controller.request("/api/platform/session", {
    method: "POST",
    body: { name: "Updated Session" },
  });
  assert.equal(updated.name, "Updated Session");
  await assert.rejects(
    controller.request("http://example.invalid/api/platform/status"),
    /only permits/,
  );
  const restarted = await controller.restart();
  assert.equal(restarted.phase, "ready");
  await controller.stop();
  assert.equal(controller.publicState().phase, "stopped");
  assert.ok(controller.publicLogs().every((line) => !line.includes("desktop-test-token")));
});
