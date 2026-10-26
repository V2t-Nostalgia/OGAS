#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");

async function main() {
  const desktop = path.resolve(__dirname, "..");
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-desktop-smoke-"));
  const settingsPath = path.join(temporary, "desktop-settings.json");
  const output = path.join(__dirname, "output");
  fs.mkdirSync(output, { recursive: true });
  fs.writeFileSync(settingsPath, JSON.stringify({
    schemaVersion: 1,
    setupComplete: true,
    session: {
      session_id: "desktop-fixture",
      name: "Astra Research Session",
      save_path: "C:\\fixtures\\Astra 2205.sav",
      save_directory: "C:\\fixtures\\saves",
      game_root: "C:\\fixtures\\Stellaris",
      native_endpoint: "http://127.0.0.1:26101",
    },
    model: { base_url: "https://models.example.invalid/v1", model: "model-a", provider: "openai", transport: "responses" },
    modelApiKeyEncrypted: "",
  }, null, 2));

  const app = await electron.launch({
    cwd: desktop,
    args: ["."],
    env: {
      ...process.env,
      OGAS_DESKTOP_TEST_MODE: "1",
      OGAS_DESKTOP_HEADLESS: "1",
      OGAS_DESKTOP_TEST_BACKEND: path.join(__dirname, "fixtures", "fake_backend.js"),
      OGAS_DESKTOP_USER_DATA: temporary,
      OGAS_DESKTOP_SETTINGS_PATH: settingsPath,
    },
    timeout: 30_000,
  });
  const errors = [];
  try {
    const page = await app.firstWindow({ timeout: 30_000 });
    page.setDefaultTimeout(15_000);
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });
    await page.waitForSelector(".app-shell", { timeout: 20_000 });
    await page.waitForFunction(() => document.getElementById("backend-signal")?.dataset.state === "ready", null, { timeout: 20_000 });
    await page.waitForFunction(() => document.body.innerText.includes("Astra Research Session"), null, { timeout: 20_000 });
    assert.equal(await page.evaluate(() => typeof window.require), "undefined");
    assert.equal(await page.evaluate(() => typeof process), "undefined");
    assert.equal(await page.evaluate(() => typeof window.ogasDesktop.backend.request), "function");
    assert.equal(await page.evaluate(() => Object.hasOwn(window.ogasDesktop, "token")), false);
    await page.check("#manage-player");
    assert.equal(await page.locator("[data-ai-country]").count(), 6);
    for (const id of [2, 3, 4, 5, 6, 7]) await page.check(`[data-ai-country="${id}"]`);
    await page.click("#apply-empire-selection");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("托管范围已更新"), null, { timeout: 10_000 });
    try {
      await page.waitForFunction(() => /7 selected/i.test(document.body.innerText), null, { timeout: 10_000 });
    } catch (error) {
      process.stderr.write(`Selection did not refresh.\nBody:\n${await page.locator("body").innerText()}\nErrors:\n${errors.join("\n")}\n`);
      throw error;
    }
    await page.click("#overview-reload-save");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("存档已重载"), null, { timeout: 10_000 });
    await page.click("#overview-connect");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("游戏会话连接完成"), null, { timeout: 10_000 });
    await page.screenshot({ path: path.join(output, "smoke-overview.png"), fullPage: true });

    await page.click('[data-route="empires"]');
    try {
      await page.waitForSelector('[data-role-card="coordinator"]', { timeout: 20_000 });
    } catch (error) {
      process.stderr.write(`Empire view failed to render.\nBody:\n${await page.locator("body").innerText()}\nErrors:\n${errors.join("\n")}\n`);
      throw error;
    }
    assert.equal(await page.locator("[data-expert-card]").count(), 3);
    assert.ok((await page.locator('[data-role-card="coordinator"]').innerText()).includes("HIMA 协调器"));
    await page.screenshot({ path: path.join(output, "smoke-empires.png"), fullPage: true });
    await page.click('[data-tab="chat"]');
    await page.waitForSelector("#chat-form");
    const roleValues = await page.locator("#chat-role option").evaluateAll((nodes) => nodes.map((node) => node.value));
    assert.deepEqual(roleValues, ["supreme_leader", "economy", "diplomacy", "military"]);
    assert.ok((await page.locator("#empire-chat-log").innerText()).includes("Fleet readiness"));
    await page.fill("#chat-message", "Assess the northern frontier.");
    await page.click("#chat-send");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("部门已接受指令"), null, { timeout: 10_000 });
    await page.waitForFunction(() => document.getElementById("empire-chat-log")?.innerText.includes("Assess the northern frontier."), null, { timeout: 10_000 });

    await page.click('[data-tab="plans"]');
    try {
      await page.waitForFunction(() => document.body.innerText.includes("Stabilize the energy grid"), null, { timeout: 10_000 });
    } catch (error) {
      process.stderr.write(`Plans failed to render.\nBody:\n${await page.locator("body").innerText()}\nErrors:\n${errors.join("\n")}\n`);
      throw error;
    }
    assert.equal(await page.locator("#plan-form").count(), 0);
    assert.ok((await page.locator("#empire-tab-content").innerText()).includes("计划由部门生成"));

    await page.click('[data-route="military"]');
    await page.waitForSelector("#galaxy-map .galaxy-node");
    assert.equal(await page.locator("#galaxy-map .galaxy-node").count(), 24);
    assert.equal(await page.locator("#galaxy-map .operation-ribbon").count(), 1);
    assert.equal(await page.locator("#galaxy-map .operation-spearhead").count(), 1);
    assert.equal(await page.locator("#galaxy-map .objective-front").count(), 1);
    assert.equal(await page.locator("#galaxy-map .operation-chevron").count() >= 1, true);
    assert.equal(await page.locator("#galaxy-map .curve-handle").count(), 1);
    assert.ok((await page.locator("#galaxy-map").innerText()).includes("Beta"));
    assert.ok((await page.locator("#route-editor").innerText()).includes("AXIS"));
    assert.ok((await page.locator("#group-editor").innerText()).includes("FORMATION EDITOR"));
    const focusedBox = await page.locator("#galaxy-map svg").getAttribute("viewBox");
    await page.click("#map-fit-galaxy");
    assert.equal(await page.locator("#map-zoom").innerText(), "100%");
    await page.click("#map-zoom-in");
    assert.equal(await page.locator("#map-zoom").innerText(), "130%");
    await page.click("#map-fit-operation");
    assert.equal(await page.locator("#galaxy-map svg").getAttribute("viewBox"), focusedBox);
    const beforePan = await page.locator("#galaxy-map svg").getAttribute("viewBox");
    const mapBox = await page.locator("#galaxy-map").boundingBox();
    await page.mouse.move(mapBox.x + 12, mapBox.y + 12);
    await page.mouse.down();
    await page.mouse.move(mapBox.x + 52, mapBox.y + 38, { steps: 4 });
    await page.mouse.up();
    assert.notEqual(await page.locator("#galaxy-map svg").getAttribute("viewBox"), beforePan);
    await page.click("#map-fit-operation");
    const actualBefore = await page.locator("#galaxy-map .actual-hop-route").getAttribute("d");
    const operationBefore = await page.locator("#galaxy-map .operation-ribbon").getAttribute("d");
    const handle = await page.locator("#galaxy-map .curve-handle").boundingBox();
    assert.ok(handle);
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + 42, handle.y + 28, { steps: 8 });
    await page.mouse.up();
    assert.notEqual(await page.locator("#galaxy-map .operation-ribbon").getAttribute("d"), operationBefore);
    assert.equal(await page.locator("#galaxy-map .actual-hop-route").getAttribute("d"), actualBefore);
    const hoverPoint = await page.locator("#galaxy-map .operation-ribbon").evaluate((path) => {
      const point = path.getPointAtLength(path.getTotalLength() * 0.28);
      const matrix = path.getScreenCTM();
      return { x: point.x * matrix.a + point.y * matrix.c + matrix.e, y: point.x * matrix.b + point.y * matrix.d + matrix.f };
    });
    await page.mouse.move(hoverPoint.x, hoverPoint.y);
    await page.waitForTimeout(100);
    const hoverOpacity = await page.locator("#galaxy-map .operation-ribbon").evaluate((path) => parseFloat(getComputedStyle(path).fillOpacity));
    assert.ok(hoverOpacity >= 0.43);
    await page.locator("#galaxy-map").screenshot({ path: path.join(output, "smoke-military-map.png") });
    await page.selectOption("#edit-group-formation", "1");
    await page.click("#apply-group-edit");
    try {
      await page.waitForFunction(() => document.getElementById("group-edit-state")?.textContent.includes("已暂存"), null, { timeout: 5_000 });
    } catch (error) {
      process.stderr.write(`Group edit did not apply.\nGroup editor:\n${await page.locator("#group-editor").innerText()}\nErrors:\n${errors.join("\n")}\n`);
      throw error;
    }
    await page.click("#save-operation");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("作战操作已提交"), null, { timeout: 10_000 });

    await page.click('[data-route="diplomacy"]');
    await page.waitForSelector("#diplomacy-note-form");
    assert.equal(await page.locator('#diplomacy-note-form select[name="recipients"]').count(), 1);
    await page.waitForSelector('#meeting-request-form select[name="urgency"]');
    assert.equal(await page.locator("#draft-form").isVisible(), true);
    await page.selectOption('#diplomacy-note-form select[name="recipients"]', ["2"]);
    await page.fill('#diplomacy-note-form input[name="subject"]', "Bilateral consultation");
    await page.fill('#diplomacy-note-form textarea[name="content"]', "Please review our proposal.");
    await page.click('#diplomacy-note-form button[type="submit"]');
    await page.waitForSelector('#diplomacy-confirm[open]');
    assert.ok((await page.locator('#diplomacy-confirm pre').innerText()).includes("Bilateral consultation"));
    await page.click('#diplomacy-confirm [data-confirm="yes"]');
    await page.waitForSelector('#diplomacy-confirm:not([open])', { state: 'attached' });
    assert.equal(await page.locator('#diplomacy-error').innerText(), "");

    await page.click('[data-route="modules"]');
    await page.waitForFunction(() => document.body.innerText.includes("galaxy_meeting"), null, { timeout: 10_000 });
    assert.ok((await page.locator("body").innerText()).includes("需要重启加载"));
    const checksum = "c".repeat(64);
    await page.fill("#module-install-url", "https://modules.example.invalid/galaxy-meeting.zip");
    await page.fill("#module-install-sha256", checksum);
    await page.click("#module-install-submit");
    await page.waitForFunction(() => document.getElementById("toast-region")?.innerText.includes("模块已安装"), null, { timeout: 10_000 });
    await page.screenshot({ path: path.join(output, "smoke-modules.png"), fullPage: true });

    await page.click('[data-route="rules"]');
    await page.waitForSelector("#rules-query");
    await page.fill("#rules-query", "energy technology");
    await page.click("#rules-submit");
    await page.waitForFunction(() => document.body.innerText.includes("Test technology"), null, { timeout: 10_000 });
    assert.ok((await page.locator("#rules-results").innerText()).includes("common/technology.txt"));

    await page.click('[data-route="settings"]');
    await page.waitForSelector("#platform-settings-json");
    assert.equal(await page.locator("#platform-headless-session").count(), 1);
    assert.equal(await page.locator("#platform-passive-network").count(), 1);
    const settingsText = await page.locator("#platform-settings-json").inputValue();
    assert.ok(settingsText.includes("[REDACTED SECRET]"));
    assert.equal(settingsText.includes("never-render-this"), false);
    assert.ok((await page.locator("body").innerText()).includes("尚未验证"));

    await page.screenshot({ path: path.join(output, "smoke-settings.png"), fullPage: true });
    await page.click('[data-route="military"]');
    await page.waitForSelector("#galaxy-map .galaxy-node");
    await page.screenshot({ path: path.join(output, "smoke-military.png"), fullPage: true });

    await page.click("#restart-button");
    await page.waitForFunction(() => document.getElementById("backend-signal")?.dataset.state === "ready", null, { timeout: 20_000 });
    assert.ok((await page.locator("#toast-region").innerText()).includes("后端已重启"));

    assert.deepEqual(errors, []);
    process.stdout.write(`Electron smoke passed; screenshots: ${output}\n`);
  } catch (error) {
    process.stderr.write(`Smoke failure before cleanup: ${error.stack || error}\n`);
    throw error;
  } finally {
    await Promise.race([
      app.close(),
      new Promise(resolve => { const timer = setTimeout(() => { app.process().kill(); resolve(); }, 5000); timer.unref(); }),
    ]);
    assert.equal(path.dirname(path.resolve(temporary)), path.resolve(os.tmpdir()));
    assert.ok(path.basename(temporary).startsWith("ogas-desktop-smoke-"));
    fs.rmSync(temporary, { recursive: true, force: true });
  }
}

main().catch((error) => {
  process.stderr.write(`${error.stack || error}\n`);
  process.exitCode = 1;
});
