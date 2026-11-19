"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const listeners = {
  "backend:state": new Set(),
  "packs:changed": new Set(),
  "overlay:state": new Set(),
  "app:window-state": new Set(),
  "app:power-state": new Set(),
  "app:route": new Set(),
};
for (const [channel, set] of Object.entries(listeners)) {
  ipcRenderer.on(channel, (_event, value) => {
    for (const listener of set) listener(value);
  });
}

function subscribe(channel) {
  return (listener) => {
    if (typeof listener !== "function") throw new TypeError("listener 必须是函数");
    listeners[channel].add(listener);
    return () => listeners[channel].delete(listener);
  };
}

contextBridge.exposeInMainWorld("ogasDesktop", Object.freeze({
  backend: Object.freeze({
    state: () => ipcRenderer.invoke("backend:state"),
    request: (request) => ipcRenderer.invoke("backend:request", request),
    restart: () => ipcRenderer.invoke("backend:restart"),
    logs: () => ipcRenderer.invoke("backend:logs"),
    onStateChanged: subscribe("backend:state"),
  }),
  settings: Object.freeze({
    get: () => ipcRenderer.invoke("settings:get"),
    set: (settings) => ipcRenderer.invoke("settings:set", settings),
  }),
  preferences: Object.freeze({
    get: () => ipcRenderer.invoke("preferences:get"),
    set: (patch) => ipcRenderer.invoke("preferences:set", patch),
  }),
  dialogs: Object.freeze({
    chooseGame: () => ipcRenderer.invoke("dialog:choose-game"),
    chooseDirectory: (title) => ipcRenderer.invoke("dialog:choose-directory", title),
    chooseModuleArchive: (title) => ipcRenderer.invoke("dialog:choose-module-archive", title),
    chooseSave: (title) => ipcRenderer.invoke("dialog:choose-save", title),
  }),
  modules: Object.freeze({
    bundled: () => ipcRenderer.invoke("modules:bundled"),
  }),
  packs: Object.freeze({
    list: () => ipcRenderer.invoke("packs:list"),
    install: (kind) => ipcRenderer.invoke("packs:install", kind),
    remove: (kind, id) => ipcRenderer.invoke("packs:remove", kind, id),
    onChanged: subscribe("packs:changed"),
  }),
  overlay: Object.freeze({
    state: () => ipcRenderer.invoke("overlay:state"),
    configure: (patch) => ipcRenderer.invoke("overlay:configure", patch),
    setExpanded: (expanded) => ipcRenderer.invoke("overlay:set-expanded", expanded),
    toggle: () => ipcRenderer.invoke("overlay:toggle"),
    setInteractive: (interactive) => ipcRenderer.invoke("overlay:set-interactive", interactive),
    dragBy: (dx, dy) => ipcRenderer.invoke("overlay:drag-by", dx, dy),
    endDrag: () => ipcRenderer.invoke("overlay:end-drag"),
    onState: subscribe("overlay:state"),
  }),
  app: Object.freeze({
    info: () => ipcRenderer.invoke("app:info"),
    windowState: () => ipcRenderer.invoke("app:window-state"),
    focusMain: (route) => ipcRenderer.invoke("app:focus-main", route),
    onWindowState: subscribe("app:window-state"),
    onPowerState: subscribe("app:power-state"),
    onRoute: subscribe("app:route"),
  }),
}));
