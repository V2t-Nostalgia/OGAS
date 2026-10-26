"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const stateListeners = new Set();
ipcRenderer.on("backend:state", (_event, state) => {
  for (const listener of stateListeners) listener(state);
});

contextBridge.exposeInMainWorld("ogasDesktop", Object.freeze({
  backend: Object.freeze({
    state: () => ipcRenderer.invoke("backend:state"),
    request: (request) => ipcRenderer.invoke("backend:request", request),
    restart: () => ipcRenderer.invoke("backend:restart"),
    logs: () => ipcRenderer.invoke("backend:logs"),
    onStateChanged: (listener) => {
      if (typeof listener !== "function") throw new TypeError("state listener 必须是函数");
      stateListeners.add(listener);
      return () => stateListeners.delete(listener);
    },
  }),
  settings: Object.freeze({
    get: () => ipcRenderer.invoke("settings:get"),
    set: (settings) => ipcRenderer.invoke("settings:set", settings),
  }),
  dialogs: Object.freeze({
    chooseGame: () => ipcRenderer.invoke("dialog:choose-game"),
    chooseDirectory: (title) => ipcRenderer.invoke("dialog:choose-directory", title),
    chooseModuleArchive: () => ipcRenderer.invoke("dialog:choose-module-archive"),
  }),
  modules: Object.freeze({
    bundled: () => ipcRenderer.invoke("modules:bundled"),
  }),
  app: Object.freeze({
    info: () => ipcRenderer.invoke("app:info"),
  }),
}));
