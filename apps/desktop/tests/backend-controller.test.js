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
