import test from 'node:test';
import assert from 'node:assert/strict';
import { createAppI18n } from '../js/locales/index.js';
import { domainPanel } from '../js/views/domain-queries.js';
import { installDom } from './helpers/dom-shim.mjs';

installDom();
const tick = () => new Promise(resolve => setImmediate(resolve));

for (const locale of ['en', 'zh-CN']) {
  test('domain reads, criteria and player scoping ' + locale, async () => {
    const i18n = await createAppI18n(locale);
    const requests = [];
    const panel = domainPanel({ i18n, t: i18n.t, identity: { country_id: 0 }, api: {
      async get(path) {
        assert.equal(path, 'bridge/domain-queries');
        return { ok: true, data: { queries: [
          { key: 'market', zh: '市场', en: 'Market', actions: ['market_buy_resource'] }
        ] } };
      },
      async post(path, body) {
        assert.equal(path, 'bridge/domain-queries');
        requests.push(body);
        return { ok: true, data: { country_id: 0, game_date: '2200.01.01', source: body.action ? 'engine' : 'save_and_rules',
          rows: [{ kind: 'market', identity: '0', details: { eligible: true, effective_fee_percent: 30 } }],
          coverage: { total: 20, has_more: true } } };
      }
    } });
    await tick();
    assert.match(panel.textContent, locale === 'zh-CN' ? /市场/ : /Market/);
    panel.querySelector('form').dispatch('submit');
    await tick();
    assert.equal(requests[0].key, 'market');
    panel.querySelectorAll('button').find(el => el.textContent === i18n.t('domain.next')).dispatch('click');
    await tick();
    assert.equal(requests[1].offset, 8);
    const mode = panel.querySelectorAll('select')[1];
    mode.value = 'market_buy_resource';
    mode.dispatch('change');
    const filter = panel.querySelectorAll('input')[1];
    filter.value = '[]';
    panel.querySelector('form').dispatch('submit');
    assert.equal(requests.length, 2);
    assert.ok(panel.textContent.includes(i18n.t('domain.invalid')));
    filter.value = '{"lots":2}';
    panel.querySelector('form').dispatch('submit');
    await tick();
    assert.deepEqual(requests[2], { key: 'market', action: mode.value, limit: 8, where: { lots: 2 } });
    assert.match(panel.textContent, locale === 'zh-CN' ? /本单实际费率 30%/ : /Effective fee for this order 30%/);
    filter.value = '{}';
    filter.dispatch('input');
    assert.doesNotMatch(panel.textContent, /30%/);
  });
}
