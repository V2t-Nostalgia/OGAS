import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createI18n, resolveLocale, compareCatalog, placeholders } from '../js/core/i18n.js';
import { LOCALES, chooseLocale, createAppI18n } from '../js/locales/index.js';
import { parseGameDate, formatGameDate, toDayIndex, addDays, diffDays, compareGameDates } from '../js/core/gamedate.js';
import { normalizeError, createApi, waitForJob } from '../js/core/api.js';
import { normalizePrefs, deepMerge, effectiveReducedMotion, effectiveQuality } from '../js/logic/prefs.js';
import { emphasisFor, orderResources, monthsToDepletion, sortAttention, diplomacyVisible } from '../js/logic/overview.js';
import en from '../js/locales/en.js';

test('i18n falls back region → base language → en → key, interpolates', () => {
  const i = createI18n({ catalogs: { en: { a: 'A {n}', b: 'B' }, 'xx-YY': { a: 'X {n}' } }, locale: 'xx-YY' });
  assert.equal(i.t('a', { n: 2 }), 'X 2');
  assert.equal(i.t('b'), 'B');
  assert.equal(i.t('missing'), 'missing');
  assert.deepEqual(i.missing(), ['missing']);
  assert.equal(i.t('missing', { default: 'Fallback {x}', x: 1 }), 'Fallback 1');
  assert.equal(resolveLocale('xx', ['en', 'xx-YY']), 'xx-YY');
  assert.equal(resolveLocale('fr-FR', ['en', 'xx-YY']), 'en');
  assert.equal(resolveLocale('auto', ['en']), 'en');
  assert.equal(resolveLocale(['fr-FR', 'xx-ZZ'], ['en', 'xx-YY']), 'xx-YY', 'a list is tried in order');
});

test('i18n plural categories and locale number formatting', () => {
  const i = createI18n({ catalogs: { en: { 'ev.one': '{n} event', 'ev.other': '{n} events', solo: '{n} things' } } });
  assert.equal(i.plural('ev', 1), '1 event');
  assert.equal(i.plural('ev', 0), '0 events');
  assert.equal(i.plural('ev', 1200), '1,200 events', 'n is formatted for the locale');
  assert.equal(i.plural('solo', 3), '3 things', 'a key without categories still works');
  assert.equal(i.number(1234.5, { maximumFractionDigits: 1 }), '1,234.5');
  assert.equal(i.number(null), '—');
  assert.equal(i.dir, 'ltr');
});

test('locale registry: English is the reference; every registered locale is consistent with it', async () => {
  assert.ok(LOCALES.length >= 1);
  assert.equal(LOCALES[0].id, 'en');
  assert.equal(chooseLocale('auto', ['xx-QQ']), 'en', 'unknown system languages fall back to English');
  assert.equal(chooseLocale('en'), 'en');
  for (const entry of LOCALES) {
    const mod = await entry.load();
    const cat = mod.default;
    assert.ok(cat && typeof cat === 'object', `${entry.id} exports a catalog`);
    assert.ok(['ltr', 'rtl'].includes(entry.dir), `${entry.id} declares a direction`);
    const report = compareCatalog(en, cat);
    assert.deepEqual(report.unknown, [], `${entry.id}: keys that do not exist in en.js`);
    assert.deepEqual(report.placeholderMismatch, [], `${entry.id}: {placeholders} must match en.js`);
  }
  const i = await createAppI18n('auto', ['en-GB']);
  assert.equal(i.locale, 'en');
  assert.equal(i.t('nav.overview'), 'Overview');
});

test('catalog report finds placeholder drift and unknown keys', () => {
  const ref = { a: 'Hello {name}', 'p.one': '{n} item', 'p.other': '{n} items' };
  const r = compareCatalog(ref, { a: 'Hi {who}', 'p.one': 'one item', 'p.few': '{n} itemy', zzz: 'x' });
  assert.deepEqual(r.unknown, ['zzz']);
  assert.deepEqual(r.placeholderMismatch.map((m) => m.key), ['a']);
  assert.deepEqual(placeholders('{a} and {b} and {a}'), ['a', 'b']);
});

test('GameDate math (12×30)', () => {
  assert.deepEqual(parseGameDate('2231.04.12'), { year: 2231, month: 4, day: 12 });
  assert.equal(parseGameDate('2231.13.01'), null);
  assert.equal(formatGameDate({ year: 2231, month: 4, day: 2 }), '2231.04.02');
  assert.deepEqual(addDays('2231.12.30', 1), { year: 2232, month: 1, day: 1 });
  assert.equal(diffDays('2232.01.01', '2231.01.01'), 360);
  assert.ok(compareGameDates('2231.01.01', null) < 0);
  assert.equal(toDayIndex('bad'), null);
});

test('api: unknown operation is classified unavailable; missing bridge is honest', async () => {
  assert.equal(normalizeError({ message: 'Unknown platform operation: bridge/overview', status: 400 }).kind, 'unavailable');
  assert.equal(normalizeError({ message: 'bad', status: 400 }).kind, 'validation');
  assert.equal(normalizeError({ message: 'x', status: 503 }).kind, 'internal');
  const none = createApi(undefined);
  const r = await none.get('status');
  assert.equal(r.ok, false);
  assert.equal(r.error.kind, 'no_bridge');
  const seen = [];
  const api = createApi({ backend: { request: async (req) => { seen.push(req); return { ok: true, data: { x: 1 } }; } } });
  assert.deepEqual((await api.post('identity/confirm', { country_id: 3 })).data, { x: 1 });
  assert.deepEqual(seen[0], { path: '/api/platform/identity/confirm', method: 'POST', body: { country_id: 3 } });
  const thrower = createApi({ backend: { request: async () => { throw new Error('ECONNREFUSED'); } } });
  assert.equal((await thrower.get('status')).error.kind, 'transport');
});

test('waitForJob polls until terminal and survives transport blips', async () => {
  const states = [{ ok: false, error: { kind: 'transport', message: 'x' } }, { ok: true, data: { job: { job_id: 'j', state: 'running' } } }, { ok: true, data: { job: { job_id: 'j', state: 'completed', result: 1 } } }];
  const api = { get: async () => states.shift() };
  const r = await waitForJob(api, { job_id: 'j', state: 'queued' }, { sleep: async () => {} });
  assert.equal(r.ok, true);
  assert.equal(r.job.result, 1);
  const f = await waitForJob({ get: async () => ({ ok: true, data: { job: { job_id: 'j', state: 'failed', error: 'boom' } } }) }, { job_id: 'j', state: 'queued' }, { sleep: async () => {} });
  assert.equal(f.ok, false);
  assert.equal(f.error.message, 'boom');
});

test('prefs normalize and merge', () => {
  const p = normalizePrefs({ sound: { master: 4 }, quality: { level: 'ultra' }, theme: { default: 'Bad Id' }, notifications: { durations: { info: 10 } } });
  assert.equal(p.sound.master, 1);
  assert.equal(p.quality.level, 'auto');
  assert.equal(p.theme.default, 'blue-white-star');
  assert.equal(p.notifications.durations.info, 2000);
  assert.equal(p.developer.enabled, false, 'developer mode off by default');
  assert.deepEqual(deepMerge({ a: { b: 1, c: 2 } }, { a: { b: 3 } }), { a: { b: 3, c: 2 } });
  assert.equal(effectiveReducedMotion({ quality: { reducedMotion: 'system' } }, true), true);
  assert.equal(effectiveReducedMotion({ quality: { reducedMotion: 'off' } }, true), false);
  assert.equal(effectiveQuality({ quality: { level: 'auto' } }, { width: 3840, height: 2160, dpr: 1 }), 'medium');
  assert.equal(effectiveQuality({ quality: { level: 'auto' } }, { onBattery: true }), 'low');
});

test('overview emphasis and ordering', () => {
  assert.equal(emphasisFor({ posture: 'peace' }), 'economy');
  assert.equal(emphasisFor({ posture: 'war' }), 'military');
  assert.equal(emphasisFor({ posture: 'unknown', wars: [{}] }), 'military');
  assert.equal(emphasisFor(null), 'balanced');
  assert.deepEqual(orderResources([{ key: 'zzz' }, { key: 'sr_living_metal' }, { key: 'minerals' }, { key: 'energy' }]).map((r) => r.key), ['energy', 'minerals', 'sr_living_metal', 'zzz']);
  assert.equal(monthsToDepletion(100, -10), 10);
  assert.equal(monthsToDepletion(100, 5), null);
  assert.deepEqual(sortAttention([{ severity: 'info' }, { severity: 'critical' }]).map((a) => a.severity), ['critical', 'info']);
  assert.equal(diplomacyVisible({ diplomacy: { available: false } }), false);
});
