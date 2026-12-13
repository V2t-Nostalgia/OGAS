"use strict";
const { t } = require("./localization");

const fs = require("node:fs");
const path = require("node:path");

const DEFAULT_SETTINGS = Object.freeze({
  schemaVersion: 1,
  setupComplete: false,
  session: {
    session_id: "",
    name: "",
    save_path: "",
    save_directory: "",
    game_root: "",
    native_endpoint: "",
  },
  model: {
    base_url: "",
    model: "",
    provider: "openai",
    transport: "responses",
    model_context_window_tokens: null,
    max_input_tokens: null,
    max_output_tokens: null,
  },
});

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function validTokenBudget(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function cleanString(value, max = 4096) {
  if (value === undefined || value === null) return "";
  return String(value).trim().slice(0, max);
}

function validateUrl(value, label, allowEmpty = true) {
  const text = cleanString(value);
  if (!text && allowEmpty) return "";
  let parsed;
  try {
    parsed = new URL(text);
  } catch {
    throw new Error(t("desktop.url_invalid", { label }));
  }
  if (!["http:", "https:"].includes(parsed.protocol)) {
    throw new Error(t("desktop.url_scheme", { label }));
  }
  return text;
}

function validateNativeEndpoint(value) {
  const text = cleanString(value);
  if (!text) return "";
  if (/^https?:\/\//i.test(text) || /^\\\\\.\\pipe\\[^\\]+/i.test(text) || text.startsWith("/")) {
    return text;
  }
  throw new Error(t("desktop.native_endpoint"));
}

class SettingsStore {
  constructor(filePath, options = {}) {
    if (!filePath) throw new Error("SettingsStore 需要文件路径");
    this.filePath = filePath;
    this.fs = options.fsImpl || fs;
    this.safeStorage = options.safeStorage || null;
    this.settings = clone(DEFAULT_SETTINGS);
    this.encryptedApiKey = "";
    this.lastError = null;
  }

  load() {
    this.settings = clone(DEFAULT_SETTINGS);
    this.encryptedApiKey = "";
    this.lastError = null;
    try {
      const raw = JSON.parse(this.fs.readFileSync(this.filePath, "utf8"));
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new Error(t("desktop.settings_object"));
      this.settings.setupComplete = raw.setupComplete === true;
      for (const group of ["session", "model"]) {
        if (!raw[group] || typeof raw[group] !== "object") continue;
        for (const key of Object.keys(DEFAULT_SETTINGS[group])) {
          const value = raw[group][key];
          if (DEFAULT_SETTINGS[group][key] === null) {
            if (validTokenBudget(value)) this.settings[group][key] = value;
          } else if (typeof value === "string") {
            this.settings[group][key] = cleanString(value);
          }
        }
      }
      if (typeof raw.modelApiKeyEncrypted === "string") {
        this.encryptedApiKey = raw.modelApiKeyEncrypted;
      }
    } catch (error) {
      if (error?.code !== "ENOENT") this.lastError = error.message;
    }
    return this.publicSettings();
  }

  publicSettings() {
    return {
      ...clone(this.settings),
      hasModelApiKey: Boolean(this.encryptedApiKey),
    };
  }

  getModelApiKey() {
    if (!this.encryptedApiKey) return "";
    if (!this.safeStorage?.isEncryptionAvailable) return "";
    try {
      return this.safeStorage.decryptString(Buffer.from(this.encryptedApiKey, "base64"));
    } catch {
      this.lastError = t("desktop.decrypt_failed");
      return "";
    }
  }

  save(input) {
    if (!input || typeof input !== "object" || Array.isArray(input)) {
      throw new Error(t("desktop.settings_invalid"));
    }
    const next = clone(this.settings);
    next.setupComplete = input.setupComplete === true;
    const session = input.session && typeof input.session === "object" ? input.session : input;
    const model = input.model && typeof input.model === "object" ? input.model : {};
    for (const key of Object.keys(DEFAULT_SETTINGS.session)) {
      if (session[key] !== undefined) next.session[key] = cleanString(session[key]);
    }
    for (const key of Object.keys(DEFAULT_SETTINGS.model)) {
      const value = model[key];
      if (value === undefined) continue;
      if (DEFAULT_SETTINGS.model[key] === null) {
        if (value !== null && !validTokenBudget(value)) throw new Error(t("desktop.model_budget_invalid"));
        next.model[key] = value;
      } else {
        next.model[key] = cleanString(value);
      }
    }
    next.model.base_url = validateUrl(next.model.base_url, t("desktop.model_endpoint"));
    next.session.native_endpoint = validateNativeEndpoint(next.session.native_endpoint);
    next.model.provider = cleanString(next.model.provider, 80) || "openai";
    next.model.transport = cleanString(next.model.transport, 80) || "responses";

    let encryptedApiKey = this.encryptedApiKey;
    if (input.modelApiKey !== undefined) {
      const key = cleanString(input.modelApiKey, 16_384);
      if (!key) {
        encryptedApiKey = "";
      } else {
        if (!this.safeStorage?.isEncryptionAvailable?.()) {
          throw new Error(t("desktop.secure_storage"));
        }
        encryptedApiKey = this.safeStorage.encryptString(key).toString("base64");
      }
    }

    this.fs.mkdirSync(path.dirname(this.filePath), { recursive: true });
    const temporary = `${this.filePath}.${process.pid}.tmp`;
    const payload = { ...next, modelApiKeyEncrypted: encryptedApiKey };
    this.fs.writeFileSync(temporary, `${JSON.stringify(payload, null, 2)}\n`, {
      encoding: "utf8",
      mode: 0o600,
    });
    this.fs.renameSync(temporary, this.filePath);
    this.settings = next;
    this.encryptedApiKey = encryptedApiKey;
    this.lastError = null;
    return this.publicSettings();
  }
}

module.exports = { DEFAULT_SETTINGS, SettingsStore, validateNativeEndpoint, validateUrl };
