"use strict";

// Real Electron + real platform backend. Synthetic save, isolated user data;
// no model credentials, native endpoint, game connection, or execution request.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { _electron: electron } = require("playwright-core");
const { verifyBackendHandoff, settleView } = require('./verify-backend-handoff');

// page.waitForFunction does not await an async predicate: the pending Promise counts as truthy
// and it returns at once (observed with the packaged app while the backend was still "starting").
async function backendReady(page, timeout = 120000) {
  const deadline = Date.now() + timeout;
  for (let phase; (phase = await page.evaluate(async () => (await window.ogasDesktop?.backend.state())?.phase)) !== "ready";) {
    assert.ok(Date.now() < deadline, `backend not ready after ${timeout} ms (phase ${phase})`);
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
}

async function assertPlayerLanguage(page, locale) {
  const settings = await page.evaluate(() => window.ogasDesktop.backend.request({ path: "/api/platform/settings" }));
  assert.equal(settings.ok, true);
  assert.equal(settings.data.player_language, locale);
}

async function run({ executablePath, locale = "en", verifyLocaleSwitch = false } = {}) {
  const desktop = path.resolve(__dirname, "..");
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-bridge-smoke-"));
  const output = path.join(__dirname, "output", `bridge-${executablePath ? "packaged" : "source"}-${locale}-${Date.now()}`);
  fs.mkdirSync(output, { recursive: true });
  const python = process.env.OGAS_PYTHON || "python";
  const saves = path.join(temporary, "saves");
  execFileSync(python, [path.join(desktop, "tools/make_fixture_save.py"), saves, "--war"], { encoding: "utf8" });
  const project = path.resolve(desktop, '../..');
  // A synthetic installation: the seeded settings point here, and Steam discovery falls back to
  // the profile and ProgramFiles, which are temporary too, so the real Steam / game / Stellaris
  // user directories are never detected or read by the seed or the backend under test.
  const world = path.join(temporary, "world");
  for (const dir of ["game", "steam", "user", "runtime", "ProgramFiles", "ProgramFiles(x86)"]) fs.mkdirSync(path.join(world, dir), { recursive: true });
  fs.writeFileSync(path.join(world, "game", "launcher-settings.json"), JSON.stringify({ version: "Synthetic Fixture v4.5.4", rawVersion: "v4.5.4", distPlatform: "synthetic" }));
  const isolated = { HOME: temporary, USERPROFILE: temporary, ProgramFiles: path.join(world, "ProgramFiles"), "ProgramFiles(x86)": path.join(world, "ProgramFiles(x86)") };
  execFileSync(python, [path.join(desktop, 'tests/fixtures/seed_bridge_state.py'), path.join(temporary, 'platform-data'), saves, world], {
    cwd: project, encoding: 'utf8', env: { ...process.env, ...isolated, PYTHONPATH: [project, path.join(project, 'src'), path.join(project, 'modules/galaxy_meeting')].join(path.delimiter) },
  });
  fs.writeFileSync(path.join(temporary, "bridge-preferences.json"), JSON.stringify({ locale, cinematic: { skip: !verifyLocaleSwitch }, overlay: { enabled: false } }));
  const env = { ...process.env, OGAS_PYTHON: python, OGAS_SAVE_ROOTS: saves, ...isolated };
  for (const key of ["ELECTRON_RUN_AS_NODE", "OGAS_DESKTOP_TEST_MODE", "OGAS_DESKTOP_TEST_BACKEND", "OGAS_DESKTOP_USER_DATA", "OGAS_DESKTOP_SETTINGS_PATH", "OGAS_DESKTOP_OVERLAY", "OGAS_DESKTOP_HEADLESS"]) delete env[key];
  const report = { packaged: Boolean(executablePath), locale, temporary, output, errors: [], checks: [] };
  const app = await electron.launch({ executablePath, cwd: desktop,
    args: [...(executablePath ? [] : ["."]), `--user-data-dir=${temporary}`], env, timeout: 60000 });
  const owned = app.process();
  let page;
  try {
    page = await app.firstWindow();
    page.setDefaultTimeout(45000);
    page.on("pageerror", (error) => report.errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") report.errors.push(message.text()); });
    await backendReady(page);
    assert.equal(page.url(), "ogas://app/index.html");
    assert.equal(await page.evaluate(() => typeof require), "undefined");
    assert.equal(await page.evaluate(() => typeof process), "undefined");
    assert.equal(await page.evaluate(() => Object.hasOwn(window.ogasDesktop, "token")), false);
    const info = await page.evaluate(() => window.ogasDesktop.app.info());
    assert.equal(info.data.packaged, Boolean(executablePath));
    report.versions = await app.evaluate(() => process.versions);
    assert.equal(path.resolve(info.data.userData), temporary);
    report.checks.push("Bridge origin; sandbox; isolated real backend; no renderer token");
    await page.waitForFunction((locale) => document.documentElement.lang === locale, locale);
    if (verifyLocaleSwitch) {
      await page.screenshot({ path: path.join(output, "login-zh.png"), fullPage: true });
      await page.evaluate(() => {
        window.__startupText = new Set();
        window.__startupObserver = new MutationObserver(() => {
          for (const el of document.querySelectorAll('.term-line')) window.__startupText.add(el.textContent);
        });
        window.__startupObserver.observe(document.body, { subtree: true, characterData: true, childList: true });
      });
    }
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord  #0" }).click();
    await page.waitForSelector("#app .rail");
    await page.waitForFunction(() => window.__ogasBridge?.store.get("link")?.state === "observing");
    await page.waitForFunction(() => !document.querySelector('.term'), null, { timeout: 120000 });
    if (verifyLocaleSwitch) {
      report.startupText = await page.evaluate(() => { window.__startupObserver.disconnect(); return [...window.__startupText]; });
      assert.ok(report.startupText.some(text => text.includes("OGAS 中央计算机")));
      assert.ok(report.startupText.some(text => text.includes("平台后端")));
      report.checks.push("Chinese startup animation and real subsystem labels");
    }
    assert.equal(await page.evaluate(() => window.__ogasBridge.identity.country_id), 0);
    await assertPlayerLanguage(page, locale);
    report.checks.push("UI save discovery, inspection, human identity confirmation, observing-only link");
    const overview = await page.evaluate(() => window.ogasDesktop.backend.request({ path: "/api/platform/bridge/overview" }));
    assert.equal(overview.ok, true);
    assert.equal(overview.data.economy.colonies, 6);
    assert.equal(overview.data.territory.colonies, 6);
    assert.equal(overview.data.economy.pops, null);
    report.colonies = { economy: overview.data.economy.colonies, territory: overview.data.territory.colonies };
    report.checks.push("sparse fixture: both overview colony totals use ownership, not economic detail coverage");
    for (const route of ["overview", "command", "military", "diplomacy", "modules", "settings"]) {
      await page.evaluate((route) => { location.hash = `#/${route}`; }, route);
      await page.waitForFunction((route) => document.querySelector(`.rail [data-page="${route}"]`)?.getAttribute("aria-current") === "page", route);
      await page.waitForFunction(() => document.querySelector("#viewport > :not([hidden])")?.textContent.trim().length > 30);
      await settleView(page);
      await page.screenshot({ path: path.join(output, `${route}.png`), fullPage: true });
      if (verifyLocaleSwitch) {
        const expected = { overview: "总览", command: "AI 指挥", military: "军事", diplomacy: "外交", modules: "模块", settings: "设置" };
        assert.equal((await page.locator(`.rail [data-page="${route}"]`).innerText()).trim(), expected[route]);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `${route}: viewport must not overflow`);
        if (route === 'overview') {
          const labels = await page.locator('.dept .nm').allTextContents();
          assert.deepEqual(labels, ['最高领袖', '经济与内政', '外交', '军事']);
        }
      }
      report.checks.push(`route:${route}`);
    }
    await verifyBackendHandoff(page, report);
    report.display = await app.evaluate(({ screen }) => { const d = screen.getPrimaryDisplay(); return { workArea: d.workAreaSize, size: d.size, scale: d.scaleFactor }; });
    for (const [width, height] of [[1366, 768], [1920, 1080]]) {
      await app.evaluate(({ BrowserWindow }, size) => {
        BrowserWindow.getAllWindows().find(w => !w.isDestroyed() && w.webContents.getURL().includes('index.html')).setContentSize(...size);
      }, [width, height]);
      await page.waitForFunction(width => innerWidth === width, width);
      for (const route of ['overview', 'command/diplomacy', 'diplomacy/politics', 'settings/empires']) {
        await page.evaluate(route => { location.hash = `#/${route}`; }, route);
        await page.waitForFunction(route => document.querySelector(`#page-${route.split('/')[0]}`)?.hidden === false, route);
        await settleView(page);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `${route}: ${width}px overflow`);
        await page.screenshot({ path: path.join(output, `${route.replace('/', '-')}-${width}.png`), fullPage: true });
      }
      report.checks.push(`desktop ${width}x${height}: overview, plans, politics, four-role settings without horizontal overflow`);
    }
    if (verifyLocaleSwitch) {
      for (const section of ['startup', 'sound', 'notifications', 'overlay', 'performance', 'language', 'empires', 'session', 'diplomacy', 'advanced']) {
        await page.evaluate(section => { location.hash = `#/settings/${section}`; }, section);
        await page.waitForFunction(section => document.querySelector(`.set-nav a[href="#/settings/${section}"]`)?.getAttribute('aria-current') === 'page', section);
        await page.screenshot({ path: path.join(output, `settings-${section}.png`), fullPage: true });
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, section);
      }
      await page.getByRole('button', { name: '事件中心', exact: true }).click();
      await page.waitForSelector('.events-sheet.open');
      await page.locator('.events-sheet').evaluate(async el => {
        await Promise.all(el.getAnimations().map(animation => animation.finished.catch(() => {})));
      });
      assert.ok((await page.locator('.events-sheet').innerText()).includes('帝国身份已确认'));
      await page.screenshot({ path: path.join(output, 'notifications-zh.png'), fullPage: true });
      await page.locator('.events-sheet').getByRole('button', { name: '关闭', exact: true }).click();
      report.checks.push('Chinese settings sections, department labels and backend event notifications');
    }
    for (const theme of ["blue-white-star", "yellow-star", "black-hole"]) {
      const result = await page.evaluate((id) => window.__ogasBridge.applyThemeById(id), theme);
      assert.equal(result.ok, true, JSON.stringify(result));
      report.checks.push(`theme:${theme}`);
    }
    const overlayCreated = app.waitForEvent("window");
    const configured = await page.evaluate(() => window.ogasDesktop.overlay.configure({ enabled: true, hotkey: "" }));
    assert.equal(configured.ok, true);
    const overlay = await overlayCreated;
    overlay.on("pageerror", (error) => report.errors.push(`overlay: ${error.message}`));
    await overlay.waitForLoadState("domcontentloaded");
    assert.equal(overlay.url(), "ogas://app/overlay.html");
    await overlay.waitForSelector(".beacon");
    await overlay.waitForFunction((locale) => document.documentElement.lang === locale, locale);
    const expanded = await page.evaluate(() => window.ogasDesktop.overlay.setExpanded(true));
    assert.equal(expanded.data.expanded, true);
    assert.equal(await overlay.evaluate(() => typeof require), "undefined");
    await overlay.screenshot({ path: path.join(output, "overlay.png") });
    if (verifyLocaleSwitch) {
      assert.ok((await overlay.locator("body").innerText()).includes("通讯"));
      assert.deepEqual(await page.evaluate(() => window.__ogasBridge.i18n.missing()), [], 'all visited Chinese pages have catalog entries');
      await page.evaluate(() => { location.hash = '#/settings/language'; });
      // The input is destroyed by the intentional reload; assert the new UI,
      // not the old radio's checked state after navigation.
      await page.getByLabel('English', { exact: true }).click({ noWaitAfter: true });
      await page.waitForFunction(() => document.documentElement.lang === 'en' && Boolean(window.__ogasBridge));
      await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
      await page.waitForSelector("#app .rail");
      assert.equal((await page.locator('.rail [data-page="overview"]').textContent()).trim(), 'Overview');
      await assertPlayerLanguage(page, 'en');
      assert.equal(await page.locator('.term-progress').count(), 0, 'language reload does not replay startup');
      await page.waitForFunction(() => document.querySelector('.set-content h2')?.textContent === 'Language');
      assert.equal(await page.getByLabel('English', { exact: true }).isChecked(), true);
      await page.waitForFunction(() => getComputedStyle(document.querySelector('#page-settings')).opacity === '1');
      await page.screenshot({ path: path.join(output, 'switched-en.png'), fullPage: true });
      await page.evaluate(() => window.ogasDesktop.overlay.setExpanded(false));
      await page.evaluate(() => window.ogasDesktop.overlay.setExpanded(true));
      await overlay.waitForFunction(() => document.documentElement.lang === 'en');
      await page.evaluate(() => { location.hash = '#/settings/language'; });
      await page.getByLabel('简体中文', { exact: true }).click({ noWaitAfter: true });
      await page.waitForFunction(() => document.documentElement.lang === 'zh-CN' && Boolean(window.__ogasBridge));
      await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
      await page.waitForSelector("#app .rail");
      await page.evaluate(() => window.ogasDesktop.overlay.setExpanded(false));
      await page.evaluate(() => window.ogasDesktop.overlay.setExpanded(true));
      await overlay.waitForFunction(() => document.documentElement.lang === 'zh-CN');
      assert.equal((await page.locator('.rail [data-page="overview"]').innerText()).trim(), '总览');
      await assertPlayerLanguage(page, 'zh-CN');
      await page.waitForFunction(() => document.querySelector('.set-content h2')?.textContent === '语言');
      assert.equal(await page.getByLabel('简体中文', { exact: true }).isChecked(), true);
      await page.waitForFunction(() => getComputedStyle(document.querySelector('#page-settings')).opacity === '1');
      await page.screenshot({ path: path.join(output, 'switched-back-zh.png'), fullPage: true });
      report.checks.push('Settings language switch Chinese -> English -> Chinese; Overlay follows; no cinematic replay');
      report.missingMessages = await page.evaluate(() => window.__ogasBridge.i18n.missing());
      assert.deepEqual(report.missingMessages, []);
    }
    await page.evaluate(() => window.ogasDesktop.overlay.configure({ enabled: false }));
    report.checks.push("real transparent overlay window, expand/collapse, sandbox");
    const backendState = await page.evaluate(() => window.ogasDesktop.backend.state());
    report.backend = backendState;
    const restarted = await page.evaluate(() => window.ogasDesktop.backend.restart());
    assert.equal(restarted.ok, true);
    await page.reload();
    await page.waitForSelector("button.term-opt");
    report.resumeDiagnostics = await page.evaluate(async () => ({
      body: document.body.innerText.slice(0, 600),
      identity: await window.ogasDesktop.backend.request({ path: "/api/platform/identity" }),
      status: (await window.ogasDesktop.backend.request({ path: "/api/platform/status" }))?.data?.errors,
    }));
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
    await page.waitForSelector("#app .rail");
    assert.equal(await page.evaluate(() => window.__ogasBridge.identity.country_id), 0);
    await page.waitForFunction(() => window.__ogasBridge?.store.get("link")?.state === "observing");
    const state = await page.evaluate(() => window.ogasDesktop.backend.request({ path: "/api/platform/status" }));
    assert.equal(state.ok, true, JSON.stringify(state));
    assert.equal(state.data.session.write_allowed, false);
    report.checks.push("backend restart, persisted identity resume, no native write authority");
    assert.deepEqual(report.errors, []);
    report.passed = true;
  } catch (error) {
    report.failure = error.stack;
    if (page && !page.isClosed()) {
      report.body = await page.locator("body").innerText().catch(() => "unavailable");
      await page.screenshot({ path: path.join(output, "failure.png") }).catch(() => {});
    }
    throw error;
  } finally {
    await app.close();
    report.electronExited = owned.exitCode !== null || owned.signalCode !== null;
    report.remainingOwnedProcesses = JSON.parse(execFileSync(python, ["-c",
      "import json,psutil,sys; print(json.dumps([{'pid':p.pid,'name':p.info['name']} for p in psutil.process_iter(['name','cmdline']) if p.pid != psutil.Process().pid and any(sys.argv[1] in arg for arg in (p.info['cmdline'] or []))]))",
      temporary], { encoding: "utf8" }));
    fs.writeFileSync(path.join(output, "report.json"), JSON.stringify(report, null, 2));
    console.log(JSON.stringify({ output, passed: report.passed || false, checks: report.checks, electronExited: report.electronExited }));
    assert.deepEqual(report.remainingOwnedProcesses, [], "Test-owned Electron/backend processes must exit");
  }
}
module.exports = { run };
