import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';
import { compareCatalog, placeholders } from '../js/core/i18n.js';
import { createAppI18n, applyLocale, chooseLocale } from '../js/locales/index.js';
import { validateCinematic } from '../js/logic/packs.js';
import { createTimelinePlayer } from '../js/logic/timeline.js';

test('Simplified Chinese is complete and preserves every named parameter', () => {
  assert.deepEqual(compareCatalog(en, zh), { unknown: [], placeholderMismatch: [], untranslated: [] });
  for (const [key, value] of Object.entries(en)) {
    assert.equal(typeof zh[key], 'string', key);
    assert.ok(zh[key].trim(), key);
    assert.deepEqual(placeholders(zh[key]), placeholders(value), key);
  }
});

test('Chinese selection, switching, plurals and game-data parameters', async () => {
  assert.equal(chooseLocale('auto', ['zh-CN', 'en']), 'zh-CN');
  assert.equal(chooseLocale('auto', ['zh-Hans-SG']), 'zh-CN');
  assert.equal(chooseLocale('en', ['zh-CN']), 'en');
  const i = await createAppI18n('zh-CN');
  assert.equal(i.locale, 'zh-CN');
  assert.equal(i.dir, 'ltr');
  assert.equal(i.t('nav.overview'), '总览');
  assert.ok(i.t('login.language', { name: '简体中文' }).includes('简体中文'));
  assert.ok(i.plural('ovl.beacon.pending', 2).includes('2'));
  const name = 'Synthetic Fixture Concord';
  assert.ok(i.t('cinematic.empire', { empire: name }).includes(name));
  await applyLocale(i, 'en');
  assert.equal(i.t('nav.overview'), 'Overview');
  await applyLocale(i, 'zh-CN');
  assert.equal(i.t('nav.overview'), '总览');
  assert.deepEqual(i.missing(), []);
});

test('official cinematic translates authored text without changing readiness or game data', async () => {
  const input = JSON.parse(fs.readFileSync(new URL('../packs/cinematics/ogas-official/cinematic.json', import.meta.url), 'utf8'));
  const validated = validateCinematic(input);
  assert.equal(validated.ok, true);
  assert.equal(validated.cinematic.steps.filter(s => s.text_key).length, 4);
  const i = await createAppI18n('zh-CN');
  const player = createTimelinePlayer(validated.cinematic, {
    vars: { empire: 'Fixture', save: 'fixture.sav', game_date: '2231.04.12' },
    messages: { translate: i.t },
  });
  const output = [];
  for (let n = 0; n < 150 && !player.done; n++) output.push(...player.advance(100, {}));
  assert.equal(player.done, false, 'translated animation still waits for actual readiness');
  for (let n = 0; n < 100 && !player.done; n++) {
    output.push(...player.advance(100, { startup: { ready: true, steps: [{ id: 'backend', label: '平台后端', state: 'ok' }] } }));
  }
  const text = output.filter(c => c.text).map(c => c.text).join('\n');
  assert.ok(text.includes('OGAS 中央计算机'));
  assert.ok(text.includes('操作员所属帝国：Fixture'));
  assert.ok(text.includes('游戏日期 2231.04.12'));
  assert.ok(text.includes('指挥舰桥 · 启动'));
  assert.equal(player.result.ready, true);
});
