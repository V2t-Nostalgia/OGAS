import test from 'node:test';
import assert from 'node:assert/strict';
import { createI18n } from '../js/core/i18n.js';
import { createStore } from '../js/core/store.js';
import { createGameDiplomacyPage } from '../js/views/game-diplomacy.js';
import { installDom, domStats } from './helpers/dom-shim.mjs';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

installDom();
const turn = () => new Promise(resolve => setImmediate(resolve));
const button = (root, id) => root.querySelectorAll('button').find(node =>
  node.getAttribute('id') === id || node.getAttribute('data-operation') === id);
const membership = ['join_galactic_community', 'leave_galactic_community'];
const relationship = ['insult', 'declare_rivalry', 'end_rivalry'];
const association = ['request_association', 'offer_association', 'revoke_association', 'end_association'];

function operation(direction) {
  const actionType = membership.includes(direction) ? direction
    : relationship.includes(direction) ? 'change_diplomatic_relationship' : 'change_federation_association';
  const federation = actionType === 'change_federation_association';
  const row = {
    id: membership.includes(direction) ? direction : `${actionType}/${direction}${federation ? '/8' : ''}`,
    action_type: actionType,
    group: membership.includes(direction) ? 'community' : federation ? 'federation' : 'proposals',
    target: membership.includes(direction) ? {} : { operation: direction, ...(federation ? { federation_id: 8 } : {}) },
    inputs: membership.includes(direction) ? [] : [{ name: 'target_country_id', type: 'choice', options: [{
      value: 2, label: 'Contact Two',
      ...(federation ? { current_associate: ['revoke_association', 'end_association'].includes(direction) }
        : { current_rival: direction === 'end_rivalry' }),
    }] }],
    candidate_available: true, candidate_source: { session_id: 'r20-fixture', snapshot_id: 'snapshot-a' },
    authorization: 'granted', qualification: 'development_build',
  };
  if (membership.includes(direction)) row.candidate_context = { community_member: direction === membership[1] };
  else row.picker_field = 'target_country_id';
  if (federation) row.candidate_context = { federation_id: 8, federation_name: 'League Eight' };
  return row;
}

for (const locale of ['en', 'zh-CN']) {
  test(`saved receipts keep names and directions after their candidates disappear (${locale})`, async t => {
    const { page, data, refresh, i18n } = await pageCase(t, locale, membership[0]);
    data.actions = [];
    const name = { en: { name: 'Diplomatic response' }, 'zh-CN': { name: '应答外交提案' } };
    data.receipts = [
      { request_id: 'a', operation_id: 'add_system_claim', action_type: 'add_system_claim',
        target: { system_id: 4, claim_count: 1 }, status: 'confirmed' },
      { request_id: 'b', operation_id: 'respond/21/accept', action_type: 'respond_to_diplomatic_action',
        name, target_name: 'Research agreement', target: { pending_action_id: '21', accept: true }, status: 'confirmed' },
    ];
    await refresh();
    const rows = page.el.querySelectorAll('.gdip-receipt');
    assert.equal(rows[0].querySelector('strong').textContent, i18n.t('gdip.operation.add_system_claim'));
    assert.ok(rows[1].textContent.includes(name[locale].name));
    assert.ok(rows[1].textContent.includes(i18n.t('gdip.choice.accept')));
    assert.ok(rows[1].textContent.includes('Research agreement'));
    domStats.reset();
    await refresh();
    assert.equal(domStats.structural(), 0);
  });
}

async function pageCase(t, locale, direction) {
  const entry = typeof direction === 'string' ? operation(direction) : direction;
  const data = {
    schema: 'ogas.desktop.game_diplomacy.v1', session_id: 'r20-fixture', country_id: 0,
    available: true, write_allowed: true, actions: [entry],
    player_events: { items: [] }, pending: { available: true, items: [] }, receipts: [],
  };
  const calls = [];
  const store = createStore();
  store.set('status', { data: { session: { game_date: '2200.01.02' } } });
  const i18n = createI18n({ locale, catalogs: { en, 'zh-CN': zh } });
  let quoteResponse;
  const page = createGameDiplomacyPage({
    t: i18n.t, i18n, store, api: {
      get: async () => ({ ok: true, data: structuredClone(data) }),
      post: async (path, body) => {
        calls.push({ path, body });
        if (path.endsWith('/quote')) return quoteResponse || { ok: true, data: { instances: [{
          instance_id: 'exact-r20-offer', parameters: body.target,
          parameter_sources: { price_status: 'current_engine', price: { influence: 10 } },
        }] } };
        const receipt = {
          request_id: body.request_id, operation_id: body.operation_id, action_type: entry.action_type,
          target: { ...entry.target, ...(entry.inputs.length ? { target_country_id: 2 } : {}) },
          candidate_context: entry.candidate_context, target_name: entry.inputs.length ? 'Contact Two' : undefined,
          status: 'pending',
        };
        data.receipts = [receipt];
        return { ok: true, data: { receipt } };
      },
    },
  });
  t.after(() => page.onHide());
  const refresh = async () => { page.onShow(); await turn(); };
  await refresh();
  assert.equal(calls.length, 0);
  const select = () => {
    button(page.el, entry.id).dispatch('click');
    if (entry.inputs.length) {
      const control = page.el.querySelector('select');
      control.value = '2';
      control.dispatch('change');
    }
  };
  return { page, entry, data, calls, store, refresh, select, i18n,
    setQuoteResponse: value => { quoteResponse = value; } };
}

for (const locale of ['en', 'zh-CN']) {
  test(`${locale}: trade quotes bind the selected stockpile, duration and amount`, async t => {
    const op = { ...operation('insult'), id: 'offer_trade_deal', action_type: 'offer_trade_deal', target: {} };
    op.inputs.push({ name: 'resource', type: 'choice', options: [
      { value: 'minerals', max: 73 }, { value: 'energy', max: 13 },
    ] }, { name: 'years', type: 'choice', options: [{ value: 0 }, { value: 10 }] },
    { name: 'amount', type: 'integer', min: 1, max: 73 });
    const { page, calls, select, refresh, i18n } = await pageCase(t, locale, op);
    select();
    const [, resource, years] = page.el.querySelectorAll('select');
    const amount = page.el.querySelector('input');
    assert.ok(page.el.textContent.includes(i18n.t('gdip.trade.once')));
    resource.value = 'minerals';
    resource.dispatch('change');
    years.value = '0';
    years.dispatch('change');
    amount.value = '73';
    amount.dispatch('input');
    await refresh();
    assert.equal(page.el.querySelector('input'), amount);
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.deepEqual(calls[0].body.target, { target_country_id: 2, resource: 'minerals', amount: 73, years: 0 });
    resource.value = 'energy';
    resource.dispatch('change');
    assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
    assert.equal(button(page.el, 'gdip-quote-button').disabled, true);
    years.value = '10';
    years.dispatch('change');
    amount.value = '13';
    amount.dispatch('input');
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.deepEqual(calls[1].body.target, { target_country_id: 2, resource: 'energy', amount: 13, years: 10 });
  });

  test(`${locale}: only current claim counts on the known system reach the quote`, async t => {
    const op = { ...operation(membership[0]), id: 'remove_system_claim', action_type: 'remove_system_claim',
      picker_field: 'system_id', group: 'claims', inputs: [
        { name: 'system_id', type: 'choice', options: [{ value: 0, label: 'Sol', level: 3 }] },
        { name: 'claim_count', type: 'integer', min: 1, max: 2147483647 },
      ] };
    const { page, calls, refresh, i18n } = await pageCase(t, locale, op);
    button(page.el, op.id).dispatch('click');
    const stars = page.el.querySelector('select');
    const amount = page.el.querySelector('input');
    stars.value = '0';
    stars.dispatch('change');
    assert.ok(page.el.textContent.includes(i18n.t('gdip.input.claim_count')));
    for (const invalid of ['0', '1.5', '4']) {
      amount.value = invalid;
      amount.dispatch('input');
      assert.equal(button(page.el, 'gdip-quote-button').disabled, true);
    }
    amount.value = '3';
    amount.dispatch('input');
    await refresh();
    assert.equal(page.el.querySelector('input'), amount);
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.deepEqual(calls[0].body.target, { system_id: 0, claim_count: 3 });
    amount.value = '2';
    amount.dispatch('input');
    assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
    assert.equal(calls.length, 1);
  });
  for (const direction of [...membership, ...relationship, ...association]) {
    test(`${locale}: ${direction} uses exact inputs, an explicit quote and a pending receipt`, async t => {
      const { page, entry, data, calls, select, refresh, i18n } = await pageCase(t, locale, direction);
      assert.ok(button(page.el, entry.id).textContent.includes(i18n.t(`gdip.operation.${direction}`)));
      if (association.includes(direction)) assert.match(button(page.el, entry.id).textContent, /League Eight/);
      select();
      assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
      button(page.el, 'gdip-quote-button').dispatch('click');
      await turn();
      const target = { ...entry.target, ...(entry.inputs.length ? { target_country_id: 2 } : {}) };
      assert.deepEqual(calls[0], { path: 'bridge/game-diplomacy/quote', body: {
        session_id: 'r20-fixture', country_id: 0, operation_id: entry.id, target,
      } });
      assert.match(page.el.querySelector('.gdip-quote').textContent, locale === 'en' ? /10 Influence/ : /10 影响力/);
      assert.equal(button(page.el, 'gdip-submit-button').disabled, false);
      button(page.el, 'gdip-submit-button').dispatch('click');
      await turn();
      assert.equal(calls.length, 2);
      assert.equal(calls[1].path, 'bridge/game-diplomacy/submit');
      assert.equal(calls[1].body.instance_id, 'exact-r20-offer');
      assert.equal(calls[1].body.operation_id, entry.id);
      assert.equal(calls[1].body.country_id, 0);
      assert.equal(calls[1].body.session_id, 'r20-fixture');
      assert.ok(calls[1].body.request_id);
      assert.match(page.el.querySelector('.gdip-receipt').textContent, new RegExp(i18n.t('gdip.receipt_status.pending')));
      button(page.el, 'gdip-submit-button').dispatch('click');
      assert.equal(calls.length, 2);
      const stage = association.includes(direction) ? 'association_proposal_observed'
        : membership.includes(direction) ? 'community_membership_changed'
          : direction === 'insult' ? 'insult_observed' : 'rivalry_changed';
      data.receipts[0].status = association.includes(direction) ? 'sent' : 'confirmed';
      data.receipts[0].save_evidence = { effect_stage: stage, verified: true };
      data.actions = [];
      await refresh();
      const receipt = page.el.querySelector('.gdip-receipt');
      assert.ok(receipt.textContent.includes(i18n.t(`gdip.operation.${direction}`)));
      assert.ok(receipt.textContent.includes(i18n.t(`gdip.effect_stage.${stage}`)));
      if (entry.inputs.length) assert.match(receipt.textContent, /Contact Two/);
      if (association.includes(direction)) {
        assert.ok(receipt.textContent.includes(i18n.t('gdip.receipt_status.sent')));
        assert.ok(!receipt.textContent.includes(i18n.t('gdip.receipt_status.confirmed')));
      }
      domStats.reset();
      await refresh();
      assert.equal(page.el.querySelector('.gdip-receipt'), receipt);
      assert.equal(domStats.structural(), 0);
    });
  }

  test(`${locale}: unsupported, ungranted, unqualified and stale membership actions cannot quote`, async t => {
    const { page, entry, data, calls, select, refresh } = await pageCase(t, locale, membership[0]);
    for (const patch of [
      { authorization: 'unavailable' }, { authorization: 'off' },
      { qualification: null }, { qualification: 'qualification_pending' },
      { candidate_available: false, reason_code: 'already_community_member' },
      { candidate_source: null }, { candidate_source: { session_id: 'other', snapshot_id: 'snapshot-a' } },
    ]) {
      Object.assign(entry, operation(membership[0]), patch);
      await refresh();
      select();
      assert.equal(button(page.el, 'gdip-quote-button').disabled, true);
      button(page.el, 'gdip-quote-button').dispatch('click');
      await turn();
      assert.equal(calls.length, 0);
    }
    Object.assign(entry, operation(membership[0]));
    data.write_allowed = false;
    await refresh();
    select();
    assert.equal(button(page.el, 'gdip-quote-button').disabled, true);
    assert.equal(calls.length, 0);
  });

  test(`${locale}: association candidates show current state and localized refusal reasons`, async t => {
    const { page, entry, select, refresh, calls, i18n } = await pageCase(t, locale, 'revoke_association');
    select();
    assert.ok(page.el.textContent.includes(i18n.t('gdip.current.associate')));
    entry.inputs[0].options[0] = {
      value: 2, label: 'Contact Two', current_associate: false, disabled: true, reason_code: 'not_associated',
    };
    entry.candidate_available = false;
    entry.reason_code = 'no_association_candidates';
    await refresh();
    assert.ok(page.el.textContent.includes(i18n.t('gdip.selectors.reason.not_associated')));
    assert.ok(page.el.textContent.includes(i18n.t('gdip.selectors.reason.no_association_candidates')));
    assert.equal(button(page.el, 'gdip-quote-button').disabled, true);
    assert.equal(calls.length, 0);
  });

  test(`${locale}: a changed candidate snapshot or live grant invalidates the membership quote`, async t => {
    const { page, entry, calls, select, refresh } = await pageCase(t, locale, membership[0]);
    select();
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.equal(button(page.el, 'gdip-submit-button').disabled, false);
    entry.candidate_source.snapshot_id = 'snapshot-b';
    await refresh();
    assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
    button(page.el, 'gdip-submit-button').dispatch('click');
    assert.equal(calls.length, 1);
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    entry.authorization = 'off';
    await refresh();
    assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
    button(page.el, 'gdip-submit-button').dispatch('click');
    assert.equal(calls.length, 2);
  });

  test(`${locale}: a native refusal remains a refusal with the engine's full reason`, async t => {
    const { page, select, calls, setQuoteResponse } = await pageCase(t, locale, 'insult');
    const reason = 'The current diplomatic conditions do not permit this action.\nOriginal second line.';
    setQuoteResponse({ ok: true, data: { instances: [], rejected: [{ native_validation: { native_reason: reason } }] } });
    select();
    button(page.el, 'gdip-quote-button').dispatch('click');
    await turn();
    assert.ok(page.el.querySelector('.gdip-quote').textContent.includes(reason));
    assert.equal(button(page.el, 'gdip-submit-button').disabled, true);
    assert.equal(calls.length, 1);
  });
}
