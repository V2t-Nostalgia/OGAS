#!/usr/bin/env node
// Development harness for the bridge renderer.
//
// Serves apps/desktop/bridge over loopback HTTP, injects a development
// implementation of window.ogasDesktop and proxies /api/platform/* to the real
// Python platform backend (started exactly as Electron starts it). Nothing here
// fabricates game data: point --saves at a directory of real saves, or at the
// clearly labelled synthetic fixture produced by tools/make_fixture_save.py.
//
//   node tools/bridge-dev-server.mjs [--port 8765] [--data-dir DIR] [--saves DIR] [--python PY] [--backend-script FILE]
//
// --backend-script runs a Python file instead of `-m apps.platform_backend` with the same
// arguments, e.g. tools/launch_fixture_backend.py (synthetic mods and a fake launch host).

import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { BackendController } = require("../src/backend-controller.js");
const { SettingsStore } = require("../src/settings-store.js");
const { PreferencesStore, normalizeOverlay } = require("../src/preferences-store.js");
const { MIME_TYPES, PackManager } = require("../src/packs.js");
const { CONTENT_SECURITY_POLICY } = require("../src/security.js");

const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PROJECT_ROOT = path.resolve(DESKTOP_ROOT, "../..");
const WEB_ROOT = path.join(DESKTOP_ROOT, "bridge");

function argument(name, fallback) {
  const index = process.argv.indexOf(`--${name}`);
  return index > 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const port = Number(argument("port", process.env.OGAS_DEV_PORT || 8765));
const dataDir = path.resolve(argument("data-dir", process.env.OGAS_DEV_DATA || path.join(os.tmpdir(), "ogas-bridge-dev")));
const savesDir = argument("saves", process.env.OGAS_SAVE_ROOTS || "");
const python = argument("python", process.env.OGAS_PYTHON || "python");
const backendScript = argument("backend-script", process.env.OGAS_DEV_BACKEND_SCRIPT || "");
fs.mkdirSync(dataDir, { recursive: true });

const settingsStore = new SettingsStore(path.join(dataDir, "desktop-settings.json"), {});
settingsStore.load();
const preferences = new PreferencesStore(path.join(dataDir, "bridge-preferences.json"));
preferences.load();
const packs = new PackManager({ builtinRoot: path.join(WEB_ROOT, "packs"), userRoot: path.join(dataDir, "user-packs") });

const backend = new BackendController({
  commandFactory: async () => ({
    command: python,
    args: [...(backendScript ? [path.resolve(backendScript)] : ["-m", "apps.platform_backend"]), "--data-dir", path.join(dataDir, "platform-data"), "--port", "0"],
    cwd: PROJECT_ROOT,
    env: {
      PYTHONPATH: [PROJECT_ROOT, path.join(PROJECT_ROOT, "src"), path.join(PROJECT_ROOT, "modules", "galaxy_meeting")].join(path.delimiter),
      ...(savesDir ? { OGAS_SAVE_ROOTS: path.resolve(savesDir) } : {}),
    },
  }),
  startupTimeoutMs: 600_000,
  maxRestarts: 2,
});

const overlay = { expanded: false, interactive: false, hotkeyRegistered: false };
const subscribers = new Set();
function broadcast(type, payload) {
  const frame = `event: ${type}\ndata: ${JSON.stringify(payload)}\n\n`;
  for (const response of subscribers) response.write(frame);
}
function overlayState() {
  return { ...normalizeOverlay(preferences.get().overlay), expanded: overlay.expanded, interactive: overlay.interactive, bounds: null };
}
backend.on("state", (state) => broadcast("backend", state));

function ok(data) {
  return { ok: true, data };
}
function failure(error) {
  return {
    ok: false,
    error: {
      message: String(error?.message || error),
      status: Number.isInteger(error?.status) ? error.status : null,
      payload: error?.payload && typeof error.payload === "object" ? error.payload : null,
    },
  };
}

const calls = {
  "backend.state": () => backend.publicState(),
  "backend.logs": () => backend.publicLogs(),
  "backend.restart": async () => ok(await backend.restart()),
  "backend.request": async (request) => ok(await backend.request(request.path, request)),
  "settings.get": () => ok({ ...settingsStore.publicSettings(), loadError: settingsStore.lastError }),
  "settings.set": (value) => ok(settingsStore.save(value)),
  "preferences.get": () => ok(preferences.get()),
  "preferences.set": (patch) => {
    const value = preferences.set(patch);
    if (patch && Object.hasOwn(patch, "overlay")) broadcast("overlay", overlayState());
    return ok(value);
  },
  "dialogs.chooseGame": () => ok(""),
  "dialogs.chooseDirectory": () => ok(""),
  "dialogs.chooseModuleArchive": () => ok(null),
  "dialogs.chooseSave": () => ok(process.env.OGAS_DEV_CHOOSE_SAVE || ""),
  "modules.bundled": () => ok([]),
  "packs.list": () => ok(packs.list()),
  "packs.install": (kind) => {
    const source = process.env.OGAS_DEV_PACK_SOURCE;
    if (!source) throw new Error("The dev harness has no file picker; set OGAS_DEV_PACK_SOURCE to a pack folder or .zip");
    const pack = packs.install(kind, source);
    broadcast("packs", packs.list());
    return ok(pack);
  },
  "packs.remove": (kind, id) => {
    const removed = packs.remove(kind, id);
    broadcast("packs", packs.list());
    return ok(removed);
  },
  "overlay.state": () => ok(overlayState()),
  "overlay.configure": (patch) => {
    const allowed = Object.fromEntries(Object.entries(patch || {}).filter(([key]) => ["enabled", "hotkey", "corner", "beaconHidden"].includes(key)));
    preferences.set({ overlay: allowed });
    const state = { ...overlayState(), hotkeyRegistered: false };
    broadcast("overlay", state);
    return ok(state);
  },
  "overlay.setExpanded": (expanded) => {
    overlay.expanded = Boolean(expanded);
    broadcast("overlay", overlayState());
    return ok(overlayState());
  },
  "overlay.toggle": () => calls["overlay.setExpanded"](!overlay.expanded),
  "overlay.setInteractive": (interactive) => {
    overlay.interactive = Boolean(interactive);
    return ok(overlayState());
  },
  "overlay.dragBy": () => ok(overlayState()),
  "overlay.endDrag": () => ok(overlayState()),
  "app.info": () => ok({ version: "dev", packaged: false, platform: process.platform, arch: process.arch, userData: dataDir, devHarness: true }),
  "app.focusMain": (route) => {
    broadcast("route", route);
    return ok(true);
  },
  "app.windowState": () => ok({ focused: true, minimized: false, visible: true, fullscreen: false }),
};

const SHIM = `"use strict";
(() => {
  const listeners = { backend: new Set(), overlay: new Set(), packs: new Set(), window: new Set(), power: new Set(), route: new Set() };
  const source = new EventSource("/__dev/events");
  for (const type of ["backend", "overlay", "packs", "route"]) {
    source.addEventListener(type, (event) => {
      const value = JSON.parse(event.data);
      for (const listener of listeners[type]) listener(value);
    });
  }
  const emitWindow = () => {
    const state = { focused: document.hasFocus(), minimized: false, visible: document.visibilityState === "visible", fullscreen: false };
    for (const listener of listeners.window) listener(state);
  };
  document.addEventListener("visibilitychange", emitWindow);
  window.addEventListener("focus", emitWindow);
  window.addEventListener("blur", emitWindow);
  const call = async (name, ...args) => {
    const response = await fetch("/__dev/call", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, args }) });
    return response.json();
  };
  const subscribe = (type) => (listener) => {
    if (typeof listener !== "function") throw new TypeError("listener must be a function");
    listeners[type].add(listener);
    return () => listeners[type].delete(listener);
  };
  window.ogasDesktop = Object.freeze({
    backend: Object.freeze({
      state: () => call("backend.state"), request: (request) => call("backend.request", request),
      restart: () => call("backend.restart"), logs: () => call("backend.logs"), onStateChanged: subscribe("backend"),
    }),
    settings: Object.freeze({ get: () => call("settings.get"), set: (value) => call("settings.set", value) }),
    preferences: Object.freeze({ get: () => call("preferences.get"), set: (patch) => call("preferences.set", patch) }),
    dialogs: Object.freeze({
      chooseGame: () => call("dialogs.chooseGame"), chooseDirectory: (title) => call("dialogs.chooseDirectory", title),
      chooseModuleArchive: () => call("dialogs.chooseModuleArchive"), chooseSave: () => call("dialogs.chooseSave"),
    }),
    modules: Object.freeze({ bundled: () => call("modules.bundled") }),
    packs: Object.freeze({
      list: () => call("packs.list"), install: (kind) => call("packs.install", kind),
      remove: (kind, id) => call("packs.remove", kind, id), onChanged: subscribe("packs"),
    }),
    overlay: Object.freeze({
      state: () => call("overlay.state"), configure: (patch) => call("overlay.configure", patch),
      setExpanded: (value) => call("overlay.setExpanded", value), toggle: () => call("overlay.toggle"),
      setInteractive: (value) => call("overlay.setInteractive", value), dragBy: (dx, dy) => call("overlay.dragBy", dx, dy),
      endDrag: () => call("overlay.endDrag"), onState: subscribe("overlay"),
    }),
    app: Object.freeze({
      info: () => call("app.info"), focusMain: (route) => call("app.focusMain", route),
      windowState: () => call("app.windowState"),
      onWindowState: subscribe("window"), onPowerState: subscribe("power"), onRoute: subscribe("route"),
    }),
  });
})();
`;

function send(response, status, body, type = "application/json; charset=utf-8", extra = {}) {
  response.writeHead(status, { "Content-Type": type, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", ...extra });
  response.end(body);
}

function serveFile(response, file, type, extra = {}) {
  fs.readFile(file, (error, data) => {
    if (error) return send(response, 404, "Not found", "text/plain; charset=utf-8");
    if (type.startsWith("text/html")) {
      data = Buffer.from(String(data).replace(/<head([^>]*)>/i, '<head$1>\n<script src="/__dev/desktop-shim.js"></script>'));
    }
    send(response, 200, data, type, extra);
  });
}

const WEB_TYPES = { ...MIME_TYPES, ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8" };

const server = http.createServer(async (request, response) => {
  const url = new URL(request.url, "http://127.0.0.1");
  if (url.pathname === "/__dev/desktop-shim.js") return send(response, 200, SHIM, "text/javascript; charset=utf-8");
  if (url.pathname === "/__dev/events") {
    response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store", Connection: "keep-alive" });
    response.write(`event: backend\ndata: ${JSON.stringify(backend.publicState())}\n\n`);
    subscribers.add(response);
    request.on("close", () => subscribers.delete(response));
    return undefined;
  }
  if (url.pathname === "/__dev/call" && request.method === "POST") {
    let raw = "";
    for await (const chunk of request) raw += chunk;
    try {
      const { name, args = [] } = JSON.parse(raw || "{}");
      if (!Object.hasOwn(calls, name)) throw new Error(`Unknown desktop call ${name}`);
      return send(response, 200, JSON.stringify(await calls[name](...args)));
    } catch (error) {
      return send(response, 200, JSON.stringify(failure(error)));
    }
  }
  const pack = packs.resolve(url.pathname.replace(/^\//, ""));
  if (pack && pack.file.startsWith(path.join(dataDir, "user-packs"))) {
    return serveFile(response, pack.file, pack.type, { "Content-Security-Policy": "script-src 'none'" });
  }
  const relative = path.normalize(decodeURIComponent(url.pathname === "/" ? "/index.html" : url.pathname)).replace(/^(\.\.[/\\])+/, "");
  const file = path.join(WEB_ROOT, relative);
  if (!file.startsWith(WEB_ROOT)) return send(response, 403, "Forbidden", "text/plain; charset=utf-8");
  const type = WEB_TYPES[path.extname(file).toLowerCase()];
  if (!type) return send(response, 404, "Not found", "text/plain; charset=utf-8");
  return serveFile(response, file, type, { "Content-Security-Policy": CONTENT_SECURITY_POLICY });
});

server.listen(port, "127.0.0.1", () => {
  console.log(JSON.stringify({ event: "listening", url: `http://127.0.0.1:${server.address().port}/`, dataDir, saves: savesDir || null }));
});
backend.start().catch((error) => console.error(`backend failed: ${error.message}`));

async function shutdown() {
  server.close();
  for (const response of subscribers) response.end();
  await backend.dispose().catch(() => {});
  process.exit(0);
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
