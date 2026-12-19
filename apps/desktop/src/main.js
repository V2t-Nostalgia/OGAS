"use strict";
const { t, initializeLocalization } = require("./localization");
const { sameAppDocument } = require("./navigation");

const path = require("node:path");
const fs = require("node:fs");
const os = require("node:os");
const crypto = require("node:crypto");
const { pathToFileURL } = require("node:url");
const {
  app, BrowserWindow, Menu, dialog, globalShortcut, ipcMain, powerMonitor, protocol, safeStorage, screen,
} = require("electron");
const { BackendController } = require("./backend-controller");
const { SettingsStore } = require("./settings-store");
const { PreferencesStore } = require("./preferences-store");
const { PackManager } = require("./packs");
const { OverlayController } = require("./overlay-window");
const { HOST, SCHEME, createProtocolHandler } = require("./app-protocol");
const { channelFor, userDataDirectory } = require("./channel");

const TEST_MODE = !app.isPackaged && process.env.OGAS_DESKTOP_TEST_MODE === "1";
const DESKTOP_ROOT = path.resolve(__dirname, "..");
const PROJECT_ROOT = path.resolve(__dirname, "../../..");
const BRIDGE_ROOT = path.join(DESKTOP_ROOT, "bridge");
const APP_ORIGIN = `${SCHEME}://${HOST}`;
const PRELOAD = path.join(__dirname, "preload.js");
let mainWindow = null;
let backend = null;
let settingsStore = null;
let preferences = null;
let packs = null;
let overlay = null;
let allowingQuit = false;
let quitPromise = null;

// The release channel follows the version: a prerelease never reads or writes the stable
// channel's userData (and so its platform data, backups, settings or single-instance lock).
const CHANNEL = channelFor(app.getVersion());
const DESKTOP_BUILD = require("../package.json");
const BUILD_ID = app.isPackaged ? DESKTOP_BUILD.ogasBuildId : require("./build-id").desktopBuildId();
const USER_DATA_OVERRIDE = app.commandLine.getSwitchValue("user-data-dir") || (TEST_MODE && process.env.OGAS_DESKTOP_USER_DATA) || "";
const CHANNEL_USER_DATA = USER_DATA_OVERRIDE ? null : userDataDirectory({ version: app.getVersion(), appData: app.getPath("appData") });
app.setPath("userData", USER_DATA_OVERRIDE ? path.resolve(USER_DATA_OVERRIDE) : CHANNEL_USER_DATA);
if (process.platform === "win32") app.setAppUserModelId(CHANNEL.appId);

// The bridge is served from a privileged standard origin so that ES modules,
// fetch() of pack files and a strict CSP all behave as on the web.
protocol.registerSchemesAsPrivileged([
  { scheme: SCHEME, privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true, codeCache: true } },
]);

function findBundledBackend() {
  const resources = process.resourcesPath;
  const names = process.platform === "win32"
    ? ["ogas-platform-backend.exe", "IAGPlatformBackend.exe"]
    : ["ogas-platform-backend", "IAGPlatformBackend"];
  const directories = [path.join(resources, "backend"), resources];
  for (const directory of directories) {
    for (const name of names) {
      const candidate = path.join(directory, name);
      if (fs.existsSync(candidate)) return candidate;
    }
  }
  return null;
}

function backendCommand(dataDir) {
  const commonArgs = ["--data-dir", dataDir, "--port", "0", "--desktop-preferences", preferences.filePath];
  const testBackend = TEST_MODE ? process.env.OGAS_DESKTOP_TEST_BACKEND : "";
  if (testBackend) {
    return {
      command: process.execPath,
      args: [path.resolve(testBackend), ...commonArgs],
      cwd: path.resolve(testBackend, ".."),
      env: { ELECTRON_RUN_AS_NODE: "1" },
    };
  }
  if (app.isPackaged) {
    const executable = findBundledBackend();
    if (!executable) throw new Error(t("desktop.missing_backend"));
    const args = [...commonArgs];
    if (DESKTOP_BUILD.ogasAutomaticPause === true) args.push("--automatic-pause");
    if (DESKTOP_BUILD.ogasAiDiplomacyExperiment === true) args.push("--ai-diplomacy-experiment");
    args.push("--desktop-build", BUILD_ID);
    return { command: executable, args, cwd: path.dirname(executable), env: {} };
  }
  const qualification = process.env.OGAS_DESKTOP_QUALIFICATION_ROOT;
  const args = ["-m", "apps.platform_backend", ...commonArgs];
  if (qualification) args.push("--desktop-qualification-root", path.resolve(qualification));
  if (qualification && process.env.OGAS_DESKTOP_QUALIFICATION_AUTO_PAUSE === "1") args.push("--automatic-pause");
  if (process.env.OGAS_DESKTOP_AI_DIPLOMACY_EXPERIMENT === "1") args.push("--ai-diplomacy-experiment");
  return {
    command: process.env.OGAS_PYTHON || "python",
    args,
    cwd: PROJECT_ROOT,
    env: { PYTHONPATH: [PROJECT_ROOT, path.join(PROJECT_ROOT, "src"), path.join(PROJECT_ROOT, "modules", "galaxy_meeting")].join(path.delimiter) },
  };
}

function allWindows() {
  return BrowserWindow.getAllWindows().filter((window) => !window.isDestroyed());
}

function broadcast(channel, value) {
  for (const window of allWindows()) window.webContents.send(channel, value);
}

function windowState() {
  if (!mainWindow || mainWindow.isDestroyed()) return { focused: false, minimized: false, visible: false, fullscreen: false };
  return {
    focused: mainWindow.isFocused(),
    minimized: mainWindow.isMinimized(),
    visible: mainWindow.isVisible() && !mainWindow.isMinimized(),
    fullscreen: mainWindow.isFullScreen(),
  };
}

function guardNavigation(contents) {
  contents.setWindowOpenHandler(() => ({ action: "deny" }));
  contents.on("will-navigate", (event, url) => {
    if (!sameAppDocument(url, contents.getURL())) event.preventDefault();
  });
  contents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  contents.session.setPermissionCheckHandler(() => false);
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1480,
    height: 940,
    minWidth: 1000,
    minHeight: 640,
    show: false,
    backgroundColor: "#03050a",
    title: "OGAS",
    autoHideMenuBar: true,
    webPreferences: {
      preload: PRELOAD,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      spellcheck: false,
    },
  });
  mainWindow.setMenuBarVisibility(false);
  guardNavigation(mainWindow.webContents);
  mainWindow.once("ready-to-show", () => {
    if (process.env.OGAS_DESKTOP_HEADLESS !== "1") mainWindow.show();
  });
  mainWindow.webContents.on("did-finish-load", () => sendBackendState(backend.publicState()));
  for (const event of ["focus", "blur", "minimize", "restore", "show", "hide", "enter-full-screen", "leave-full-screen"]) {
    mainWindow.on(event, () => broadcast("app:window-state", windowState()));
  }
  mainWindow.on("closed", () => {
    mainWindow = null;
    if (!allowingQuit) app.quit();
  });
  mainWindow.loadURL(`${APP_ORIGIN}/index.html`);
}

function sendBackendState(state) {
  broadcast("backend:state", state);
}

function result(value) {
  return { ok: true, data: value };
}

function sha256File(filePath) {
  return new Promise((resolve, reject) => {
    const digest = crypto.createHash("sha256");
    const stream = fs.createReadStream(filePath);
    stream.on("error", reject);
    stream.on("data", (chunk) => digest.update(chunk));
    stream.on("end", () => resolve(digest.digest("hex")));
  });
}

function bundledModuleArchives() {
  const directories = [
    path.join(process.resourcesPath, "optional-modules"),
    path.join(path.dirname(app.getPath("exe")), "optional-modules"),
  ];
  const found = [];
  for (const directory of [...new Set(directories)]) {
    const index = path.join(directory, "module-archives.json");
    if (!fs.existsSync(index)) continue;
    try {
      const document = JSON.parse(fs.readFileSync(index, "utf8"));
      for (const entry of Array.isArray(document.modules) ? document.modules : []) {
        const filename = path.basename(String(entry.filename || ""));
        const file = path.join(directory, filename);
        if (!filename || !fs.existsSync(file)) continue;
        found.push({
          module_id: String(entry.module_id || ""),
          version: String(entry.version || ""),
          filename,
          sha256: String(entry.sha256 || ""),
          size: fs.statSync(file).size,
          url: pathToFileURL(file).href,
        });
      }
    } catch {
      // A malformed optional index is ignored; the backend still validates installs.
    }
  }
  return found;
}

function defaultSaveDirectory() {
  const home = os.homedir();
  const candidates = [
    path.join(home, "Documents", "Paradox Interactive", "Stellaris", "save games"),
    path.join(home, "OneDrive", "Documents", "Paradox Interactive", "Stellaris", "save games"),
    path.join(home, ".local", "share", "Paradox Interactive", "Stellaris", "save games"),
  ];
  return candidates.find((candidate) => fs.existsSync(candidate)) || home;
}

function failure(error) {
  return {
    ok: false,
    error: {
      message: String(error?.message || error || t("desktop.unknown")),
      status: Number.isInteger(error?.status) ? error.status : null,
      code: error?.code || null,
      payload: error?.payload && typeof error.payload === "object" ? error.payload : null,
    },
  };
}

// The bridge passes dialog titles in the interface language; otherwise the built-in title stays.
function rendererTitle(title) {
  return typeof title === "string" && title.trim() ? { title: title.trim().slice(0, 120) } : {};
}

function handle(channel, callback) {
  ipcMain.handle(channel, async (event, ...args) => {
    try {
      return result(await callback(event, ...args));
    } catch (error) {
      return failure(error);
    }
  });
}

function fromOverlay(event) {
  return Boolean(overlay?.window && !overlay.window.isDestroyed() && event.sender === overlay.window.webContents);
}

function focusMain(route) {
  if (!mainWindow || mainWindow.isDestroyed()) createWindow();
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  if (typeof route === "string" && route.length <= 200) mainWindow.webContents.send("app:route", route);
  return true;
}

function registerIpc() {
  ipcMain.handle("backend:state", () => backend.publicState());
  ipcMain.handle("backend:logs", () => backend.publicLogs());
  ipcMain.handle("backend:restart", async () => {
    try {
      return result(await backend.restart());
    } catch (error) {
      return failure(error);
    }
  });
  ipcMain.handle("backend:request", async (_event, request) => {
    try {
      if (!request || typeof request !== "object" || Array.isArray(request)) {
        throw new Error(t("desktop.invalid_request"));
      }
      const body = request.body;
      if (request.useSavedModelKey === true || Array.isArray(request.savedKeyRoles)) {
        const match = String(request.path || "").match(/^\/api\/platform\/empires\/\d+\/config(?:\?.*)?$/);
        const allowedRoles = ["supreme_leader", "economy", "diplomacy", "military"];
        const roles = Array.isArray(request.savedKeyRoles)
          ? [...new Set(request.savedKeyRoles.map(String))]
          : [String(request.role || "")];
        if (!match || !roles.length || roles.some((role) => !allowedRoles.includes(role))) {
          throw new Error(t("desktop.key_scope"));
        }
        const apiKey = settingsStore.getModelApiKey();
        if (!apiKey) throw new Error(t("desktop.key_missing"));
        const next = body && typeof body === "object" ? structuredClone(body) : {};
        next.roles = next.roles && typeof next.roles === "object" ? next.roles : {};
        for (const role of roles) {
          next.roles[role] = next.roles[role] && typeof next.roles[role] === "object" ? next.roles[role] : {};
          next.roles[role].model = next.roles[role].model && typeof next.roles[role].model === "object"
            ? next.roles[role].model
            : {};
          next.roles[role].model.api_key = apiKey;
        }
        return result(await backend.request(request.path, { method: request.method, body: next, timeoutMs: request.timeoutMs }));
      }
      return result(await backend.request(request.path, {
        method: request.method,
        body: request.body,
        timeoutMs: request.timeoutMs,
      }));
    } catch (error) {
      return failure(error);
    }
  });
  ipcMain.handle("settings:get", () => result({
    ...settingsStore.publicSettings(),
    loadError: settingsStore.lastError,
  }));
  handle("settings:set", (_event, value) => settingsStore.save(value));
  handle("preferences:get", () => preferences.get());
  handle("preferences:set", (_event, patch) => {
    const value = preferences.set(patch);
    if (patch && typeof patch === "object" && Object.hasOwn(patch, "overlay")) overlay.apply();
    return value;
  });
  handle("dialog:choose-game", async () => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: t("desktop.choose_game"),
      properties: ["openFile"],
      filters: process.platform === "win32"
        ? [{ name: "Stellaris", extensions: ["exe"] }, { name: t("desktop.all_files"), extensions: ["*"] }]
        : [{ name: t("desktop.all_files"), extensions: ["*"] }],
    });
    return picked.canceled ? "" : picked.filePaths[0] || "";
  });
  handle("dialog:choose-directory", async (_event, title) => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: typeof title === "string" ? title.slice(0, 120) : t("desktop.choose_directory"),
      properties: ["openDirectory", "createDirectory"],
    });
    return picked.canceled ? "" : picked.filePaths[0] || "";
  });
  handle("dialog:choose-save", async (_event, title) => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: t("desktop.choose_save"),
      ...rendererTitle(title),
      defaultPath: defaultSaveDirectory(),
      properties: ["openFile"],
      filters: [{ name: t("desktop.choose_save"), extensions: ["sav"] }],
    });
    return picked.canceled ? "" : picked.filePaths[0] || "";
  });
  handle("dialog:choose-module-archive", async (_event, title) => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: t("desktop.choose_module"),
      ...rendererTitle(title),
      properties: ["openFile"],
      filters: [{ name: t("desktop.module_archive"), extensions: ["zip"] }],
    });
    if (picked.canceled || !picked.filePaths[0]) return null;
    const file = path.resolve(picked.filePaths[0]);
    const info = fs.statSync(file);
    if (!info.isFile() || info.size > 64 * 1024 * 1024) throw new Error(t("desktop.module_size"));
    return { filename: path.basename(file), url: pathToFileURL(file).href, sha256: await sha256File(file), size: info.size };
  });
  handle("modules:bundled", () => bundledModuleArchives());
  handle("packs:list", () => packs.list());
  handle("packs:install", async (_event, kind) => {
    // One picker accepts a pack .zip or the manifest.json of a pack folder.
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: kind === "cinematic" ? t("desktop.install_cinematic") : t("desktop.install_theme"),
      properties: ["openFile"],
      filters: [{ name: t("desktop.pack_filter"), extensions: ["zip", "json"] }],
    });
    if (picked.canceled || !picked.filePaths[0]) return null;
    const file = path.resolve(picked.filePaths[0]);
    const source = path.basename(file).toLowerCase() === "manifest.json" ? path.dirname(file) : file;
    const pack = packs.install(kind, source);
    broadcast("packs:changed", packs.list());
    return pack;
  });
  handle("packs:remove", (_event, kind, id) => {
    const removed = packs.remove(kind, id);
    broadcast("packs:changed", packs.list());
    return removed;
  });
  handle("overlay:state", () => overlay.state());
  handle("overlay:configure", (_event, patch) => overlay.configure(patch));
  handle("overlay:set-expanded", (_event, expanded) => overlay.setExpanded(expanded));
  handle("overlay:toggle", () => overlay.toggle());
  handle("overlay:set-interactive", (event, interactive) => (fromOverlay(event) ? overlay.setInteractive(interactive) : overlay.state()));
  handle("overlay:drag-by", (event, dx, dy) => (fromOverlay(event) ? overlay.dragBy(dx, dy) : overlay.state()));
  handle("overlay:end-drag", (event) => (fromOverlay(event) ? overlay.endDrag() : overlay.state()));
  handle("app:focus-main", (_event, route) => focusMain(route));
  handle("app:info", () => ({
    version: app.isPackaged ? DESKTOP_BUILD.ogasRelease : require("./release").desktopRelease(app.getVersion()),
    buildId: BUILD_ID,
    acceptanceCandidate: app.isPackaged && DESKTOP_BUILD.ogasAcceptanceCandidate === true,
    channel: CHANNEL.id,
    appId: CHANNEL.appId,
    productName: CHANNEL.productName,
    channelUserData: CHANNEL_USER_DATA,
    packaged: app.isPackaged,
    platform: process.platform,
    arch: process.arch,
    userData: app.getPath("userData"),
  }));
  ipcMain.handle("app:window-state", () => windowState());
}

function registerPowerEvents() {
  const publish = (suspended) => broadcast("app:power-state", { suspended, onBattery: powerMonitor.isOnBatteryPower?.() ?? false });
  powerMonitor.on("suspend", () => publish(true));
  powerMonitor.on("resume", () => publish(false));
  powerMonitor.on("on-battery", () => publish(false));
  powerMonitor.on("on-ac", () => publish(false));
}

const singleInstance = app.requestSingleInstanceLock();
if (!singleInstance && !TEST_MODE) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (allowingQuit || quitPromise) return;
    focusMain();
  });
  app.whenReady().then(async () => {
    await initializeLocalization(() => preferences?.get().locale || "auto", () => app.getPreferredSystemLanguages());
    Menu.setApplicationMenu(null);
    const userData = app.getPath("userData");
    settingsStore = new SettingsStore(
      process.env.OGAS_DESKTOP_SETTINGS_PATH
        ? path.resolve(process.env.OGAS_DESKTOP_SETTINGS_PATH)
        : path.join(userData, "desktop-settings.json"),
      { safeStorage },
    );
    settingsStore.load();
    preferences = new PreferencesStore(path.join(userData, "bridge-preferences.json"));
    preferences.load();
    packs = new PackManager({ builtinRoot: path.join(BRIDGE_ROOT, "packs"), userRoot: path.join(userData, "packs") });
    protocol.handle(SCHEME, createProtocolHandler({ webRoot: BRIDGE_ROOT, packs }));
    backend = new BackendController({
      commandFactory: async () => backendCommand(path.join(userData, "platform-data")),
      startupTimeoutMs: TEST_MODE ? 15_000 : 120_000,
      maxRestarts: TEST_MODE ? 1 : 3,
    });
    backend.on("state", sendBackendState);
    overlay = new OverlayController({
      BrowserWindow,
      screen,
      globalShortcut,
      preferences,
      preload: PRELOAD,
      url: `${APP_ORIGIN}/overlay.html`,
      onState: (state) => broadcast("overlay:state", state),
    });
    registerIpc();
    registerPowerEvents();
    createWindow();
    if (process.env.OGAS_DESKTOP_OVERLAY !== "0") overlay.apply();
    backend.start().catch((error) => sendBackendState({
      ...backend.publicState(),
      phase: "error",
      message: error.message,
    }));
  });

  app.on("window-all-closed", () => app.quit());
  app.on("will-quit", () => globalShortcut.unregisterAll());
  app.on("before-quit", (event) => {
    if (allowingQuit) return;
    overlay?.dispose();
    if (!backend) {
      allowingQuit = true;
      return;
    }
    event.preventDefault();
    if (!quitPromise) {
      quitPromise = backend.dispose().catch(() => {}).finally(() => {
        allowingQuit = true;
        app.quit();
      });
    }
  });
}
