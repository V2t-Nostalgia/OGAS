// Locale registry — the single place where user-interface languages are declared.
//
// English (en) is the reference catalog and the fallback for every lookup; it is
// always bundled. Additional locales are loaded lazily when selected.
//
// To add a locale (see docs/I18N.md):
//   1. create js/locales/<id>.js exporting a default flat catalog that uses the
//      same keys and {placeholders} as en.js (missing keys fall back to English);
//   2. append one entry to LOCALES below;
//   3. run `npm test` (apps/desktop) — the catalog consistency test covers every
//      registered locale automatically.

import { createI18n, resolveLocale } from '../core/i18n.js';
import en from './en.js';

export const DEFAULT_LOCALE = 'en';

// { id: BCP 47 tag, name: native display name, dir: 'ltr' | 'rtl', load: () => import(...) }
export const LOCALES = Object.freeze([
  Object.freeze({ id: 'en', name: 'English', dir: 'ltr', load: async () => ({ default: en }) }),
  Object.freeze({ id: 'zh-CN', name: '简体中文', dir: 'ltr', load: () => import('./zh-CN.js') }),
]);

export function findLocale(id) { return LOCALES.find((l) => l.id === id) || null; }

// Resolve a preference ('auto' or an id) to a registered locale id.
export function chooseLocale(pref, systemLanguages = []) {
  const ids = LOCALES.map((l) => l.id);
  if (pref && pref !== 'auto' && ids.includes(pref)) return pref;
  return resolveLocale(systemLanguages.length ? systemLanguages : ['auto'], ids, DEFAULT_LOCALE);
}

// Build an i18n instance with English loaded and the preferred locale applied.
// Shared by the main bridge window and the in-game overlay.
export async function createAppI18n(pref, systemLanguages = []) {
  const meta = Object.fromEntries(LOCALES.map((l) => [l.id, { dir: l.dir, name: l.name }]));
  const i18n = createI18n({ catalogs: { en }, locale: DEFAULT_LOCALE, fallback: DEFAULT_LOCALE, meta });
  await applyLocale(i18n, pref, systemLanguages);
  return i18n;
}

export async function applyLocale(i18n, pref, systemLanguages = []) {
  const id = chooseLocale(pref, systemLanguages);
  const entry = findLocale(id);
  if (entry && id !== DEFAULT_LOCALE && !i18n.locales().includes(id)) {
    try {
      const mod = await entry.load();
      i18n.register(id, (mod && mod.default) || {}, { dir: entry.dir, name: entry.name });
    } catch (e) {
      console.warn(`locale ${id} failed to load; using English`, e);
      return i18n.setLocale(DEFAULT_LOCALE);
    }
  }
  return i18n.setLocale(id);
}

export function systemLanguages() {
  try { return [...(navigator.languages || []), navigator.language].filter(Boolean); } catch { return []; }
}
