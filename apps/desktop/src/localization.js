"use strict";

// Electron and renderer use the same catalog and locale resolution. Load before
// creating windows; accessors keep subsequent native dialogs in the saved locale.
const { createI18n } = require("../bridge/js/core/i18n.js");
let i18n = createI18n({ catalogs: { en: require("../bridge/js/locales/desktop-en.js").default } });
let preference = () => "en";
let languages = () => ["en"];
let chooseLocale = () => "en";
async function initializeLocalization(getPreference, getLanguages) {
  preference = getPreference || preference;
  languages = getLanguages || languages;
  const core = await import("../bridge/js/core/i18n.js");
  const registry = await import("../bridge/js/locales/index.js");
  const en = (await import("../bridge/js/locales/en.js")).default;
  const zh = (await import("../bridge/js/locales/zh-CN.js")).default;
  chooseLocale = registry.chooseLocale;
  i18n = core.createI18n({ catalogs: { en, "zh-CN": zh } });
}
function t(key, params) {
  i18n.setLocale(chooseLocale(preference(), languages()));
  return i18n.t(key, params);
}
module.exports = { initializeLocalization, t };
