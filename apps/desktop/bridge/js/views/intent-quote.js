import { h, mount, on, patchList } from '../core/dom.js';
import { humanize } from '../core/format.js';
import { field, defList, jsonBlock } from './ui.js';
import {
  MONEY_SCALE, buildPreviewRequest, fixedToDecimal, orderQuantity,
  quoteComparison, classifyQuoteResult, intentQuoteSignature, intentQuoteReason,
} from '../logic/intent-quote.js';

const UNLISTED = 'unlisted:';

export function createIntentQuote(ctx, { countryId = ctx.identity.country_id } = {}) {
  const path = 'bridge/intent-quotes/' + encodeURIComponent(countryId);
  const text = (key, params) => ctx.t(`intent_quote.${key}`, params);
  const reason = (...codes) => text(intentQuoteReason(...codes) || 'unavailable_quote');
  const setText = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const el = h('section', { class: 'stack intent-quote', 'aria-label': text('title') });
  const banner = h('p', { class: 'notice-line intent-quote-display-only' }, text('displayOnly'));
  const reference = h('p', { class: 'small dim intent-quote-reference', role: 'status' });
  const activity = h('div', { class: 'small intent-quote-activity', role: 'status' });
  const error = h('p', { class: 'notice-line alert intent-quote-error', role: 'alert', hidden: true });
  const raw = h('pre', { class: 'mono tiny' });
  const diagnosticTitle = h('summary', null, text('diagnostics'));
  const diagnostics = h('details', { class: 'more', hidden: true }, diagnosticTitle, raw);
  const units = h('p', { class: 'small dim intent-quote-units' });
  const stale = h('p', { class: 'notice-line intent-quote-stale', hidden: true });
  const resultEl = h('div', { class: 'stack intent-quote-result', 'aria-live': 'polite' });
  const draft = { resource_key: '', action_type: 'market_buy_resource', lots: '1', currency_key: '', amount: '' };
  let view = null, viewSig = null, result = null, resultSig = null;
  let disposed = false, revision = 0, frameEpoch = 0, resultEpoch = 0;
  let viewLoading = false, recordLoading = false, pendingPreview = null, lastRequest = null, resultRevision = null;
  let problem = null, referenceFault = false, displayLocale = null, displayCatalog = null;
  let currencyChoice = '', pinnedCurrency = '';
  const reads = new Map(), removers = [], labels = [];

  function edited() {
    revision++;
    if (!referenceFault) problem = null;
    render();
  }
  function control(tag, key, event = 'input', attrs = {}) {
    const node = h(tag, { ...attrs, class: 'intent-quote-' + key, value: draft[key] });
    removers.push(on(node, event, () => {
      if (node.value === draft[key]) return;
      draft[key] = node.value;
      if (key === 'resource_key') syncCurrency(true);
      edited();
    }));
    return node;
  }
  function labeled(key, node, helpKey = null) {
    const f = field(text(key), node, { help: helpKey ? text(helpKey) : null });
    labels.push({ key, node: f.firstChild, helpKey, help: helpKey ? f.children[f.children.length - 1] : null });
    return f;
  }
  const resource = control('select', 'resource_key', 'change');
  const direction = control('select', 'action_type', 'change');
  const buyOption = h('option', { value: 'market_buy_resource' }, text('buy'));
  const sellOption = h('option', { value: 'market_sell_resource' }, text('sell'));
  direction.appendChild(buyOption); direction.appendChild(sellOption);
  direction.value = draft.action_type;
  const lots = control('input', 'lots', 'input', { type: 'text', inputMode: 'numeric', autocomplete: 'off' });
  const currency = h('select', { class: 'intent-quote-currency' });
  const manualCurrency = control('input', 'currency_key', 'input', { type: 'text', autocomplete: 'off' });
  const manualField = labeled('currencyKey', manualCurrency, 'currencyHelp');
  removers.push(on(currency, 'change', () => {
    currencyChoice = currency.value;
    draft.currency_key = currencyChoice === UNLISTED ? manualCurrency.value : currencyChoice;
    edited();
  }));
  const amount = control('input', 'amount', 'input', { type: 'text', inputMode: 'decimal', autocomplete: 'off' });
  const amountField = labeled('max', amount, 'amountHelp');
  const previewButton = h('button', { class: 'btn primary intent-quote-preview', type: 'submit' }, text('preview'));
  const refreshButton = h('button', { class: 'btn intent-quote-refresh', type: 'button' }, text('refresh'));
  const form = h('form', { class: 'stack', noValidate: true },
    h('div', { class: 'form-grid' }, labeled('resource', resource), labeled('direction', direction),
      labeled('lots', lots), labeled('currency', currency), manualField, amountField), units,
    h('div', { class: 'row wrap-row' }, previewButton, refreshButton));
  removers.push(on(form, 'submit', (event) => { event.preventDefault(); preview(); }));
  removers.push(on(refreshButton, 'click', () => { refresh(); }));
  mount(el, banner, reference, form, activity, error, diagnostics, stale, resultEl);

  function selectedResource() { return view?.resources?.find((r) => r.key === draft.resource_key); }
  function syncCurrency(reset = false) {
    const known = selectedResource()?.currency_key || '';
    if (!reset && known === pinnedCurrency) return;
    pinnedCurrency = known;
    currencyChoice = known;
    manualCurrency.value = '';
    draft.currency_key = known;
  }
  function applyView(next) {
    if (next?.schema !== 'iag.intent_quote_view.v1' || next.mode !== 'quote_only'
        || next.write_enabled !== false || next.money_scale !== MONEY_SCALE || !Array.isArray(next.resources)) {
      throw new Error('invalid_view');
    }
    const visible = {
      schema: next.schema, mode: next.mode, write_enabled: next.write_enabled,
      availability: { available: next.availability?.available, status: next.availability?.status, reason: next.availability?.reason },
      frame_id: next.frame_id, decision_game_day: next.decision_game_day,
      money_scale: next.money_scale,
      resources: next.resources.map(({ key, label, generation, quantity_per_lot_fixed, quantity_source, currency_key }) =>
        ({ key, label, generation, quantity_per_lot_fixed, quantity_source, currency_key })),
    };
    const sig = intentQuoteSignature(visible);
    if (sig === viewSig) return false;
    view = JSON.parse(JSON.stringify(visible));
    viewSig = sig;
    revision++;
    syncCurrency();
    return true;
  }
  function catalog() {
    const available = ctx.store?.get('overview')?.data?.economy?.resources ?? [];
    const keys = new Map(available.map((r) => [r.key, r.label]));
    for (const { key, label, currency_key } of view?.resources ?? []) {
      keys.set(key, label || keys.get(key));
      if (currency_key && !keys.has(currency_key)) keys.set(currency_key, null);
    }
    return keys;
  }
  const resourceName = (key, names) => ctx.t(`res.${key}`, { default: names.get(key) || humanize(key) });
  function moneyMap(map, names) {
    if (map == null) return text('unknown');
    const entries = Object.entries(map);
    return entries.length ? entries.map(([key, fixed]) => fixedToDecimal(fixed) + ' ' + resourceName(key, names)).join(' · ') : '0';
  }
  function renderResult(names) {
    const sig = intentQuoteSignature([displayLocale, displayCatalog, result]);
    if (sig === resultSig) return;
    resultSig = sig;
    if (!result) return;
    const r = result, q = r.quote, comparison = quoteComparison(r);
    const state = classifyQuoteResult(r);
    const heading = state === 'failed' ? reason(r.reason, r.comparison?.reason, r.status)
      : state === 'out_of_bound' ? (r.reason === 'whole_order_debit_currency_unbounded'
        ? reason(r.reason) : text('outsideHeadline')) : null;
    const sell = r.action_type === 'market_sell_resource';
    const priceState = text({ quote_only: 'inside', out_of_bound: 'outside', failed: 'rejectedComparison', unknown: 'noComparison' }[state]);
    const target = r.target;
    const upfront = ['current_engine', 'engine_no_cost'].includes(q?.cost_status);
    const missing = [
      !upfront && 'upfront', q?.monthly_upkeep_fixed == null && 'upkeep',
      r.comparison?.full_eligibility == null && 'target',
      r.comparison?.budget_status !== 'not_reserved_display_only' && 'budget',
      r.comparison?.full_eligibility == null && 'fullEligibility',
    ].filter(Boolean).map((key) => text(key));
    mount(resultEl,
      heading ? h('h3', { class: 'notice-line alert intent-quote-headline' }, heading) : null,
      defList([
        [text('order'), text('orderLine', { direction: text(sell ? 'sell' : 'buy'), lots: target.lots,
          resource: resourceName(target.resource_key, names), quantity: fixedToDecimal(target.quantity_fixed) })],
        [text(sell ? 'actualCredit' : 'actualDebit'), moneyMap(comparison.amounts, names)],
        [text('bound'), (sell ? '≥ ' : '≤ ') + moneyMap(comparison.bounds, names)],
        [text('priceComparison'), priceState],
        r.decision_game_day && [text('decisionDay'), r.decision_game_day],
        r.current_game_day && [text('currentDay'), r.current_game_day],
        q?.game_day && [text('quoteDay'), q.game_day],
      ]),
      missing.length ? h('p', { class: 'small dim' }, text('notAvailableInVersion', {
        fields: new Intl.ListFormat(displayLocale).format(missing),
      })) : null,
      h('details', { class: 'more intent-quote-result-diagnostics' }, h('summary', null, text('diagnostics')), jsonBlock({
        intent_id: r.intent_id, request_id: r.request_id, decision_frame_id: r.decision_frame_id,
        quote_id: q?.quote_id, source: q?.source, observed_at: q?.observed_at,
        phase: r.phase, status: r.status, reason: r.reason, comparison: r.comparison,
        cost_status: q?.cost_status, debits_fixed: q?.debits_fixed, credits_fixed: q?.credits_fixed,
        monthly_upkeep_fixed: q?.monthly_upkeep_fixed, quote_count: r.quote_count,
      })));
  }
  function options(node, rows) {
    patchList(node, rows.map(([key, label]) => ({
      key, create: () => h('option', { value: key }, label), refresh: (option) => setText(option, label),
    })), 'quote-options');
  }
  function render() {
    if (disposed) return;
    const locale = ctx.i18n?.locale ?? 'en';
    const names = catalog();
    displayCatalog = intentQuoteSignature([...names]);
    if (locale !== displayLocale) {
      displayLocale = locale;
      el.setAttribute('aria-label', text('title'));
      setText(banner, text('displayOnly'));
      for (const entry of labels) {
        setText(entry.node, text(entry.key));
        if (entry.help) setText(entry.help, text(entry.helpKey));
      }
      setText(diagnosticTitle, text('diagnostics'));
      setText(buyOption, text('buy')); setText(sellOption, text('sell'));
      setText(previewButton, text('preview')); setText(refreshButton, text('refresh'));
    }
    options(resource, [['', text('choose')], ...(view?.resources ?? []).map(({ key }) => [key, resourceName(key, names)])]);
    const currencyOptions = [...names.keys()].map((key) => [key, resourceName(key, names)]);
    options(currency, [['', text('chooseCurrency')], ...currencyOptions, [UNLISTED, text('otherCurrency')]]);
    if (resource.value !== draft.resource_key) resource.value = draft.resource_key;
    if (currency.value !== currencyChoice) currency.value = currencyChoice;
    currency.disabled = !!pinnedCurrency;
    manualField.hidden = currencyChoice !== UNLISTED;
    manualCurrency.disabled = manualField.hidden;
    setText(amountField.firstChild, text(draft.action_type === 'market_sell_resource' ? 'min' : 'max'));
    const selected = selectedResource();
    let unitText = '';
    if (selected) {
      try {
        unitText = text('quantityLine', { perLot: fixedToDecimal(selected.quantity_per_lot_fixed),
          total: fixedToDecimal(orderQuantity(selected, draft.lots)) });
      } catch (e) { unitText = reason(e.message); }
    }
    setText(units, unitText);
    const availability = view?.availability;
    const available = availability?.available && view?.frame_id && !referenceFault;
    setText(reference, referenceFault ? text('unavailable', { reason: problem ? text(problem.key) : text('requestFailed') })
      : view && !available ? text('unavailable', { reason: reason(availability?.reason, availability?.status) })
      : available ? text('reference', { date: view.decision_game_day ?? text('unknown') })
      : viewLoading ? '' : text('initial'));
    setText(activity, pendingPreview ? text('previewing') : viewLoading || recordLoading ? text('loading') : '');
    error.hidden = !problem || referenceFault;
    setText(error, !error.hidden ? text(problem.key) : '');
    diagnostics.hidden = !(problem?.raw || (view && !available));
    setText(raw, diagnostics.hidden ? '' : JSON.stringify({ availability, frame_id: view?.frame_id, error: problem?.raw }, null, 2));
    stale.hidden = !result || resultRevision === revision;
    setText(stale, text('oldDraft'));
    previewButton.disabled = !!pendingPreview || viewLoading || !available;
    refreshButton.disabled = viewLoading;
    form.setAttribute('aria-busy', String(!!pendingPreview));
    renderResult(names);
  }
  function setResult(data, originalRevision) {
    if (data?.schema !== 'iag.intent_quote_result.v1' || data.mode !== 'quote_only'
        || data.write_enabled !== false || !data.target || data.send_right_reserved !== false
        || data.receipt_stage !== null || (data.quote && data.quote.money_scale !== MONEY_SCALE)) {
      throw new Error('invalid_result');
    }
    quoteComparison(data);
    fixedToDecimal(data.target.quantity_fixed);
    result = JSON.parse(JSON.stringify(data));
    resultRevision = originalRevision;
  }
  function setProblem(error, referenceFailed = false) {
    const data = error?.payload;
    problem = { key: intentQuoteReason(data?.detail, data?.reason, data?.code, error?.message) || 'requestFailed',
      raw: [data?.code, data?.detail, error?.diagnostic || error?.message].filter(Boolean) };
    if (referenceFailed) referenceFault = true;
  }
  const failure = (e) => ({ ok: false, error: { message: e.message ?? String(e) } });

  function preview() {
    if (disposed) return Promise.resolve(failure(new Error('frame_unavailable')));
    if (pendingPreview) return pendingPreview;
    let request;
    try {
      if (viewLoading || referenceFault) throw new Error('frame_unavailable');
      if (currencyChoice === UNLISTED && catalog().has(draft.currency_key.trim())) throw new Error('chooseCurrency');
      if (lastRequest?.revision === revision) request = lastRequest.body;
      else {
        request = buildPreviewRequest(view, draft, 'intent-quote-' + globalThis.crypto.randomUUID());
        lastRequest = { revision, body: request };
      }
    } catch (e) { setProblem(e); render(); return Promise.resolve(failure(e)); }
    const sentRevision = revision, ticket = ++resultEpoch;
    problem = null;
    pendingPreview = Promise.resolve().then(() => disposed
      ? failure(new Error('frame_unavailable')) : ctx.api.post(path + '/preview', request)).then((response) => {
      if (!disposed && ticket === resultEpoch) {
        if (response.ok) setResult(response.data, sentRevision);
        else { setProblem(response.error); resultRevision = null; }
      }
      return response;
    }).catch((e) => {
      if (!disposed && ticket === resultEpoch) { setProblem(e); resultRevision = null; }
      return failure(e);
    }).finally(() => { pendingPreview = null; render(); });
    render();
    return pendingPreview;
  }

  function refresh({ intentId = null } = {}) {
    if (disposed) return Promise.resolve(failure(new Error('frame_unavailable')));
    const isView = intentId === null;
    const key = isView ? 'view' : 'record:' + intentId;
    if (reads.has(key)) return reads.get(key);
    const ticket = isView ? ++frameEpoch : ++resultEpoch;
    if (isView) viewLoading = true; else recordLoading = true;
    const read = Promise.resolve().then(() => disposed
      ? failure(new Error('frame_unavailable')) : ctx.api.get(isView ? path : path + '/records/' + encodeURIComponent(intentId))).then((response) => {
      if (!disposed && ticket === (isView ? frameEpoch : resultEpoch)) {
        if (response.ok) {
          if (isView) { applyView(response.data); referenceFault = false; }
          else setResult(response.data, null);
          problem = null;
        } else setProblem(response.error, isView);
      }
      return response;
    }).catch((e) => {
      if (!disposed && ticket === (isView ? frameEpoch : resultEpoch)) setProblem(e, isView);
      return failure(e);
    }).finally(() => {
      reads.delete(key);
      if (isView) viewLoading = false;
      else recordLoading = [...reads.keys()].some((k) => k.startsWith('record:'));
      render();
    });
    reads.set(key, read);
    render();
    return read;
  }
  function update(next) {
    if (disposed) return;
    let changed = false;
    if (next !== undefined) {
      try {
        if (applyView(next) || referenceFault) {
          frameEpoch++; changed = true; referenceFault = false; problem = null;
        }
      } catch (e) { setProblem(e, true); changed = true; }
    }
    if (changed || (ctx.i18n?.locale ?? 'en') !== displayLocale || intentQuoteSignature([...catalog()]) !== displayCatalog) render();
  }
  function destroy() {
    if (disposed) return;
    disposed = true; frameEpoch++; resultEpoch++;
    removers.forEach((remove) => remove());
  }
  render();
  return { el, banner, refresh, update, destroy };
}
