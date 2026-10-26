#!/usr/bin/env node
"use strict";

// Actual packaged Electron, frozen Python, CWTools and installable diplomacy.
// All business data is temporary; this never connects to a game or Matrix server.
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");

async function request(page, route, body) {
  const result = await page.evaluate(async ({ route, body }) => window.ogasDesktop.backend.request({
    path: `/api/platform/${route}`,
    method: body === undefined ? "GET" : "POST",
    body,
    timeoutMs: 120000,
  }), { route, body });
  assert.equal(result.ok, true, `${route}: ${JSON.stringify(result.error)}`);
  return result.data;
}

async function main() {
  const root = path.resolve(__dirname, "../../..");
  const executable = path.resolve(process.argv[2] || path.join(root, "dist/desktop/win-unpacked/OGAS.exe"));
  assert.ok(fs.existsSync(executable), `Packaged executable missing: ${executable}`);
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-packaged-smoke-"));
  const userData = path.join(temporary, "user-data");
  const game = path.join(temporary, "game");
  fs.mkdirSync(userData, { recursive: true });
  fs.mkdirSync(path.join(game, "common/game_rules"), { recursive: true });
  fs.writeFileSync(path.join(game, "common/game_rules/smoke.txt"), "packaged_rule={always=yes}\n");
  fs.writeFileSync(path.join(userData, "desktop-settings.json"), JSON.stringify({
    schemaVersion: 1, setupComplete: true, session: {}, model: {}, modelApiKeyEncrypted: "",
  }));
  const environment = { ...process.env, OGAS_DESKTOP_HEADLESS: "1" };
  for (const key of ["OGAS_DESKTOP_TEST_MODE", "OGAS_DESKTOP_TEST_BACKEND", "OGAS_DESKTOP_USER_DATA", "OGAS_DESKTOP_SETTINGS_PATH", "IAG_CWTOOLS_BRIDGE", "IAG_PROJECT_ROOT", "PYTHONPATH"]) delete environment[key];
  environment.PATH = path.join(process.env.SystemRoot || "C:\\Windows", "System32");
  const app = await electron.launch({ executablePath: executable, args: [`--user-data-dir=${userData}`], env: environment, timeout: 45000 });
  const errors = [];
  try {
    const page = await app.firstWindow({ timeout: 30000 });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.waitForFunction(() => document.getElementById("backend-signal")?.dataset.state === "ready", null, { timeout: 45000 });
    const info = await page.evaluate(() => window.ogasDesktop.app.info());
    assert.equal(info.data.packaged, true);
    assert.equal(path.resolve(info.data.userData), userData);
    assert.equal(await page.evaluate(() => typeof window.require), "undefined");
    const initial = await request(page, "status");
    assert.equal(initial.session.write_allowed, false);
    await request(page, "settings", {
      session_id: "packaged-smoke", autonomy_enabled: false, passive_network: false,
      game_root: game, game_version: "4.5.2", enabled_mods: [], read_launcher_order: false,
    });
    for (const country_id of [0, 1]) await request(page, "empires", { country_id, name: `Smoke ${country_id}`, enabled: true });
    const military = await request(page, "military/0");
    assert.ok(Array.isArray(military.operations));
    assert.ok(military.map);
    const rules = await request(page, "rules/query", { query: "packaged_rule", limit: 10 });
    assert.equal(rules.package.status, "ready");
    assert.ok(rules.results.length > 0);
    const bundled = await page.evaluate(() => window.ogasDesktop.modules.bundled());
    assert.equal(bundled.ok, true);
    const module = bundled.data.find((value) => value.module_id === "galaxy_meeting");
    assert.ok(module, "Galaxy Meeting archive must be included");
    const install = await request(page, "modules", { action: "install", module_id: module.module_id, url: module.url, sha256: module.sha256 });
    let job = install.job;
    const deadline = Date.now() + 60000;
    while (["queued", "running"].includes(job.state) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 200));
      job = await request(page, `jobs/${job.job_id}`);
    }
    assert.equal(job.state, "completed", JSON.stringify(job));
    assert.equal(job.result.sha256, module.sha256);
    const restart = await page.evaluate(() => window.ogasDesktop.backend.restart());
    assert.equal(restart.ok, true, JSON.stringify(restart.error));
    const modules = await request(page, "modules");
    assert.equal(modules.modules.find((item) => item.module_id === "galaxy_meeting").loaded, true);
    await request(page, "settings", { diplomacy: {
      transport_mode: "offline", start_date: "2200.01.01",
      countries: [0, 1].map((country_id) => ({ country_id: String(country_id), display_name: `Smoke ${country_id}`, control: "admin" })),
    } });
    await request(page, "diplomacy/0");
    const commitment = await request(page, "diplomacy/0", {
      action: "commitment_record", counterparty_ids: ["1"], text: "Packaged persistence fixture",
      provenance: { kind: "explicit_treaty", reference: "packaged-smoke:local-fixture" },
      request_id: "00000000-0000-0000-0000-000000000041",
    });
    const secondRestart = await page.evaluate(() => window.ogasDesktop.backend.restart());
    assert.equal(secondRestart.ok, true, JSON.stringify(secondRestart.error));
    const restored = await request(page, "diplomacy/0");
    assert.ok(restored.commitments.some((item) => item.commitment_id === commitment.commitment_id));
    const finalStatus = await request(page, "status");
    assert.equal(finalStatus.session.write_allowed, false);
    assert.deepEqual(errors, []);
    const evidence = {
      evidence_level: "real_packaged_component_integration_with_offline_business_data",
      status: "passed", version: info.data.version, sdk_path_removed: true,
      military_loaded: true, cwtools_query_results: rules.results.length,
      optional_module_sha256: module.sha256, backend_restarts: 2,
      diplomacy_commitment_recovered: true, game_commands: 0, model_calls: 0, matrix_messages: 0,
      binary_sha256: Object.fromEntries(["resources/app.asar", "resources/backend/ogas-platform-backend.exe"].map((relative) => [relative, crypto.createHash("sha256").update(fs.readFileSync(path.join(path.dirname(executable), relative))).digest("hex")])),
    };
    const output = path.join(__dirname, "output");
    fs.mkdirSync(output, { recursive: true });
    fs.writeFileSync(path.join(output, "packaged-smoke.json"), JSON.stringify(evidence, null, 2) + "\n");
    console.log(JSON.stringify(evidence));
  } finally {
    await app.close();
    // This is the exact freshly created temporary directory, never user data.
    assert.equal(path.dirname(path.resolve(temporary)), path.resolve(os.tmpdir()));
    assert.ok(path.basename(temporary).startsWith("ogas-packaged-smoke-"));
    fs.rmSync(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
