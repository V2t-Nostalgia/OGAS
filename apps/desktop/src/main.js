"use strict";

const path = require("node:path");
const fs = require("node:fs");
const crypto = require("node:crypto");
const { pathToFileURL } = require("node:url");
const { app, BrowserWindow, Menu, dialog, ipcMain, safeStorage, session } = require("electron");
const { BackendController } = require("./backend-controller");
const { SettingsStore } = require("./settings-store");

const TEST_MODE = !app.isPackaged && process.env.OGAS_DESKTOP_TEST_MODE === "1";
const DESKTOP_ROOT = path.resolve(__dirname, "..");
const PROJECT_ROOT = path.resolve(__dirname, "../../..");
let mainWindow = null;
let backend = null;
let settingsStore = null;
let allowingQuit = false;
let quitPromise = null;

const userDataDirectory = app.commandLine.getSwitchValue("user-data-dir");
if (userDataDirectory) {
  app.setPath("userData", path.resolve(userDataDirectory));
} else if (TEST_MODE && process.env.OGAS_DESKTOP_USER_DATA) {
  app.setPath("userData", path.resolve(process.env.OGAS_DESKTOP_USER_DATA));
}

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
  const commonArgs = ["--data-dir", dataDir, "--port", "0"];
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
    if (!executable) throw new Error("安装包中缺少本地平台后端可执行文件");
    return { command: executable, args: commonArgs, cwd: path.dirname(executable), env: {} };
  }
  return {
    command: process.env.OGAS_PYTHON || "python",
    args: ["-m", "apps.platform_backend", ...commonArgs],
    cwd: PROJECT_ROOT,
    env: { PYTHONPATH: [PROJECT_ROOT, path.join(PROJECT_ROOT, "src"), path.join(PROJECT_ROOT, "modules", "galaxy_meeting")].join(path.delimiter) },
  };
}

function windowOptions() {
  return {
    width: 1480,
    height: 940,
    minWidth: 1000,
    minHeight: 680,
    show: false,
    backgroundColor: "#071217",
    title: "OGAS · Unified Platform",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      spellcheck: false,
    },
  };
}

function createWindow() {
  mainWindow = new BrowserWindow(windowOptions());
  mainWindow.setMenuBarVisibility(false);
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event, url) => {
    const target = new URL(url);
    if (target.protocol !== "file:" || target.pathname !== new URL(mainWindow.webContents.getURL()).pathname) {
      event.preventDefault();
    }
  });
  mainWindow.webContents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  mainWindow.webContents.session.setPermissionCheckHandler(() => false);
  mainWindow.once("ready-to-show", () => {
    if (process.env.OGAS_DESKTOP_HEADLESS !== "1") mainWindow.show();
  });
  mainWindow.webContents.on("did-finish-load", () => sendBackendState(backend.publicState()));
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
  mainWindow.loadFile(path.join(DESKTOP_ROOT, "renderer", "index.html"));
}

function sendBackendState(state) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("backend:state", state);
  }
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

function failure(error) {
  return {
    ok: false,
    error: {
      message: String(error?.message || error || "未知错误"),
      status: Number.isInteger(error?.status) ? error.status : null,
      payload: error?.payload && typeof error.payload === "object" ? error.payload : null,
    },
  };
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
        throw new Error("API 请求参数无效");
      }
      const body = request.body;
      if (request.useSavedModelKey === true || Array.isArray(request.savedKeyRoles)) {
        const match = String(request.path || "").match(/^\/api\/platform\/empires\/\d+\/config(?:\?.*)?$/);
        const allowedRoles = ["supreme_leader", "supreme", "economy", "diplomacy", "military", "coordinator"];
        const roles = Array.isArray(request.savedKeyRoles)
          ? [...new Set(request.savedKeyRoles.map(String))]
          : [String(request.role || "")];
        if (!match || !roles.length || roles.some((role) => !allowedRoles.includes(role))) {
          throw new Error("保存的模型密钥只可用于帝国角色配置");
        }
        const apiKey = settingsStore.getModelApiKey();
        if (!apiKey) throw new Error("尚无已保存的模型密钥，请重新输入");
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
  ipcMain.handle("settings:set", (_event, value) => {
    try {
      return result(settingsStore.save(value));
    } catch (error) {
      return failure(error);
    }
  });
  ipcMain.handle("dialog:choose-game", async () => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: "选择 Stellaris 可执行文件",
      properties: ["openFile"],
      filters: process.platform === "win32"
        ? [{ name: "Stellaris", extensions: ["exe"] }, { name: "所有文件", extensions: ["*"] }]
        : [{ name: "所有文件", extensions: ["*"] }],
    });
    return result(picked.canceled ? "" : picked.filePaths[0] || "");
  });
  ipcMain.handle("dialog:choose-directory", async (_event, title) => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: typeof title === "string" ? title.slice(0, 120) : "选择目录",
      properties: ["openDirectory", "createDirectory"],
    });
    return result(picked.canceled ? "" : picked.filePaths[0] || "");
  });
  ipcMain.handle("dialog:choose-module-archive", async () => {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: "选择 OGAS 可选模块 ZIP",
      properties: ["openFile"],
      filters: [{ name: "OGAS module archive", extensions: ["zip"] }],
    });
    if (picked.canceled || !picked.filePaths[0]) return result(null);
    const file = path.resolve(picked.filePaths[0]);
    const info = fs.statSync(file);
    if (!info.isFile() || info.size > 64 * 1024 * 1024) throw new Error("模块 ZIP 必须是不超过 64 MiB 的普通文件");
    return result({
      filename: path.basename(file),
      url: pathToFileURL(file).href,
      sha256: await sha256File(file),
      size: info.size,
    });
  });
  ipcMain.handle("modules:bundled", async () => result(bundledModuleArchives()));
  ipcMain.handle("app:info", () => result({
    version: app.getVersion(),
    packaged: app.isPackaged,
    platform: process.platform,
    arch: process.arch,
    userData: app.getPath("userData"),
  }));
}

const singleInstance = app.requestSingleInstanceLock();
if (!singleInstance && !TEST_MODE) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!mainWindow) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  });
  app.whenReady().then(() => {
    Menu.setApplicationMenu(null);
    settingsStore = new SettingsStore(
      process.env.OGAS_DESKTOP_SETTINGS_PATH
        ? path.resolve(process.env.OGAS_DESKTOP_SETTINGS_PATH)
        : path.join(app.getPath("userData"), "desktop-settings.json"),
      { safeStorage },
    );
    settingsStore.load();
    backend = new BackendController({
      commandFactory: async () => backendCommand(path.join(app.getPath("userData"), "platform-data")),
      startupTimeoutMs: TEST_MODE ? 15_000 : 30_000,
      maxRestarts: TEST_MODE ? 1 : 3,
    });
    backend.on("state", sendBackendState);
    registerIpc();
    createWindow();
    backend.start().catch((error) => sendBackendState({
      ...backend.publicState(),
      phase: "error",
      message: error.message,
    }));
  });

  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", (event) => {
    if (allowingQuit || !backend) return;
    event.preventDefault();
    if (!quitPromise) {
      quitPromise = backend.dispose().catch(() => {}).finally(() => {
        allowingQuit = true;
        app.quit();
      });
    }
  });
}
