import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './helpers/dom-shim.mjs';
import { createI18n } from '../js/core/i18n.js';
import { createEmpireDesigns } from '../js/views/empire-designs.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
const next = () => new Promise(resolve => setImmediate(resolve));

function fixture(locale) {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const path = 'launch/empire-designs?locale=' + locale;
  const writes = [];
  const state = {
    file_exists: true, game_running: false, backup_available: false,
    designs: [{ key: 'stable', name: '玩家 #1', spawn_enabled: 'yes' }],
  };
  const api = {
    async get(url) {
      assert.equal(url, path);
      return { ok: true, data: state };
    },
    async post(url, body) {
      assert.equal(url, path);
      writes.push(body);
      if (state.game_running) return { ok: false, error: { payload: { code: 'game_already_running' } } };
      state.backup_available = true;
      state.designs[0].spawn_enabled = body.restore ? 'yes' : body.spawn_enabled;
      return { ok: true, data: state };
    },
  };
  return { ...createEmpireDesigns({ api, t: i18n.t, i18n }), state, writes };
}

for (const [locale, catalog] of [['en', en], ['zh-CN', zh]]) {
  test(locale + ' only explicit edits post a template key and restore is one click', async () => {
    const { panel, refresh, writes } = fixture(locale);
    const modes = () => panel.querySelectorAll('.term-design-row button');
    await refresh();
    assert.ok(panel.textContent.includes(catalog['launch.designs.persist']));
    assert.ok(panel.textContent.includes(catalog['launch.designs.slots']));
    assert.ok(panel.textContent.includes('玩家 #1'));
    assert.equal(panel.querySelector('.term-design-backup button'), null);
    modes()[0].dispatch('click');
    assert.deepEqual(writes, []);
    for (const [index, value] of [[2, 'always'], [1, 'no'], [0, 'yes']]) {
      modes()[index].dispatch('click');
      await next();
      assert.deepEqual(writes.at(-1), { key: 'stable', spawn_enabled: value });
      assert.equal(modes()[index].getAttribute('aria-pressed'), 'true');
    }
    panel.querySelector('.term-design-backup button').dispatch('click');
    await next();
    assert.equal(writes.length, 4);
    assert.deepEqual(writes.at(-1), { restore: true });
    assert.ok(panel.textContent.includes(catalog['launch.designs.restored']));
  });

  test(locale + ' missing file and running game give a reason and block changes', async () => {
    const { panel, refresh, state, writes } = fixture(locale);
    await refresh();
    state.game_running = true;
    panel.querySelectorAll('.term-design-row button')[2].dispatch('click');
    await next();
    assert.ok(panel.textContent.includes(catalog['launch.designs.running']));
    state.backup_available = true;
    await refresh();
    assert.equal(panel.querySelectorAll('button').length, 4);
    assert.ok(panel.querySelectorAll('button').every(button => button.disabled));
    assert.ok(panel.textContent.includes(catalog['launch.designs.running']));
    Object.assign(state, { game_running: false, file_exists: false, designs: [], backup_available: false });
    await refresh();
    assert.ok(panel.textContent.includes(catalog['launch.designs.missing']));
    assert.equal(panel.querySelectorAll('button').length, 0);
    assert.equal(writes.length, 1);
  });
}
