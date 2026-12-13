import assert from 'node:assert/strict';
import test from 'node:test';
import { createI18n } from '../js/core/i18n.js';
import { createStore } from '../js/core/store.js';
import { createGameDiplomacyPage } from '../js/views/game-diplomacy.js';
import { renderPlayerEvents } from '../js/views/command.js';
import { gameText, quoteSignature, writeDisposition } from '../js/logic/game-diplomacy.js';
import { domStats, installDom, ElementShim } from './helpers/dom-shim.mjs';
import fixture from '../../tests/fixtures/game-diplomacy.cjs';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
ElementShim.prototype.focus = function () { document.activeElement = this; };

const turn = () => new Promise(resolve => setImmediate(resolve));
const button = (root, id) => root.querySelectorAll('button').find(node =>
  node.getAttribute('id') === id || node.getAttribute('data-operation') === id);

async function pageCase(run, locale) {
  const data = locale ? fixture.makeSelectorFixture(locale) : fixture.makeFixture('diplo');
  const entry = data.actions[0];
  entry.inputs = [{ name: 'target_country_id', type: 'choice',
    options: [0, 7, 9, 10].map(value => ({ value, label: `Empire ${value}` })) }];
  const calls = [];
  let responseError;
  let quoteDelay;
  let quoteResponse;
  const store = createStore();
  const i18n = locale ? createI18n({ locale, catalogs: { en, 'zh-CN': zh } })
    : { t: (key, vars) => vars?.date ? `${key} ${vars.date}` : key, number: String };
  const page = createGameDiplomacyPage({ t: i18n.t, i18n, store, api: {
    get: async path => responseError ? { ok: false, error: responseError }
      : { ok: true, data: { ...structuredClone(data), ...(path.includes('commitment_id=') ? {
        commitment: { commitment_id: 'treaty', counterparty_id: 0, text: 'Treaty' },
      } : {}) } },
    post: async (path, body) => {
      calls.push({ path, body });
      if (path.endsWith('/quote')) {
        if (quoteDelay) await quoteDelay;
        if (quoteResponse) return quoteResponse;
        return { ok: true, data: { instances: [{ instance_id: `offer-${calls.length}`, parameters: body.target }] } };
      }
      return { ok: true, data: { receipt: { request_id: body.request_id, operation_id: body.operation_id, status: 'sent' } } };
    },
  } });
  const refresh = async (params = []) => { page.onShow(params); await turn(); };
  await refresh();
  try {
    await run({ page, data, entry, store, calls, refresh,
      setError: value => { responseError = value; }, setQuoteDelay: value => { quoteDelay = value; },
      setQuoteResponse: value => { quoteResponse = value; } });
  } finally {
    page.onHide();
  }
}

test('verbatim engine reason keeps its wording when game presentation escapes are removed', () => {
  const raw = '\x13trigger_no\x13\u00a0\x11RCannot be done while an envoy is sent to \x11YHarm Relations\x11! with this Empire.\x11!\n';
  assert.equal(gameText(raw), 'Cannot be done while an envoy is sent to Harm Relations with this Empire.');
});

for (const locale of ['en', 'zh-CN']) {
  test(`a settled diplomacy receipt shows only its own validated price in ${locale}`, () => pageCase(async ({
    page: { el }, data, refresh,
  }) => {
    data.receipts[0].status = 'confirmed';
    data.receipts[0].validated_price = { price_status: 'current_engine', price: { influence: 108 } };
    await refresh();
    const row = el.querySelector('.gdip-receipt');
    assert.match(row.textContent, locale === 'zh-CN' ? /提交时报价/ : /Quote at submission/);
    assert.match(row.textContent, locale === 'zh-CN' ? /108 影响力/ : /108 Influence/i);
    await refresh();
    assert.equal(el.querySelector('.gdip-receipt'), row);
    delete data.receipts[0].validated_price;
    await refresh();
    assert.doesNotMatch(el.querySelector('.gdip-receipt').textContent, /108/);
  }, locale));

  test(`the diplomacy quote shows the native resource price in ${locale}`, () => pageCase(async ({
    page: { el }, entry, setQuoteResponse,
  }) => {
    setQuoteResponse({ ok: true, data: { instances: [{
      instance_id: 'current-diplomatic-offer',
      parameter_sources: { price_status: 'current_engine', price: { influence: 100 } },
    }] } });
    button(el, entry.id).dispatch('click');
    const input = el.querySelectorAll('select').find(node => node.getAttribute('id') === 'gdip-input-target_country_id');
    input.value = '7';
    input.dispatch('change');
    button(el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.match(el.querySelector('.gdip-quote').textContent, locale === 'zh-CN' ? /100 影响力/ : /100 Influence/i);
    const price = el.querySelectorAll('div').find(node => node.getAttribute('data-quote-upfront'));
    assert.deepEqual(JSON.parse(price.getAttribute('data-quote-upfront')), { influence: 100 });
    assert.equal(price.getAttribute('data-quote-price-status'), 'current_engine');
  }, locale));

  test(`a missing diplomatic fee stays unknown on the offer and the saved receipt in ${locale}`, () => pageCase(async ({
    page: { el }, data, entry, setQuoteResponse, refresh,
  }) => {
    const missing = { price_status: 'unknown', price: null };
    data.receipts[0].status = 'confirmed';
    data.receipts[0].validated_price = missing;
    await refresh();
    setQuoteResponse({ ok: true, data: { instances: [{
      instance_id: 'unpriced', parameter_sources: missing,
    }] } });
    button(el, entry.id).dispatch('click');
    const target = el.querySelectorAll('select').find(node => node.getAttribute('id') === 'gdip-input-target_country_id');
    target.value = '7';
    target.dispatch('change');
    button(el, 'gdip-quote-button').dispatch('click');
    await turn();
    for (const area of ['.gdip-quote', '.gdip-receipt']) {
      const value = el.querySelector(area).textContent;
      assert.match(value, locale === 'zh-CN' ? /花费未知/ : /Cost unknown/);
      assert.doesNotMatch(value, /无花费|No cost|0 (影响力|Influence)/);
    }
  }, locale));

  test(`the read-only event drawer displays the live grey option’s reason in ${locale}`, () => {
    const { t } = createI18n({ locale, catalogs: { en, 'zh-CN': zh } });
    const key = 'nomads.6025.option.nomads.6025.a';
    const option = { definition_ordinal: 3, available: false, labels: [{ key, text: key }],
      reason_code: 'player_event_option_not_allowed_by_game', reason_text: 'Alloys must be at least 500.' };
    const inbox = { items: [{ source: 'runtime', options: [option] }] };
    const text = renderPlayerEvents(t, inbox).textContent;
    assert.match(text, /Alloys must be at least 500\./);
    assert.match(text, locale === 'zh-CN' ? /选项 4/ : /Option 4/);
    assert.ok(!text.includes(key));
    delete option.reason_text;
    assert.match(renderPlayerEvents(t, inbox).textContent,
      locale === 'zh-CN' ? /尚未满足游戏对这个选项的要求/ : /requirements for this option are unmet/);
    inbox.items[0].source = 'save';
    assert.doesNotMatch(renderPlayerEvents(t, inbox).textContent, /尚未满足游戏对这个选项的要求|requirements for this option are unmet/);
  });

  test(`grey event options keep their original ordinals and clear an existing quote in ${locale}`, () => pageCase(async ({
    page: { el }, data, calls, refresh,
  }) => {
    const event = {
      id: 'event/5/1', group: 'events', action_type: 'select_event_option',
      inputs: [], target: { open_event_id: 5, option_index: 1 }, title: 'Second option',
      authorization: 'granted', qualification: 'edition', candidate_available: true,
    };
    data.player_events = { items: [{ source: 'live', open_event_id: 5, title: 'An event' }] };
    const reason = 'Alloys stockpile must be at least 500.\nCurrent stockpile: 121.45.';
    data.actions.push({ ...event, id: 'event/5/0', title: 'nomads.6025.option.nomads.6025.a',
      target: { open_event_id: 5, option_index: 0 }, candidate_available: false, reason_text: reason }, event);
    await refresh();
    const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
    const first = button(el, 'event/5/0');
    assert.equal(first.disabled, true);
    assert.equal(first.textContent, locale === 'zh-CN' ? '选项 1' : 'Option 1');
    assert.equal(button(el, 'event/5/2'), undefined);
    assert.ok(el.querySelector('.gdip-event-reason').textContent.includes(reason));
    first.dispatch('click');
    assert.equal(calls.length, 0);
    button(el, event.id).dispatch('click');
    quote.dispatch('click');
    await turn();
    assert.equal(submit.disabled, false);
    assert.equal(calls[0].body.target.option_index, 1);
    Object.assign(event, { candidate_available: false, reason_code: 'player_event_option_not_allowed_by_game' });
    await refresh();
    assert.ok(button(el, event.id).disabled && submit.hidden && quote.disabled);
    assert.equal(el.querySelector('.gdip-quote'), null);
    assert.match(el.textContent, locale === 'zh-CN' ? /尚未满足游戏对这个选项的要求/ : /requirements for this option are unmet/);
    submit.dispatch('click');
    quote.dispatch('click');
    assert.equal(calls.length, 1);
    domStats.reset();
    await refresh();
    assert.equal(domStats.structural(), 0);
  }, locale));
}

test('exact quotes change with the session, target, authorization, or Galaxy Meeting commitment', () => {
  const identity = { session: 'game-1', country: 0, operationId: 'embassy', authorization: 'granted',
    qualification: 'edition', target: { proposal: 'embassy', target_country_id: 8 } };
  for (const change of [{ session: 'game-2' }, { country: 9 }, { authorization: 'off' }, { commitmentId: 'treaty' },
    { target: { ...identity.target, target_country_id: 6 } }]) {
    assert.notEqual(quoteSignature(identity), quoteSignature({ ...identity, ...change }));
  }
});

test('release qualification and event category grants can each admit an explicit submission', () => {
  const current = { writeAllowed: true };
  assert.equal(writeDisposition({ authorization: 'granted', qualification: 'edition' }, current).ok, true);
  const event = { action_type: 'select_event_option', authorization: 'granted', qualification: 'read_only' };
  assert.equal(writeDisposition(event, current).ok, true);
  assert.equal(writeDisposition({ ...event, authorization: 'off' }, current).ok, false);
  assert.equal(writeDisposition({ ...event, qualification: 'qualification_pending' }, current).ok, false);
});

test('reselecting the same action clears the same input and sends only newly visible values', () => pageCase(async ({
  page: { el }, entry, calls,
}) => {
  const select = () => button(el, entry.id).dispatch('click');
  const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
  select();
  const input = el.querySelector('select');
  input.value = '7';
  input.dispatch('change');
  assert.equal(quote.disabled, false);
  select();
  assert.equal(el.querySelector('select'), input);
  assert.equal(input.value, '');
  assert.equal(quote.disabled, true);
  quote.dispatch('click');
  assert.equal(calls.length, 0);
  input.value = '0';
  input.dispatch('change');
  input.value = '9';
  quote.dispatch('click');
  await turn();
  assert.equal(calls[0].body.target.target_country_id, 9);
  input.value = '10';
  submit.dispatch('click');
  assert.equal(calls.length, 1);
  quote.dispatch('click');
  await turn();
  assert.equal(calls[1].body.target.target_country_id, 10);
  submit.dispatch('click');
  await turn();
  assert.equal(calls[2].body.instance_id, 'offer-2');
}));

test('polling preserves the draft, updates eligibility, and does not revive an old confirmation', () => pageCase(async ({
  page: { el }, data, entry, store, calls, refresh, setError,
}) => {
  button(el, entry.id).dispatch('click');
  const input = el.querySelector('select');
  const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
  input.value = '7';
  input.dispatch('change');
  quote.dispatch('click');
  await turn();
  assert.equal(submit.disabled, false);
  domStats.reset();
  await refresh();
  assert.equal(domStats.structural(), 0);
  entry.authorization = 'off';
  await refresh();
  assert.equal(el.querySelector('select'), input);
  assert.equal(input.value, '7');
  assert.match(el.textContent, /gdip.auth.off/);
  assert.equal(quote.disabled, true);
  assert.equal(submit.disabled, true);
  entry.authorization = 'unavailable';
  entry.qualification = 'adapter_unsupported';
  await refresh();
  assert.match(el.querySelector('.gdip-auth').textContent, /execution.grant.edition_action_unavailable/);
  assert.equal(el.querySelector('select'), input);
  assert.equal(input.value, '7');
  entry.authorization = 'granted';
  entry.qualification = 'edition';
  await refresh();
  submit.dispatch('click');
  assert.equal(calls.length, 1);
  quote.dispatch('click');
  await turn();
  store.set('status', { data: { session: { game_date: '2203.01.01' } } });
  assert.equal(submit.disabled, true);
  setError({ kind: 'transport', message: 'same reason' });
  await refresh();
  assert.match(el.textContent, /state.unreachable.*same reason/);
  setError({ kind: 'internal', message: 'same reason' });
  await refresh();
  assert.match(el.textContent, /state.error.*same reason/);
  assert.equal(quote.disabled, true);
  setError(null);
  await refresh();
  assert.doesNotMatch(el.textContent, /same reason/);
  assert.equal(input.value, '7');
  assert.equal(quote.disabled, false);
  data.country_id = 9;
  await refresh();
  assert.equal(el.querySelector('select'), null);
  submit.dispatch('click');
  assert.equal(calls.length, 2);
}));

test('switching selection drops a late quote and commitment prefill cannot be overwritten', () => pageCase(async ({
  page: { el }, entry, calls, refresh, setQuoteDelay,
}) => {
  let resolve;
  setQuoteDelay(new Promise(done => { resolve = done; }));
  const select = () => button(el, entry.id).dispatch('click');
  const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
  select();
  const input = el.querySelector('select');
  input.value = '7';
  input.dispatch('change');
  quote.dispatch('click');
  select();
  input.value = '7';
  input.dispatch('change');
  resolve();
  await turn();
  assert.equal(submit.hidden, true);
  assert.equal(calls.length, 1);
  await refresh(['treaty']);
  select();
  const locked = el.querySelector('select');
  assert.equal(String(locked.value), '0');
  assert.equal(locked.disabled, true);
  locked.value = '7';
  quote.dispatch('click');
  await turn();
  assert.equal(calls[1].body.target.target_country_id, 0);
  assert.equal(calls[1].body.related_commitment, 'treaty');
}));

test('pending and receipt panels respond to one-field changes without churning on equal polls', () => pageCase(async ({
  page: { el }, data, entry, refresh,
}) => {
  data.player_events.items[0].expires_at = '2206.01.10';
  data.pending.items[0].detail = 'Updated sender';
  data.receipts[0].status = 'confirmed';
  data.receipts[0].save_date = '2203.05.01';
  data.pending.available = false;
  data.pending.reason = 'Current pending evidence';
  await refresh();
  const text = el.textContent;
  for (const value of ['2206.01.10', 'Updated sender', 'gdip.receipt_status.confirmed', '2203.05.01', 'Current pending evidence']) {
    assert.ok(text.includes(value), value);
  }
  domStats.reset();
  await refresh();
  assert.equal(domStats.structural(), 0);
  data.actions = data.actions.filter(action => action.id !== entry.id);
  await refresh();
  assert.equal(el.querySelectorAll('.gdip-receipt')[0].querySelector('strong').textContent,
    'gdip.operation.research_agreement');
}));

test('no candidate empires disables the picker and quote, including a legacy numeric input', () => pageCase(async ({
  page: { el }, entry, calls, refresh,
}) => {
  button(el, entry.id).dispatch('click');
  const quote = button(el, 'gdip-quote-button');
  const select = el.querySelector('select');
  select.value = '0';
  select.dispatch('change');
  quote.dispatch('click');
  await turn();
  for (const input of [{ name: 'target_country_id', type: 'choice', options: [] },
    { name: 'target_country_id', type: 'integer' }]) {
    entry.inputs = [input];
    await refresh();
    const empty = el.querySelector('select');
    assert.ok(empty.disabled);
    assert.equal(el.querySelector('input'), null);
    assert.match(el.textContent, /gdip.no_country_candidates/);
    empty.value = '9';
    quote.dispatch('click');
    button(el, 'gdip-submit-button').dispatch('click');
    assert.equal(calls.length, 1);
  }
}));

for (const [locale, reason] of [['en', 'This is your current stance.'], ['zh-CN', '这是本国当前的立场。']]) {
  test(`a stance already taken is disabled with its reason in ${locale}`, () => pageCase(async ({
    page: { el }, data, refresh, calls,
  }) => {
    const id = 'community-vote/2/support';
    Object.assign(data.actions.find(row => row.id === id), { available: false, reason_code: 'current_stance' });
    await refresh();
    assert.equal(button(el, id).disabled, true);
    assert.ok(el.textContent.includes(reason));
    assert.equal(calls.length, 0);
  }, locale));
}

test('the inbox marks rejection and opposition as danger and keeps event options actionable', () => pageCase(async ({
  page: { el },
}) => {
  const ids = ['respond/13510798882111488/accept', 'respond/13510798882111488/reject',
    'federation-vote/327/oppose', 'community-vote/2/support', 'event/17/0'];
  for (const [index, id] of ids.entries()) {
    const action = button(el, id);
    assert.match(action.getAttribute('class'), /\bbtn\b/);
    assert.equal(/\bdanger\b/.test(action.getAttribute('class')), index === 1 || index === 2);
    action.dispatch('click');
    assert.equal(button(el, id).getAttribute('aria-pressed'), 'true');
  }
}));

test('failed definition qualification prevents confirmation and keeps the code in details', () => pageCase(async ({
  page: { el }, entry, calls, setQuoteResponse,
}) => {
  button(el, entry.id).dispatch('click');
  el.querySelector('select').value = '7';
  const reason = 'definition_table_unqualified:CTechnology';
  for (const result of [
    { ok: true, data: { instances: [{ instance_id: 'not-a-valid-offer',
      native_validation: { quote_unavailable_reason: reason } }] } },
    { ok: false, error: { kind: 'validation', payload: { detail: reason } } },
  ]) {
    setQuoteResponse(result);
    button(el, 'gdip-quote-button').dispatch('click');
    await turn();
    const notice = el.querySelectorAll('.notice-line').find(node => node.textContent.includes('native.definitions.unavailable'));
    assert.equal(notice.querySelector('strong').textContent, 'native.definitions.unavailable');
    assert.match(notice.querySelector('details').textContent, /definition_table_unqualified:CTechnology/);
    assert.ok(button(el, 'gdip-submit-button').hidden);
    button(el, 'gdip-submit-button').dispatch('click');
  }
  assert.equal(calls.filter(row => row.path.endsWith('/submit')).length, 0);
}));

for (const locale of ['en', 'zh-CN']) {
  test(`scope favors, terms and automatic choices to the displayed targets in ${locale}`,
    () => pageCase(async ({ data, page: { el }, calls, refresh }) => {
      const base = { ...data.actions.at(-3), authorization: 'granted', qualification: 'edition' };
      const term = 'subject_can_do_diplomacy_but_not_vote';
      const ops = [
        { id: 'terms', action_type: 'negotiate_subject_agreement', group: 'subjects',
          target: { target_country_id: 1, agreement_id: 0 }, picker_field: 'subject_diplomacy',
          candidate_context: { target_name: 'Mars', current_term: 'subject_can_do_diplomacy' } },
        { id: 'favors', action_type: 'borrow_galactic_diplomatic_weight', group: 'community',
          target: { resolution_id: 0, target_country_id: 2 }, picker_field: 'favors', title: 'Pact',
          candidate_context: { target_name: 'Terra', definition: 'resolution_pact' } },
        { id: 'off', action_type: 'set_espionage_operation_auto_accept', group: 'espionage',
          target: { spy_network_id: 21, operation_id: 42, enabled: false }, picker_field: null,
          candidate_context: { target_name: 'Venus' } },
      ];
      const values = [term, 2, false];
      for (const [n, op] of ops.entries()) {
        const inputs = op.picker_field ? [{ name: op.picker_field, type: 'choice',
          options: [{ value: values[n], label: String(values[n]) }] }] : [];
        data.actions.push({ ...base, ...op, inputs });
      }
      await refresh();
      for (const [n, op] of ops.entries()) {
        const chosen = button(el, op.id);
        assert.ok(chosen.textContent.includes(op.candidate_context.target_name));
        chosen.dispatch('click');
        const target = { ...op.target };
        if (op.picker_field) {
          const select = el.querySelector('select');
          select.value = String(values[n]);
          select.dispatch('change');
          target[op.picker_field] = values[n];
          assert.doesNotMatch(select.textContent, /subject_can_|gdip\./);
        }
        button(el, 'gdip-quote-button').dispatch('click');
        await turn();
        assert.deepEqual(calls.at(-1).body.target, target);
      }
    }, locale));

  test(`agreements and federation controls use current choices in ${locale}`, () => pageCase(async ({
    data, page: { el }, calls, refresh,
  }) => {
    const template = data.actions.at(-3);
    const member = { ...template, group: 'federation', target: { federation_id: 0 },
      authorization: 'granted', qualification: 'edition',
      candidate_context: { federation_name: 'Pact', truce_countries: ['Earth', 'Mars'] } };
    const options = [{ value: 'succession_term_years_10', label: 'Ten years' }];
    data.actions.push(
      { ...template, id: 'end', group: 'proposals', action_type: 'end_diplomatic_agreement',
        target: { agreement: 'embassy' }, picker_field: 'target_country_id' },
      { ...member, id: 'leave', action_type: 'leave_federation', picker_field: null, inputs: [] },
      { ...member, id: 'law', action_type: 'propose_federation_law', picker_field: 'law',
        inputs: [{ name: 'law', type: 'choice', options }] },
    );
    await refresh();
    assert.match(button(el, 'end').textContent, locale === 'en' ? /Recall embassy/ : /撤回使馆/);
    button(el, 'leave').dispatch('click');
    assert.match(el.textContent, /Earth, Mars/);
    button(el, 'law').dispatch('click');
    const select = el.querySelector('select');
    select.value = options[0].value;
    select.dispatch('change');
    button(el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.deepEqual(calls.at(-1).body.target, { federation_id: 0, law: options[0].value });
  }, locale));

  test(`three selectors preserve typed targets and explain unavailable choices in ${locale}`, () => pageCase(async ({
    page: { el }, data, calls, refresh, setQuoteResponse,
  }) => {
    const selectors = data.actions.slice(-3);
    const [create, join, resolution] = selectors;
    const zh = locale === 'zh-CN';
    assert.doesNotMatch(el.textContent, zh ? /测试夹具/ : /Test fixture/);
    assert.match(el.textContent, zh ? /顾问的建议.*设立使馆的请求/s : /An advisor's recommendation.*Embassy request/s);
    const keys = ['create_federation', 'join_federation', 'propose_galactic_resolution'];
    for (const type of ['leave_federation', 'propose_federation_law']) {
      data.actions.push({ ...create, id: type, action_type: type });
    }
    data.actions.push({ ...resolution, id: 'targeted-resolution', target: { target: { kind: 'country', id: 1 } } });
    const reason = 'Original engine text for testing';
    create.inputs[0].options[1].reason_text = reason;
    await refresh();
    for (const entry of data.actions.filter(a => a.id === 'targeted-resolution'
      || a.action_type === 'leave_federation' || a.action_type === 'propose_federation_law')) {
      assert.equal(button(el, entry.id), undefined);
    }
    const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
    button(el, create.id).dispatch('click');
    assert.ok(quote.disabled);
    assert.match(el.querySelector('.gdip-auth').textContent, zh ? /不可授权.*无法.*报价/ : /Unavailable.*Current quotes/i);
    assert.match(el.querySelector('.gdip-unavailable-options').textContent, zh ? /该帝国已加入联邦/ : /already in a federation/);
    assert.match(el.querySelector('.gdip-unavailable-options').querySelector('details').textContent, new RegExp(reason));
    for (const entry of selectors) Object.assign(entry, { authorization: 'granted', qualification: 'edition' });
    await refresh();
    let select = el.querySelector('select');
    assert.ok(select.querySelectorAll('option')[2].disabled);
    select.value = '2';
    quote.dispatch('click');
    assert.equal(calls.length, 0);
    const expected = [
      { federation_type: 'default_federation', recipient_country_id: 1 },
      { federation_id: 8, recipient_country_id: 2 },
      { target: null, definition: 'resolution_greatergood_workers_rights' },
    ];
    for (const [index, entry] of selectors.entries()) {
      assert.equal(entry.action_type, keys[index]);
      button(el, entry.id).dispatch('click');
      assert.ok(quote.disabled && submit.hidden);
      select = el.querySelector('select');
      if (entry === resolution) {
        assert.match(select.textContent, zh ? /工人权利/ : /Workers' Rights/);
        assert.doesNotMatch(select.textContent, /resolution_greatergood/);
      }
      select.value = String(Object.values(expected[index]).at(-1));
      select.dispatch('change');
      quote.dispatch('click');
      await turn();
      assert.deepEqual(calls.at(-1).body.target, expected[index]);
      assert.equal(calls.at(-1).body.operation_id, entry.id);
      assert.equal(submit.disabled, false);
    }
    submit.dispatch('click');
    await turn();
    assert.match(calls.at(-1).path, /\/submit$/);
    assert.deepEqual(Object.keys(calls.at(-1).body).sort(),
      ['country_id', 'instance_id', 'operation_id', 'request_id', 'session_id']);
    const resolutionOptions = resolution.inputs[0].options;
    resolutionOptions[0].label = resolutionOptions[0].value;
    await refresh();
    assert.match(el.querySelector('select').textContent, zh ? /名称暂不可用/ : /name unavailable/);
    assert.doesNotMatch(el.querySelector('select').textContent, /resolution_greatergood/);
    select = el.querySelector('select');
    select.value = resolutionOptions[0].value;
    setQuoteResponse({ ok: true, data: { rejected: [{ reason }] } });
    quote.dispatch('click');
    await turn();
    assert.ok(submit.hidden);
    assert.match(el.querySelector('.gdip-quote').textContent, zh ? /当前条件不允许/ : /conditions prevent/);
    assert.match(el.querySelector('.gdip-quote').querySelector('details').textContent, new RegExp(reason));
    resolution.inputs[0].options = [];
    Object.assign(resolution, { candidate_available: false, reason_code: 'resolution_rules_unavailable' });
    await refresh();
    assert.ok(el.querySelector('select').disabled && quote.disabled);
    assert.match(el.textContent, zh ? /对局的决议规则资料暂不可用/ : /Resolution rules are unavailable/);
  }, locale));
}

test('changing a selector target, snapshot or session clears the old quote and rejects late results', () => pageCase(async ({
  page: { el }, data, calls, refresh, setQuoteDelay,
}) => {
  const entry = data.actions.find(item => item.id === 'create_federation');
  Object.assign(entry, { authorization: 'granted', qualification: 'edition' });
  entry.inputs[0].options.push({ value: 9, label: 'Second open contact' });
  await refresh();
  button(el, entry.id).dispatch('click');
  const quote = button(el, 'gdip-quote-button'), submit = button(el, 'gdip-submit-button');
  const choose = value => {
    const select = el.querySelector('select');
    select.value = value;
    select.dispatch('change');
  };
  choose('1');
  quote.dispatch('click');
  await turn();
  const select = el.querySelector('select');
  domStats.reset();
  await refresh();
  assert.equal(domStats.structural(), 0);
  assert.equal(el.querySelector('select'), select);
  choose('9');
  assert.ok(submit.hidden);
  assert.equal(el.querySelector('.gdip-quote'), null);
  let release;
  setQuoteDelay(new Promise(done => { release = done; }));
  quote.dispatch('click');
  entry.candidate_source.snapshot_id = 'new-save-same-game-date';
  await refresh();
  assert.equal(el.querySelector('select').value, '9', 'a new snapshot keeps a still available target');
  assert.ok(submit.hidden);
  release();
  await turn();
  assert.equal(el.querySelector('.gdip-quote'), null);
  setQuoteDelay(null);
  choose('1');
  quote.dispatch('click');
  await turn();
  assert.equal(submit.disabled, false);
  entry.candidate_source.session_id = 'different-bound-session';
  await refresh();
  assert.ok(quote.disabled && submit.hidden);
  submit.dispatch('click');
  assert.equal(calls.length, 3);
  assert.ok(calls.every(call => call.path.endsWith('/quote')));
}, 'zh-CN'));

for (const lang of ['en', 'zh-CN']) test(`end agreement keeps a live target and quote on a list refresh in ${lang}`, () => pageCase(async ({
  page: { el }, data, refresh, calls, setQuoteDelay,
}) => {
  const entry = { ...data.actions.at(-3), id: 'end', action_type: 'end_diplomatic_agreement',
    group: 'proposals', target: { agreement: 'migration' }, picker_field: 'target_country_id',
    authorization: 'granted', qualification: 'edition',
    inputs: [{ type: 'choice', name: 'target_country_id', options: [{ value: 0, label: 'First' }] }] };
  data.actions.push(entry);
  await refresh();
  button(el, 'end').dispatch('click');
  const select = el.querySelector('select');
  select.value = '0'; select.dispatch('change'); select.focus();
  let finish;
  setQuoteDelay(new Promise(resolve => { finish = resolve; }));
  button(el, 'gdip-quote-button').dispatch('click');
  entry.inputs[0].options.unshift({ value: 4, label: 'Added' });
  await refresh();
  finish(); await turn();
  const submit = button(el, 'gdip-submit-button');
  assert.equal(el.querySelector('select').value, '0');
  assert.equal(document.activeElement, el.querySelector('select'));
  assert.equal(submit.disabled, false);
  entry.inputs[0].options.reverse();
  await refresh();
  assert.equal(submit.disabled, false);
  entry.inputs[0].options.shift();
  await refresh();
  assert.equal(el.querySelector('select').value, '');
  assert.match(el.textContent, lang === 'en' ? /no longer available/ : /不在可用候选/);
  submit.dispatch('click'); assert.equal(calls.length, 1);
}, lang));

test('a description-driven resolution sends an exact typed target, including ID zero', () => pageCase(async ({
  page: { el }, data, calls, refresh,
}) => {
  const base = data.actions.find(item => item.id === 'propose_galactic_resolution');
  const id = 'propose_galactic_resolution/ideology';
  data.actions.push({ ...base, id, target: {}, authorization: 'granted', qualification: 'development_build',
    inputs: [base.inputs[0], { name: 'target', type: 'choice', options: [
      { label: '公开意识形态', value: { kind: 'ideology', id: 0 }, adopted_here: true },
      { label: '公开意识形态', value: { kind: 'ideology', id: 16777218 }, adopted_here: false },
    ] }] });
  await refresh();
  button(el, id).dispatch('click');
  const quote = button(el, 'gdip-quote-button');
  assert.ok(quote.disabled);
  const [definition, target] = el.querySelectorAll('select');
  assert.deepEqual(target.querySelectorAll('option').slice(-2).map(node => node.textContent),
    ['公开意识形态（本国已采纳）', '公开意识形态']);
  definition.value = base.inputs[0].options[0].value;
  target.value = '{"id":0,"kind":"ideology"}';
  target.dispatch('change');
  quote.dispatch('click');
  await turn();
  assert.deepEqual(calls[0].body.target, {
    definition: definition.value,
    target: { kind: 'ideology', id: 0 },
  });
  assert.equal(button(el, 'gdip-submit-button').disabled, false);
}, 'zh-CN'));
