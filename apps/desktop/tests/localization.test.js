"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { initializeLocalization, t } = require("../src/localization");
const { sameAppDocument } = require("../src/navigation");
const { assertApiPath, parseReadiness, BackendController } = require("../src/backend-controller");
const { mergePatch } = require("../src/preferences-store");

test("native messages follow current saved locale without changing validation", async () => {
  let locale = "zh-CN";
  await initializeLocalization(() => locale, () => ["en-US"]);
  assert.equal(t("desktop.choose_save"), "群星存档");
  assert.throws(() => assertApiPath("https://evil.invalid"), /仅允许/);
  assert.throws(() => parseReadiness('{"event":"ready","port":0,"token":"12345678"}'), /端口无效/);
  assert.throws(() => mergePatch({}, {}, 9), /嵌套层数/);
  const backend = new BackendController({ commandFactory: () => ({ command: 'unused' }) });
  await assert.rejects(backend.request('/api/platform/status'), error => error.code === 'BACKEND_UNAVAILABLE' && error.message.includes('尚未就绪'));
  locale = "en";
  assert.equal(t("desktop.choose_save"), "Stellaris save");
  assert.throws(() => assertApiPath("https://evil.invalid"), /only permits/);
  assert.throws(() => mergePatch({}, {}, 9), /nested too deeply/);
});

test("language reload permits only the same app document, never external navigation", () => {
  for (const current of ["ogas://app/index.html#/settings/language", "ogas://app/overlay.html"]) {
    assert.equal(sameAppDocument(current, current), true);
    assert.equal(sameAppDocument(current.split('#')[0], current), true);
    for (const target of ["https://app/index.html", "file:///index.html", "javascript:alert(1)", "ogas://evil/index.html", "ogas://app:9/index.html", "ogas://user@app/index.html", "ogas://app/other.html", "ogas://app/index.html?x=1"]) {
      assert.equal(sameAppDocument(target, current), false, target);
    }
  }
});
