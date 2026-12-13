"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const os = require("node:os");
const fs = require("node:fs");
const { SettingsStore } = require("../src/settings-store");

const encryption = {
  isEncryptionAvailable: () => true,
  encryptString: (value) => Buffer.from(`encrypted:${value}`, "utf8"),
  decryptString: (value) => value.toString("utf8").replace(/^encrypted:/, ""),
};

test("stores secrets encrypted and round-trips only public settings", (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-settings-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, "settings.json");
  const store = new SettingsStore(file, { safeStorage: encryption });
  store.load();
  const saved = store.save({
    setupComplete: true,
    session: { name: "Session A", session_id: "s-a", game_root: "C:\\Games\\Stellaris" },
    model: { base_url: "https://models.example.invalid/v1", model: "model-a", provider: "openai", transport: "responses" },
    modelApiKey: "very-secret-key",
  });
  assert.equal(saved.hasModelApiKey, true);
  assert.equal(Object.hasOwn(saved, "modelApiKey"), false);
  const raw = fs.readFileSync(file, "utf8");
  assert.equal(raw.includes("very-secret-key"), false);
  const loaded = new SettingsStore(file, { safeStorage: encryption });
  const settings = loaded.load();
  assert.equal(settings.setupComplete, true);
  assert.equal(settings.session.name, "Session A");
  assert.equal(loaded.getModelApiKey(), "very-secret-key");
});

test("refuses plaintext secret fallback and invalid endpoint values", (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-settings-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, "settings.json");
  const unavailable = new SettingsStore(file, { safeStorage: { isEncryptionAvailable: () => false } });
  unavailable.load();
  assert.throws(() => unavailable.save({ setupComplete: false, modelApiKey: "secret" }), /secure storage is unavailable/);
  const store = new SettingsStore(file, { safeStorage: encryption });
  store.load();
  assert.throws(() => store.save({ setupComplete: false, model: { base_url: "file:///bad" } }), /HTTP/);
  assert.throws(() => store.save({ setupComplete: false, session: { native_endpoint: "not-a-url" } }), /URL/);
  const saved = store.save({ setupComplete: false, session: { native_endpoint: "\\\\.\\pipe\\iag-stellaris-native" } });
  assert.equal(saved.session.native_endpoint, "\\\\.\\pipe\\iag-stellaris-native");
});

test("round-trips optional model token budgets as numbers and clears overrides", (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-settings-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, "settings.json");
  const store = new SettingsStore(file);
  assert.equal(store.load().model.model_context_window_tokens, null);
  const model = { model_context_window_tokens: 64000, max_input_tokens: 50000, max_output_tokens: 6500 };
  store.save({ model });
  const reloaded = new SettingsStore(file);
  for (const [name, value] of Object.entries(model)) assert.equal(reloaded.load().model[name], value);
  assert.throws(() => reloaded.save({ model: { max_output_tokens: 1.5 } }), /positive whole number/);
  reloaded.save({ model: { max_input_tokens: null } });
  assert.equal(store.load().model.max_input_tokens, null);
  assert.equal(store.load().model.max_output_tokens, 6500);
});
