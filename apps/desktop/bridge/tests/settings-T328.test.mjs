
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './helpers/dom-shim.mjs';
import { normalizePrefs } from '../js/logic/prefs.js';
import { createI18n } from '../js/core/i18n.js';
import { createApi } from '../js/core/api.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
const { createSettingsPage } = await import('../js/views/settings.js');

function settings(locale, status, request) {
  const i18n = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const desktop = { backend: { request } };
  const ctx = {
    i18n, t: i18n.t, identity: { country_id: 3 }, desktop,
    store: { get: key => key === 'status' ? { data: status } : { data: null }, on: () => () => {} },
    prefs: { get: () => normalizePrefs({ developer: { enabled: true } }) },
    packs: { current: { themes: [], cinematics: [] } }, themeEngine: { current: null },
    sound: { play() {} }, data: { refresh() {} }, can: () => ({ ok: false }), api: createApi(desktop, { t: i18n.t }),
  };
  return createSettingsPage(ctx);
}

test('T328 query rejects empty or whitespace and preserves a trimmed query on a localized refusal', async t => {
  const posts = [];
  const page = settings('zh-CN', null, async request => {
    posts.push(request);
    return { ok: false, error: { status: 400, payload: { error: 'Raw test diagnostic',
      error_message: { key: 'platform.error.rules_game_installation', params: {} } } } };
  });
  t.after(() => page.destroy());
  page.onShow(['developer']);
  const button = page.el.querySelectorAll('button').find(n => n.textContent === '查询');
  const input = page.el.querySelector("input");
  const click = async () => { for (const listener of button.listeners.get('click') || []) await listener({ target: button }); };
  assert.equal(button.disabled, true);
  input.value = ' \t ';
  input.dispatch('input');
  assert.equal(button.disabled, true);
  await click();
  assert.equal(posts.length, 0);
  input.value = '  building_research_lab  ';
  input.dispatch('input');
  assert.equal(button.disabled, false);
  await click();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].body.query, 'building_research_lab');
  assert.match(page.el.textContent, /请先在设置中选择群星安装位置/);
  assert.doesNotMatch(page.el.textContent, /Raw test diagnostic/);
  assert.equal(input.value, '  building_research_lab  ');
});

test('T328 launch shows selected and verified campaign with the source of the verification', async t => {
  for (const locale of ['zh-CN', 'en']) {
    const bound = { campaign: 'test-folder' };
    const status = { session: { campaign_binding: { state: 'unverified', source: 'runtime', bound } } };
    const page = settings(locale, status, async () => ({ ok: true, data: {} }));
    t.after(() => page.destroy());
    page.onShow(['launch']);
    assert.match(page.el.textContent, /test-folder/);
    assert.match(page.el.textContent, locale === 'en' ? /Waiting to verify/ : /等待核对/);
    status.session.campaign_binding = { state: 'bound', source: 'runtime', bound,
      actual: { campaign: 'test-folder', campaign_name: 'Human Federation' } };
    page.onShow(['launch']);
    assert.match(page.el.textContent, /Human Federation.*test-folder/);
    assert.match(page.el.textContent, locale === 'en' ? /Matched against the running game/ : /已与运行中的游戏核对一致/);
  }
});
