"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const zlib = require("node:zlib");

const { PackError, PackManager, readZip, validateManifest } = require("../src/packs");
const { PreferencesStore } = require("../src/preferences-store");
const { createProtocolHandler, resolveRequest } = require("../src/app-protocol");
const { OverlayController, beaconBounds, panelBounds } = require("../src/overlay-window");

function temporary() {
  return fs.mkdtempSync(path.join(process.env.OGAS_TEST_TMP || os.tmpdir(), "ogas-desktop-"));
}

function manifest(kind, id, extra = {}) {
  return { format: "ogas-pack/1", kind, id, name: `Pack ${id}`, version: "1.0.0", entry: `${kind}.json`, ...extra };
}

function writePack(root, kind, id, files = {}) {
  const directory = path.join(root, id);
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "manifest.json"), JSON.stringify(manifest(kind, id)));
  fs.writeFileSync(path.join(directory, `${kind}.json`), "{}");
  for (const [name, content] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(directory, name)), { recursive: true });
    fs.writeFileSync(path.join(directory, name), content);
  }
  return directory;
}

// Minimal ZIP writer for tests (deflate entries + central directory).
function zip(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const [name, content] of Object.entries(entries)) {
    const data = Buffer.from(content);
    const compressed = zlib.deflateRawSync(data);
    const nameBuffer = Buffer.from(name);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBuffer.length, 26);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(nameBuffer.length, 28);
    central.writeUInt32LE(offset, 42);
    locals.push(local, nameBuffer, compressed);
    centrals.push(central, nameBuffer);
    offset += 30 + nameBuffer.length + compressed.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(Object.keys(entries).length, 8);
  end.writeUInt16LE(Object.keys(entries).length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

test("manifest validation rejects foreign formats, bad ids and unsafe entries", () => {
  assert.equal(validateManifest(manifest("theme", "blue-white-star")).entry, "theme.json");
  assert.throws(() => validateManifest({ ...manifest("theme", "x1y"), format: "other" }), PackError);
  assert.throws(() => validateManifest(manifest("theme", "Bad_Id")), PackError);
  assert.throws(() => validateManifest(manifest("theme", "good-id", { entry: "../escape.json" })), PackError);
  assert.throws(() => validateManifest(manifest("theme", "good-id", { entry: "theme.js" })), PackError);
  assert.throws(() => validateManifest(manifest("cinematic", "good-id"), "theme"), /Expected a theme pack/);
});

test("packs list builtin and user packs with origin-relative base URLs", () => {
  const root = temporary();
  writePack(path.join(root, "builtin", "themes"), "theme", "yellow-star");
  writePack(path.join(root, "user", "themes"), "theme", "nebula-glass");
  writePack(path.join(root, "user", "themes"), "theme", "yellow-star"); // shadowed by builtin
  fs.mkdirSync(path.join(root, "user", "cinematics", "broken-pack"), { recursive: true });
  const packs = new PackManager({ builtinRoot: path.join(root, "builtin"), userRoot: path.join(root, "user") });
  const listed = packs.list();
  assert.deepEqual(listed.themes.map((p) => [p.id, p.source, p.base_url]), [
    ["yellow-star", "builtin", "packs/themes/yellow-star/"],
    ["nebula-glass", "user", "user-packs/themes/nebula-glass/"],
  ]);
  assert.equal(listed.cinematics[0].id, "broken-pack");
  assert.match(listed.cinematics[0].error, /manifest/);
});

test("pack install accepts a wrapped zip, drops scripts, and removal is user-only", () => {
  const root = temporary();
  fs.mkdirSync(path.join(root, "builtin", "themes", "black-hole"), { recursive: true });
  const packs = new PackManager({ builtinRoot: path.join(root, "builtin"), userRoot: path.join(root, "user") });
  const archive = path.join(root, "pack.zip");
  fs.writeFileSync(archive, zip({
    "aurora/manifest.json": JSON.stringify(manifest("theme", "aurora")),
    "aurora/theme.json": "{\"tokens\":{}}",
    "aurora/art/glow.png": "png",
    "aurora/evil.js": "alert(1)",
  }));
  const installed = packs.install("theme", archive);
  assert.equal(installed.id, "aurora");
  assert.equal(installed.source, "user");
  const directory = path.join(root, "user", "themes", "aurora");
  assert.ok(fs.existsSync(path.join(directory, "art", "glow.png")));
  assert.ok(!fs.existsSync(path.join(directory, "evil.js")));
  assert.equal(fs.readdirSync(path.join(root, "user")).filter((n) => n.startsWith(".staging")).length, 0);
  assert.throws(() => packs.install("cinematic", archive), /Expected a cinematic pack/);
  fs.writeFileSync(archive, zip({ "manifest.json": JSON.stringify(manifest("theme", "black-hole")), "theme.json": "{}" }));
  assert.throws(() => packs.install("theme", archive), /builtin/);
  fs.writeFileSync(archive, zip({ "../manifest.json": "{}" }));
  assert.throws(() => packs.install("theme", archive), /unsafe path/);
  assert.throws(() => packs.remove("theme", "black-hole"), /community packs/);
  assert.deepEqual(packs.remove("theme", "aurora"), { kind: "theme", id: "aurora", removed: true });
  assert.equal(readZip(zip({ "a.txt": "hello" }))[0].data.toString(), "hello");
});

test("protocol serves the web root and user packs, never traversal or scripts from packs", async () => {
  const root = temporary();
  const web = path.join(root, "web");
  fs.mkdirSync(path.join(web, "js"), { recursive: true });
  fs.writeFileSync(path.join(web, "index.html"), "<!doctype html><title>x</title>");
  fs.writeFileSync(path.join(web, "js", "app.js"), "export {}");
  writePack(path.join(root, "user", "themes"), "theme", "aurora", { "x.js": "alert(1)", "glow.png": "png" });
  const packs = new PackManager({ builtinRoot: path.join(web, "packs"), userRoot: path.join(root, "user") });
  const options = { webRoot: web, packs };
  assert.equal(resolveRequest("ogas://app/", options).file, path.join(web, "index.html"));
  assert.match(resolveRequest("ogas://app/index.html", options).headers["Content-Security-Policy"], /script-src 'self'/);
  assert.equal(resolveRequest("ogas://app/js/app.js", options).type, "text/javascript; charset=utf-8");
  // URL parsing removes dot segments, so ".." can only land inside the root.
  assert.equal(resolveRequest("ogas://app/../secret.txt", options).file, path.join(web, "secret.txt"));
  assert.equal(resolveRequest("ogas://app/%2e%2e/%2e%2e/etc/passwd", options), null);
  assert.equal(resolveRequest("ogas://other/index.html", options), null);
  assert.equal(resolveRequest("ogas://app/user-packs/themes/aurora/x.js", options), null);
  const png = resolveRequest("ogas://app/user-packs/themes/aurora/glow.png", options);
  assert.equal(png.headers["Content-Security-Policy"], "script-src 'none'");
  const handler = createProtocolHandler(options);
  const response = await handler({ url: "ogas://app/index.html" });
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-security-policy"), /default-src 'self'/);
  assert.equal((await handler({ url: "ogas://app/missing.html" })).status, 404);
});

test("preferences merge patches, delete with null and cap their size", () => {
  const store = new PreferencesStore(path.join(temporary(), "prefs.json"));
  store.load();
  store.set({ theme: { id: "black-hole" }, overlay: { corner: "bottom-left" } });
  store.set({ theme: { volume: 0.4 }, overlay: { hotkey: "Alt+O" } });
  assert.deepEqual(store.get().theme, { id: "black-hole", volume: 0.4 });
  assert.equal(store.overlay().corner, "bottom-left");
  assert.equal(store.overlay().hotkey, "Alt+O");
  store.set({ theme: null, __proto__: { polluted: true } });
  assert.equal(store.get().theme, undefined);
  assert.equal({}.polluted, undefined);
  store.set({ overlay: { corner: "middle" } });
  assert.equal(store.overlay().corner, "top-right");
  assert.throws(() => store.set({ blob: "x".repeat(70_000) }), /64 KiB/);
  const reloaded = new PreferencesStore(store.filePath);
  assert.equal(reloaded.load().overlay.hotkey, "Alt+O");
});

test("overlay geometry anchors the beacon and grows the panel inward", () => {
  const area = { x: 0, y: 0, width: 1920, height: 1080 };
  const corner = beaconBounds({ corner: "top-right", position: null }, area);
  assert.deepEqual(corner, { x: 1920 - 56 - 16, y: 16, width: 56, height: 56 });
  const panel = panelBounds(corner, area);
  assert.equal(panel.x + panel.width, corner.x + corner.width);
  assert.equal(panel.y, corner.y);
  const dragged = beaconBounds({ corner: "top-right", position: { x: 5000, y: -40 } }, area);
  assert.deepEqual([dragged.x, dragged.y], [1920 - 56, 0]);
  const bottomLeft = panelBounds(beaconBounds({ corner: "bottom-left", position: null }, area), area);
  assert.equal(bottomLeft.x, 16);
  assert.equal(bottomLeft.y + bottomLeft.height, 1080 - 16);
});

test("overlay controller toggles, stays click-through and persists drags", () => {
  const calls = [];
  class FakeWindow {
    constructor(options) {
      this.options = options;
      this.bounds = { x: 0, y: 0, width: options.width, height: options.height };
      this.visible = false;
      this.webContents = { setWindowOpenHandler() {}, on() {} };
      FakeWindow.last = this;
    }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    setIgnoreMouseEvents(ignore) { calls.push(["ignore", ignore]); }
    on() {}
    loadURL(url) { this.url = url; }
    isDestroyed() { return false; }
    destroy() { calls.push(["destroy"]); }
    setBounds(bounds) { this.bounds = { ...bounds }; }
    getBounds() { return this.bounds; }
    setFocusable(value) { this.focusable = value; }
    showInactive() { this.visible = true; }
    focus() {}
    hide() { this.visible = false; }
  }
  const shortcuts = new Map();
  const preferences = new PreferencesStore(path.join(temporary(), "prefs.json"));
  preferences.load();
  const states = [];
  const overlay = new OverlayController({
    BrowserWindow: FakeWindow,
    screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1080 } }), getDisplayNearestPoint: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1080 } }) },
    globalShortcut: { register: (key, fn) => { shortcuts.set(key, fn); return true; }, unregister: (key) => shortcuts.delete(key) },
    preferences,
    preload: "preload.js",
    url: "ogas://app/overlay.html",
    onState: (state) => states.push(state),
  });
  overlay.apply();
  const window = FakeWindow.last;
  assert.equal(window.url, "ogas://app/overlay.html");
  assert.equal(window.options.transparent, true);
  assert.equal(window.options.webPreferences.sandbox, true);
  assert.deepEqual(calls[0], ["ignore", true]);
  assert.equal(window.bounds.width, 56);
  shortcuts.get("Alt+Shift+O")();
  assert.equal(overlay.expanded, true);
  assert.equal(window.bounds.width, 380);
  assert.equal(window.focusable, true);
  overlay.setInteractive(true);
  assert.deepEqual(calls.at(-1), ["ignore", false]);
  overlay.toggle();
  assert.equal(overlay.interactive, false);
  assert.deepEqual(calls.at(-1), ["ignore", true]);
  overlay.dragBy(-100, 40);
  overlay.endDrag();
  assert.deepEqual(preferences.overlay().position, { x: 1920 - 56 - 16 - 100, y: 56 });
  overlay.configure({ hotkey: "Ctrl+Alt+K", beaconHidden: true });
  assert.ok(!shortcuts.has("Alt+Shift+O"));
  assert.ok(shortcuts.has("Ctrl+Alt+K"));
  assert.equal(window.visible, false);
  assert.equal(states.at(-1).hotkeyRegistered, true);
  overlay.configure({ enabled: false });
  assert.equal(shortcuts.size, 0);
  assert.deepEqual(calls.at(-1), ["destroy"]);
});

test("closing the main window while the overlay beacon is open exits Electron and its backend", { timeout: 50_000 }, async () => {
  const { _electron: electron } = require("playwright-core");
  const desktop = path.resolve(__dirname, "..");
  const userData = temporary();
  const pidFile = path.join(userData, "fake-backend.pid");
  fs.writeFileSync(
    path.join(userData, "bridge-preferences.json"),
    JSON.stringify({ locale: "en", cinematic: { skip: true }, overlay: { enabled: true, hotkey: "" } }),
  );
  const env = {
    ...process.env,
    OGAS_DESKTOP_TEST_MODE: "1",
    OGAS_DESKTOP_HEADLESS: "1",
    OGAS_DESKTOP_OVERLAY: "1",
    OGAS_DESKTOP_USER_DATA: userData,
    OGAS_DESKTOP_TEST_BACKEND: path.join(__dirname, "fixtures", "fake_backend.js"),
    OGAS_FAKE_BACKEND_PID_FILE: pidFile,
  };
  delete env.ELECTRON_RUN_AS_NODE;

  const app = await electron.launch({
    cwd: desktop,
    args: [".", `--user-data-dir=${userData}`],
    env,
    timeout: 20_000,
  });
  const proc = app.process();
  const exited = new Promise((resolve) => proc.once("exit", (code, signal) => resolve({ code, signal })));
  let backendPid = null;
  try {
    // Wait until both the main window and the overlay beacon window exist and the fake backend is ready.
    const deadline = Date.now() + 15_000;
    let urls = [];
    while (Date.now() < deadline) {
      urls = await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().map((w) => w.webContents.getURL()));
      if (urls.some((u) => u.includes("index.html")) && urls.some((u) => u.includes("overlay.html")) && fs.existsSync(pidFile)) {
        break;
      }
      await new Promise((r) => setTimeout(r, 100));
    }
    assert.ok(urls.some((u) => u.includes("index.html")), `main window missing: ${JSON.stringify(urls)}`);
    assert.ok(urls.some((u) => u.includes("overlay.html")), `overlay beacon window missing: ${JSON.stringify(urls)}`);
    backendPid = Number(fs.readFileSync(pidFile, "utf8").trim());
    assert.ok(Number.isInteger(backendPid) && backendPid > 0, `invalid backend pid: ${backendPid}`);

    // Close only the main window while the overlay beacon is still open.
    await app.evaluate(({ BrowserWindow }) => {
      const main = BrowserWindow.getAllWindows().find((w) => w.webContents.getURL().includes("index.html"));
      main.close();
    });

    const outcome = await Promise.race([
      exited,
      // Chromium utility processes can take over 20 s to exit on a busy Windows host.
      new Promise((_, reject) => setTimeout(() => reject(new Error("Electron did not exit within 30s after closing main window with overlay open")), 30_000).unref()),
    ]);
    assert.equal(outcome.code, 0, `expected clean exit code 0, got ${JSON.stringify(outcome)}`);

    // Confirm the child backend process exited too.
    const backendDeadline = Date.now() + 5_000;
    let backendAlive = true;
    while (Date.now() < backendDeadline) {
      try {
        process.kill(backendPid, 0);
        await new Promise((r) => setTimeout(r, 100));
      } catch (err) {
        if (err && err.code === "ESRCH") {
          backendAlive = false;
          break;
        }
        throw err;
      }
    }
    assert.equal(backendAlive, false, `backend process ${backendPid} remained alive after main window closed`);
  } finally {
    if (proc.exitCode === null && proc.signalCode === null) {
      try { proc.kill(); } catch {}
    }
    if (backendPid) {
      try { process.kill(backendPid); } catch {}
    }
  }
});

test("main.js second-instance handler reuses focusMain instead of silently returning", () => {
  const mainSource = fs.readFileSync(path.resolve(__dirname, "../src/main.js"), "utf8");
  const match = mainSource.match(/app\.on\("second-instance",\s*\(\)\s*=>\s*\{([\s\S]*?)\}\);/);
  assert.ok(match, "second-instance handler must exist");
  assert.match(match[1], /\bfocusMain\(\)/);
  assert.doesNotMatch(match[1], /if\s*\(\s*!mainWindow\s*\)\s*return/);
});
