"use strict";
const { t } = require("./localization");

// Bridge UI preferences. The renderer owns the schema; the main process only
// enforces size/shape limits and reads the overlay.* keys it applies itself.

const fs = require("node:fs");
const path = require("node:path");

const MAX_BYTES = 64 * 1024;
const OVERLAY_CORNERS = new Set(["top-left", "top-right", "bottom-left", "bottom-right"]);
const DEFAULT_OVERLAY = Object.freeze({
  enabled: true,
  corner: "top-right",
  hotkey: "Alt+Shift+O",
  beaconHidden: false,
  position: null,
});

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function mergePatch(target, patch, depth = 0) {
  if (depth > 8) throw new Error(t("desktop.prefs_depth"));
  const result = { ...target };
  for (const [key, value] of Object.entries(patch)) {
    if (key === "__proto__" || key === "constructor" || key === "prototype") continue;
    if (value === null) delete result[key];
    else if (isObject(value) && isObject(result[key])) result[key] = mergePatch(result[key], value, depth + 1);
    else result[key] = value;
  }
  return result;
}

function normalizeOverlay(value) {
  const overlay = { ...DEFAULT_OVERLAY, ...(isObject(value) ? value : {}) };
  overlay.enabled = overlay.enabled !== false;
  overlay.beaconHidden = overlay.beaconHidden === true;
  if (!OVERLAY_CORNERS.has(overlay.corner)) overlay.corner = DEFAULT_OVERLAY.corner;
  overlay.hotkey = typeof overlay.hotkey === "string" && overlay.hotkey.length <= 64 ? overlay.hotkey : DEFAULT_OVERLAY.hotkey;
  const position = overlay.position;
  overlay.position = isObject(position) && Number.isFinite(position.x) && Number.isFinite(position.y)
    ? { x: Math.round(position.x), y: Math.round(position.y) }
    : null;
  return overlay;
}

class PreferencesStore {
  constructor(filePath, options = {}) {
    if (!filePath) throw new Error("PreferencesStore requires a file path");
    this.filePath = filePath;
    this.fs = options.fsImpl || fs;
    this.value = {};
    this.lastError = null;
  }

  load() {
    this.value = {};
    this.lastError = null;
    try {
      const raw = JSON.parse(this.fs.readFileSync(this.filePath, "utf8"));
      if (!isObject(raw)) throw new Error(t("desktop.prefs_object"));
      this.value = raw;
    } catch (error) {
      if (error?.code !== "ENOENT") this.lastError = error.message;
    }
    return this.get();
  }

  get() {
    return JSON.parse(JSON.stringify(this.value));
  }

  overlay() {
    return normalizeOverlay(this.value.overlay);
  }

  set(patch) {
    if (!isObject(patch)) throw new Error(t("desktop.prefs_patch"));
    const next = mergePatch(this.value, patch);
    const encoded = JSON.stringify(next, null, 2);
    if (Buffer.byteLength(encoded) > MAX_BYTES) throw new Error(t("desktop.prefs_size"));
    this.fs.mkdirSync(path.dirname(this.filePath), { recursive: true });
    const temporary = `${this.filePath}.${process.pid}.tmp`;
    this.fs.writeFileSync(temporary, `${encoded}\n`, { encoding: "utf8", mode: 0o600 });
    this.fs.renameSync(temporary, this.filePath);
    this.value = next;
    this.lastError = null;
    return this.get();
  }
}

module.exports = { DEFAULT_OVERLAY, PreferencesStore, mergePatch, normalizeOverlay };
