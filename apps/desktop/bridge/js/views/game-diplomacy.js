import { h, mount } from '../core/dom.js';
import { consoleEl, detailToggle, errorState, stateBox } from './ui.js';
import { definitionUnavailable, definitionUnavailableText } from '../logic/native-definitions.js';
import { quoteCostRows } from '../logic/execution.js';
import {
  acceptanceView, candidateScoped, canonical, directDiplomaticAction, eventOptionReason, findAction, gameText, groupActions, groupKey, quoteSignature,
  quantityValue, quoteStale, quoteView, receiptTier, reconcileKeyed, selectorField, visibleOperation, writeDisposition,
} from '../logic/game-diplomacy.js';

const PATH = 'bridge/game-diplomacy';
const AUTH = '#/settings/empires';

export function createGameDiplomacyPage(ctx) {
  const { t } = ctx;
  const status = h('div', { class: 'gdip-status', 'aria-live': 'polite' });
  const commitmentPanel = h('div', { class: 'gdip-status' });
  const roster = consoleEl({ title: t('gdip.actions'), cls: 'gdip-roster', bodyCls: 'gdip-roster-list' });
  const details = consoleEl({ title: t('gdip.details') });
  const inbox = consoleEl({ title: t('gdip.inbox') });
  const receipts = consoleEl({ title: t('gdip.receipts'), cls: 'gdip-receipts' });
  const el = h('div', { class: 'page gdip-page', id: 'page-game-diplomacy' },
    h('div', { class: 'gdip-heading row' }, h('h1', null, t('nav.game-diplomacy')),
      h('a', { href: AUTH, class: 'btn small' }, t('gdip.authorization'))),
    status, commitmentPanel, h('div', { class: 'gdip-grid' }, roster, details, inbox, receipts));

  let data, selected, quote, message, interval;
  let refreshError;
  let loading = false;
  let busy = false;
  let revision = 0;
  let stopFrameUpdates;
  let renderedState;
  let renderedForm;
  let renderedTarget;
  let commitmentId;
  let renderedCommitment;
  const controls = new Map();
  const transientReceipts = new Map();
  const localize = (key, raw) => t(key, { default: raw });
  const authorization = action => t(`gdip.auth.${action.authorization}`);
  const tradeTerms = target => target?.resource && target.amount != null && target.years != null
    ? [ctx.i18n.number(target.amount), t(`gdip.trade.${target.resource}`),
      target.years ? t('gdip.trade.monthly', { n: target.years }) : t('gdip.trade.once')].join(' · ')
    : null;
  const executionReason = reason => reason === 'game_not_paused'
    ? t('gdip.pause_to_quote') : reason && localize(`execution.grant.${reason}`, reason);
  const label = action => {
    const context = action.candidate_context;
    if (action.action_type === 'offer_trade_deal') return t('gdip.operation.offer_trade_deal');
    if (action.action_type === 'cancel_trade_deal') {
      return [t('gdip.operation.cancel_trade_deal', { id: action.target.deal_id }), context?.target_name].filter(Boolean).join(' · ');
    }
    if (action.target?.operation && ['support_subject_independence', 'change_secret_fealty',
        'change_subject_integration', 'reveal_presence', 'change_pre_ftl_trade', 'change_pre_ftl_enlightenment',
        'change_imperial_council', 'request_imperium_membership', 'invite_adopt_ideology', 'change_ideological_rivalry',
        'change_waystation_pact', 'ask_to_leave_federation']
        .includes(action.action_type)) return t(`gdip.operation.${action.target.operation}`);
    if (context?.definition && action.target?.resolution_id != null) {
      const title = action.title || t('gdip.resolution_number', { id: action.target.resolution_id });
      return [t(`gdip.operation.${action.action_type}`), title, context.target_name].filter(Boolean).join(' · ');
    }
    if (action.action_type === 'set_espionage_operation_auto_accept') {
      return [t(action.target.enabled ? 'gdip.spy_auto.on' : 'gdip.spy_auto.off'),
        t('gdip.spy_operation', { id: action.target.operation_id }), context?.target_name].filter(Boolean).join(' · ');
    }
    if (action.action_type === 'negotiate_subject_agreement') {
      return [t('gdip.operation.negotiate_subject_agreement'), context?.target_name].filter(Boolean).join(' · ');
    }
    if (['wars', 'subjects', 'espionage'].includes(action.group)) {
      const key = action.target?.operation || action.action_type;
      const name = localize(`gdip.operation.${key}`, action.name?.[ctx.i18n.locale]?.name);
      const war = action.target?.war_id;
      const other = action.candidate_context?.target_name;
      return [name, war == null ? null : t('gdip.war_number', { id: war }), other].filter(Boolean).join(' · ');
    }
    if (action.target?.enabled !== undefined && /_(event_chain|first_contact)$/.test(action.action_type)) {
      return t(`gdip.operation.${action.action_type}.${action.target.enabled ? 'on' : 'off'}`);
    }
    if (action.action_type === 'add_system_claim' || action.action_type === 'remove_system_claim') {
      return t(`gdip.operation.${action.action_type}`);
    }
    if (action.action_type === 'change_diplomatic_relationship') {
      return t(`gdip.operation.${action.target.operation}`);
    }
    if (action.action_type === 'end_diplomatic_agreement') {
      return t(`gdip.end.${action.target.agreement}`);
    }
    if (['change_federation_association', 'leave_federation', 'propose_federation_law'].includes(action.action_type)) {
      return t('gdip.association_direction', {
        direction: t(`gdip.operation.${action.target.operation || action.action_type}`),
        federation: action.candidate_context?.federation_name
          || t('gdip.selectors.federation_number', { id: action.target.federation_id }),
      });
    }
    if (['join_galactic_community', 'leave_galactic_community'].includes(action.action_type)) {
      return t(`gdip.operation.${action.action_type}`);
    }
    if (selectorField(action)) {
      if (action.action_type === 'join_federation' && action.target.federation_id != null) {
        return t('gdip.selectors.join_target', { empire: action.inputs[0]?.options?.[0]?.label
          || t('gdip.selectors.federation_number', { id: action.target.federation_id }) });
      }
      const key = action.inputs?.some(input => input.name === 'target') ? action.id.replace('/', '.') : action.action_type;
      return localize(`gdip.operation.${key}`, action.name?.[ctx.i18n.locale]?.name ?? action.title);
    }
    if (action.target?.proposal || action.target?.duty) {
      const key = action.target.proposal || action.target.duty;
      return localize(`gdip.operation.${key}`, key);
    }
    const target = action.target ?? {};
    if (action.action_type === 'select_event_option' && (!action.title || action.title.includes('.option.'))) {
      return t('player_events.unnamed', { n: target.option_index + 1 });
    }
    if (action.action_type === 'withdraw_galactic_proposal') return t('gdip.choice.withdraw');
    if ('accept' in target) return t(target.accept ? 'gdip.choice.accept' : 'gdip.choice.reject');
    if ('support' in target) return t(target.support ? 'gdip.choice.support' : 'gdip.choice.oppose');
    if (target.stance) return localize(`gdip.choice.${target.stance}`, target.stance);
    return action.title || localize(`gdip.operation.${action.id}`, action.name?.[ctx.i18n.locale]?.name ?? action.id);
  };
  // A consumed item, completed claim or closed operation can disappear from the next roster.
  const receiptTitle = receipt => {
    const target = receipt.target;
    const type = receipt.action_type;
    if (!type || !target) return receipt.operation_id;
    const name = receipt.name?.[ctx.i18n.locale]?.name;
    const direction = label({ ...receipt, id: target.operation || type });
    if (name && ('accept' in target || 'support' in target || target.stance || type === 'withdraw_galactic_proposal')) {
      return [name, direction].join(' · ');
    }
    return direction;
  };
  const action = () => findAction(data, selected);
  const scope = () => ({ session_id: data?.session_id, country_id: data?.country_id });
  const engineText = text => text ? h('div', { class: 'verbatim', lang: 'en' }, gameText(text)) : null;
  const item = (key, value, render) => ({ key, sig: canonical(value), render });
  const selectorCurrent = entry => entry?.candidate_source?.session_id === data?.session_id
    && Boolean(entry?.candidate_source?.snapshot_id);
  // Candidate order, labels and unrelated empires are presentation, not quote inputs.
  const selectorIdentity = entry => canonical([entry?.candidate_source?.session_id, entry?.candidate_source?.snapshot_id,
    entry?.target, entry?.inputs?.map(({ options, ...input }) => input)]);
  const selectorQualified = entry => Boolean(entry.qualification) && writeDisposition(entry, { writeAllowed: true }).ok;
  const choiceValue = value => value !== null && typeof value === 'object' ? canonical(value) : String(value);
  const unavailableReason = (code, fallback) => code ? localize(`gdip.selectors.reason.${code}`, t(fallback)) : t(fallback);
  const eventUnavailable = entry => entry?.action_type === 'select_event_option' && entry.candidate_available === false;
  const definitionLabel = (option, index) => option.label && option.label !== option.value
    ? option.label : t('gdip.selectors.unnamed_definition', { number: ctx.i18n.number(index + 1) });

  function lockedValue(entry, input) {
    if (entry.group === 'proposals' && input.name === 'target_country_id') {
      return data?.commitment?.counterparty_id;
    }
  }

  function isCountry(entry, input) {
    return input.name === 'target_country_id' || (input.name === 'destination_id'
      && ['improve_relations', 'harm_relations'].includes(entry.target?.duty));
  }

  function targetInputs(entry) {
    const field = selectorField(entry);
    if (field) {
      const descriptor = entry.inputs.find(input => input.name === field && input.type === 'choice');
      return [descriptor ?? { name: field, type: 'choice', options: [] },
        ...entry.inputs.filter(input => input.name !== field)];
    }
    return (entry?.inputs || []).map(input => isCountry(entry, input) && (input.type !== 'choice' || !Array.isArray(input.options))
      ? { ...input, type: 'choice', options: [] } : input);
  }

  function targetFor(entry) {
    const target = { ...entry.target };
    for (const input of targetInputs(entry)) {
      const raw = controls.get(input.name)?.value ?? '';
      const locked = lockedValue(entry, input);
      const value = locked !== undefined ? locked : input.type === 'choice'
        ? input.options.find(opt => choiceValue(opt.value) === raw)?.value
        : quantityValue(input, raw, entry.action_type === 'remove_system_claim'
          ? entry.inputs.find(field => field.name === 'system_id').options.find(opt => opt.value === target.system_id) : null);
      if (value === undefined || (input.type === 'choice' && !input.options.some(opt => opt.value === value && !opt.disabled))) return null;
      if (input.name === 'amount' && entry.action_type === 'offer_trade_deal') {
        const resource = entry.inputs.find(field => field.name === 'resource').options.find(opt => opt.value === target.resource);
        if (!resource || value > resource.max) return null;
      }
      target[input.name] = value;
    }
    return target;
  }

  function frame() {
    return ctx.store.get('status')?.data?.session?.game_date
      ?? ctx.store.get('overview')?.data?.observation?.game_date;
  }

  function operationState(entry) {
    return canonical([frame(), scope(), entry?.id, entry?.action_type, selectorIdentity(entry),
      entry?.authorization, entry?.qualification, entry?.candidate_available, entry?.reason_code,
      data?.commitment?.counterparty_id, data?.write_allowed, Boolean(refreshError)]);
  }

  function identity(entry, target) {
    return { session: data.session_id, country: data.country_id, operationId: entry.id, target,
      authorization: entry.authorization, qualification: entry.qualification, commitmentId,
      decisionFrame: operationState(entry), revision };
  }

  function select(entry) {
    const current = findAction(data, entry.id);
    if (!current || eventUnavailable(current)) return;
    selected = entry.id;
    revision++;
    quote = null;
    message = null;
    render(true);
  }

  function choiceButton(entry, withAuthorization = false) {
    const target = entry.target;
    const danger = target?.accept === false || target?.support === false || target?.stance === 'oppose';
    const style = withAuthorization ? 'item' : `btn small${danger ? ' danger' : ''}`;
    const disabled = eventUnavailable(entry) || entry.reason_code === 'current_stance';
    const button = h('button', { class: `${style} gdip-operation`, type: 'button', 'data-operation': entry.id, disabled,
      'aria-pressed': String(entry.id === selected), on: { click: () => select(entry) } },
    h('span', { class: 'grow' }, label(entry)),
    withAuthorization ? h('span', { class: 'dim tiny' }, authorization(entry)) : null);
    return disabled ? h('div', { class: 'gdip-event-option' }, button,
      h('div', { class: 'dim tiny gdip-event-reason' }, entry.reason_code === 'current_stance'
        ? t('gdip.selectors.reason.current_stance') : eventOptionReason(t, entry))) : button;
  }

  function renderRoster() {
    const groups = groupActions(data?.actions?.filter(entry => visibleOperation(entry)
      && (['proposals', 'assignments'].includes(entry.group) || candidateScoped(entry))));
    reconcileKeyed(roster.bodyEl, groups.map(({ group }) => item(group, group, () => h('section', null,
      h('div', { class: 'label gdip-group' }, localize(groupKey(group), group)), h('div', { class: 'gdip-group-actions' })))));
    groups.forEach(({ actions }, i) => reconcileKeyed(roster.bodyEl.children[i].children[1],
      actions.map(entry => item(entry.id, [label(entry), entry.authorization, selected === entry.id],
        () => choiceButton(entry, true)))));
  }

  function renderInbox() {
    const pending = data?.pending;
    const events = data?.player_events;
    const row = (entry, operations) => h('article', { class: 'gdip-inbox-item' },
      h('div', { class: 'label' }, entry.kind ? localize(`gdip.group.${entry.kind}`, entry.kind) : t('gdip.group.events')),
      h('div', null, entry.title || t(`gdip.inbox_title.${entry.kind || 'event'}`, { default: t('gdip.inbox_title.unknown') })),
      h('div', { class: 'dim tiny' }, [entry.detail, entry.date, entry.state].filter(Boolean).join(' · ')),
      h('div', { class: 'row gdip-choices' }, operations.map(op => choiceButton(op))),
      entry.title_key && !entry.title ? detailToggle(t, entry.title_key) : null);
    const rows = (events?.items || []).map(entry => {
      const operations = (data.actions || []).filter(op => op.id.startsWith(`event/${entry.open_event_id}/`));
      const id = `event:${entry.source}:${entry.open_event_id ?? entry.saved_event_id ?? entry.event_key}`;
      const untranslated = entry.title === entry.event_key || entry.title?.startsWith(`${entry.event_key}.`);
      return item(id, [entry, operations, operations.some(op => op.id === selected) ? selected : null], () => row({
        title: untranslated ? null : entry.title,
        title_key: untranslated ? entry.title : null,
        date: entry.expires_at || entry.date,
        state: entry.source === 'save' ? t('gdip.event.saved') : t('gdip.event.open'),
      }, operations));
    });
    for (const entry of pending?.items || []) {
      const operations = entry.action_ids.map(id => findAction(data, id)).filter(Boolean);
      rows.push(item(entry.id, [entry, operations, operations.some(op => op.id === selected) ? selected : null], () => row(entry, operations)));
    }
    if (pending?.available === false) rows.push(item('unavailable', pending.reason, () => {
      const unqualified = definitionUnavailable(pending.reason);
      if (unqualified) return definitionNotice(unqualified);
      const localized = executionReason(pending.reason);
      return stateBox('caution', t('gdip.inbox_limited'), localized !== pending.reason ? localized : null,
        localized === pending.reason ? pending.reason : null);
    }));
    if (pending?.truncated) rows.push(item('truncated', true, () => h('p', { class: 'dim' }, t('gdip.inbox_truncated'))));
    if (!rows.length) rows.push(item('empty', true, () => h('p', { class: 'dim' }, t('gdip.inbox_empty'))));
    reconcileKeyed(inbox.bodyEl, rows);
  }

  function costLine({ label, key, entries }) {
    const value = key ? t(key) : entries.map(([resource, amount]) =>
      `${ctx.i18n.number(amount, { maximumFractionDigits: 5 })} ${t(`res.${resource}`, { default: resource })}`).join(' · ');
    return t('execution.cost.line', { label: t(label), value });
  }

  function renderReceipts() {
    const rows = new Map(transientReceipts);
    for (const receipt of data?.receipts || []) rows.set(receipt.request_id, receipt);
    reconcileKeyed(receipts.bodyEl, [...rows.values()].map(receipt => {
      const operation = findAction(data, receipt.operation_id);
      const title = operation && !receipt.name ? label(operation) : receiptTitle(receipt);
      const stage = receipt.save_evidence?.effect_stage;
      const effect = [
        'association_proposal_observed', 'association_changed', 'insult_observed',
        'rivalry_changed', 'community_membership_changed',
        'subject_proposal_observed', 'subject_agreement_active', 'release_request_observed', 'subject_released',
        'subject_terms_proposed', 'subject_terms_active', 'resolution_vetoed', 'resolution_frozen',
        'diplomatic_weight_borrowed',
        'war_declared', 'defender_war_goal_set', 'peace_concluded', 'peace_proposal_observed',
      ].includes(stage) ? t(`gdip.effect_stage.${stage}`) : null;
      const unqualified = definitionUnavailable(receipt.reason);
      const tier = receiptTier(receipt.status);
      return item(receipt.request_id, [receipt, title], () => h('article', { class: 'gdip-receipt', 'data-receipt-status': receipt.status },
        h('strong', null, title),
        receipt.action_type === 'offer_trade_deal' ? h('div', null, tradeTerms(receipt.target)) : null,
        receipt.target_name ? h('div', { class: 'dim small' }, receipt.target?.subject_diplomacy
          ? t(`gdip.term.${receipt.target.subject_diplomacy}`) : receipt.target?.favors
            ? t('gdip.favors', { count: receipt.target.favors }) : receipt.target_name) : null,
        unqualified ? null : h('span', { class: 'badge-s', 'data-tier': tier.tier }, t(tier.labelKey)),
        ...quoteCostRows(receipt.validated_price).map(row => h('div', { class: 'dim small' },
          costLine({ ...row, label: 'gdip.validated_price' }))),
        effect ? h('div', { class: 'small' }, effect) : null,
        h('span', { class: 'dim tiny' }, [receipt.game_date, receipt.save_date && t('gdip.month_save', { date: receipt.save_date })].filter(Boolean).join(' · ')),
        receipt.related_commitment ? h('a', { href: `#/diplomacy/politics/${encodeURIComponent(receipt.related_commitment)}` },
          t('gdip.open_commitment')) : null,
        unqualified ? definitionNotice(unqualified) : effect || receipt.status === 'confirmed' ? null : engineText(receipt.reason)));
    }));
    receipts.hidden = !rows.size;
  }

  function definitionNotice(unqualified) {
    return h('div', { class: 'notice-line', role: 'status' },
      h('div', { class: 'col' }, h('strong', null, definitionUnavailableText(t, unqualified.table)),
        detailToggle(t, unqualified.reason)));
  }

  function quotePanel(view, isSelector, showEngineReason = false) {
    if (view.unqualified) return h('div', { 'data-quote-state': view.state }, definitionNotice(view.unqualified));
    const acceptance = acceptanceView(view.quote);
    const total = acceptance?.total == null ? '—' : ctx.i18n.number(acceptance.total);
    const disclosure = view.disclosure;
    const reason = view.reason || view.quote?.eligibility_reason;
    const costs = view.state === 'instance' ? quoteCostRows(view.raw.parameter_sources) : [];
    return h('div', { class: 'gdip-quote', 'data-quote-state': view.state },
      h('strong', null, t(view.state === 'instance' ? 'gdip.eligible' : 'gdip.ineligible')),
      action()?.action_type === 'offer_trade_deal' && view.state === 'instance'
        ? h('div', null, tradeTerms(view.raw.parameters)) : null,
      ...costs.map((row, index) => h('div', {
        class: 'dim',
        ...(index === 0 ? { 'data-quote-upfront': canonical(view.raw.parameter_sources.price || {}),
          'data-quote-price-status': view.raw.parameter_sources.price_status } : {}),
      }, costLine(row))),
      isSelector && reason ? h('div', null,
        view.state === 'instance' ? null : h('div', null, unavailableReason(reason, 'gdip.selectors.quote_refused')),
        showEngineReason ? engineText(reason) : detailToggle(t, { reason_text: reason })) : engineText(reason),
      acceptance ? h('div', null, t(`gdip.acceptance.${acceptance.status}`, { total }),
        h('ul', { class: 'gdip-factors' }, acceptance.factors.map(line => h('li', { lang: 'en', class: 'verbatim' }, gameText(line))))) : null,
      disclosure ? h('dl', { class: 'gdip-effects' }, [
        ['known', 'known_effects'], ['conditional', 'conditional_effects'], ['hidden', 'hidden_or_unparsed'],
      ].flatMap(([kind, field]) => {
        const value = disclosure[field];
        if (value == null || value === false || (Array.isArray(value) && !value.length)) return [];
        const asText = x => typeof x === 'string' ? x : x.text || x.label || x.script || canonical(x);
        return [h('dt', null, t(`gdip.effect.${kind}`)),
          h('dd', { class: 'verbatim' }, Array.isArray(value) ? value.map(asText).join(' · ') : value === true ? t('gdip.effect.undisclosed') : asText(value))];
      })) : null);
  }

  const heading = h('h3');
  const authLine = h('div', { class: 'dim gdip-auth' });
  const fields = h('div');
  const prompt = h('p', { class: 'dim' }, t('gdip.choose_action'));
  const form = h('div', null, heading, authLine, fields, prompt);
  const response = h('div', { 'aria-live': 'polite' });
  const quoteButton = h('button', { type: 'button', class: 'btn', id: 'gdip-quote-button',
    on: { click: requestQuote } }, t('gdip.quote'));
  const submitButton = h('button', { type: 'button', class: 'btn primary', id: 'gdip-submit-button',
    on: { click: submit } }, t('gdip.submit'));
  mount(details.bodyEl, form, response, h('div', { class: 'row gdip-choices' }, quoteButton, submitButton));

  function renderDetails(reset = false) {
    const entry = action();
    const scoped = candidateScoped(entry);
    const targetState = canonical([scope(), entry?.id, entry?.target, entry?.candidate_source?.session_id, data?.commitment?.counterparty_id]);
    const formState = canonical([targetState, entry?.inputs]);
    if (formState !== renderedForm) {
      const keep = !reset && renderedTarget === targetState;
      const previous = keep ? new Map(controls) : new Map();
      const focused = [...previous].find(([, control]) => control === document.activeElement)?.[0];
      renderedTarget = targetState;
      renderedForm = formState;
      controls.clear();
      mount(fields, targetInputs(entry).map(input => {
        const id = `gdip-input-${input.name}`;
        const locked = lockedValue(entry, input);
        const change = () => {
          revision++;
          if (scoped) quote = null;
          message = null;
          renderDetails();
        };
        const noChoices = input.type === 'choice' && input.options.length === 0;
        const attrs = { id, disabled: locked !== undefined || noChoices };
        const optionLabel = (option, index) => {
          if (input.name === 'years') return option.value ? t('gdip.trade.monthly', { n: option.value }) : t('gdip.trade.once');
          if (input.name === 'resource') return t('gdip.trade.available', {
            name: t(`gdip.trade.${option.value}`), n: ctx.i18n.number(option.max),
          });
          if (input.name === 'subject_diplomacy') return t(`gdip.term.${option.value}`);
          if (input.name === 'favors') return t('gdip.favors', { count: option.value });
          if (['definition', 'war_goal_type_key'].includes(input.name)) return definitionLabel(option, index);
          if (input.name === 'operation_id') return t('gdip.spy_operation', { id: option.value });
          if (input.name === 'first_contact_id') return t('gdip.contact_item', { id: option.value });
          if (input.name === 'event_chain') return option.label || t('gdip.chain_item', { number: index + 1 });
          if (input.name === 'target' && option.value?.kind === 'ideology' && option.adopted_here) {
            const name = option.label || t('gdip.selectors.unnamed_target', { number: ctx.i18n.number(index + 1) });
            return t('gdip.selectors.adopted_ideology', { name });
          }
          if (input.name === 'system_id' && option.level != null) {
            return t('gdip.claim_item', { name: option.label || t('gdip.system_item', { id: option.value }), level: option.level });
          }
          return option.label || t('gdip.selectors.unnamed_target', { number: ctx.i18n.number(index + 1) });
        };
        const control = input.type === 'choice'
          ? h('select', { ...attrs, on: { change } }, h('option', { value: '' }, t('gdip.choose')),
            input.options.map((opt, index) => h('option', { value: choiceValue(opt.value), disabled: opt.disabled === true },
              opt.disabled ? t('gdip.selectors.disabled_option', { label: optionLabel(opt, index) }) : optionLabel(opt, index))))
          : h('input', { ...attrs, type: 'number', min: input.min, max: input.max, step: 1, on: { input: change } });
        const raw = previous.get(input.name)?.value ?? '';
        const lost = raw !== '' && input.type === 'choice'
          && !input.options.some(opt => choiceValue(opt.value) === raw && !opt.disabled);
        if (lost) {
          revision++;
          quote = null;
          message = { key: 'gdip.target_removed' };
        }
        control.value = locked ?? (lost ? '' : raw);
        controls.set(input.name, control);
        const unavailable = (input.options || []).flatMap((option, index) => option.disabled ? [
          h('li', null, t('gdip.selectors.option_reason', { label: optionLabel(option, index),
            reason: unavailableReason(option.reason_code, 'gdip.selectors.option_unavailable') }),
          option.reason_text ? detailToggle(t, { reason_text: option.reason_text }) : null),
        ] : []);
        const labelKey = entry.action_type === 'join_federation' ? 'gdip.input.federation_recipient' : `gdip.input.${input.name}`;
        return h('div', null, h('label', { class: 'gdip-field', for: id }, localize(labelKey, input.name), control,
          noChoices && isCountry(entry, input) ? h('span', { class: 'dim tiny' }, t('gdip.no_country_candidates')) : null),
        unavailable.length ? h('ul', { class: 'gdip-unavailable-options dim small' }, unavailable) : null);
      }));
      if (focused) controls.get(focused)?.focus({ preventScroll: true });
    } else if (reset) {
      for (const input of targetInputs(entry)) controls.get(input.name).value = lockedValue(entry, input) ?? '';
    }
    heading.hidden = authLine.hidden = fields.hidden = !entry;
    prompt.hidden = Boolean(entry);
    if (entry) {
      const title = label(entry);
      const unavailable = entry.authorization === 'unavailable' && (
        entry.qualification === 'qualification_pending'
          ? t('execution.grant.qualification.qualification_pending')
          : t('execution.grant.edition_action_unavailable'));
      const quoteGate = scoped && !entry.qualification ? t('gdip.selectors.quote_unqualified')
        : scoped && entry.authorization === 'granted' && !selectorQualified(entry) ? t('gdip.selectors.quote_unqualified') : null;
      const grant = [authorization(entry), unavailable, quoteGate].filter(Boolean)
        .reduce((line, part) => line ? line + (/[.。!?！？]$/.test(line) ? ' ' : ' · ') + part : part, '');
      if (heading.textContent !== title) heading.textContent = title;
      if (authLine.textContent !== grant) authLine.textContent = grant;
    }
    const target = entry && targetFor(entry);
    const noChoices = targetInputs(entry).some(input => input.type === 'choice'
      && !input.options.some(option => !option.disabled) && !isCountry(entry, input));
    if (scoped) {
      for (const control of controls.values()) {
        control.disabled = !selectorCurrent(entry) || entry.candidate_available === false || noChoices;
      }
    }
    const stale = Boolean(quote && (!target || quoteStale(quote, identity(entry, target))));
    quoteButton.hidden = !entry;
    quoteButton.disabled = !canQuote(entry, target);
    submitButton.hidden = quote?.view.state !== 'instance';
    submitButton.disabled = !canSubmit(entry, target);
    const chosen = entry?.inputs?.flatMap(input => input.options || [])
      .find(option => option.value === target?.target_country_id);
    const currentState = [
      entry?.candidate_context?.current_term
        ? t('gdip.current_term', { term: t(`gdip.term.${entry.candidate_context.current_term}`) }) : null,
      entry?.action_type === 'leave_federation' && entry.candidate_context?.truce_countries
        ? t('gdip.departure', { countries: entry.candidate_context.truce_countries.join(', ') }) : null,
      typeof entry?.candidate_context?.community_member === 'boolean'
        ? t(entry.candidate_context.community_member ? 'gdip.current.community_member' : 'gdip.current.community_nonmember') : null,
      typeof chosen?.current_rival === 'boolean'
        ? t(chosen.current_rival ? 'gdip.current.rival' : 'gdip.current.not_rival') : null,
      typeof chosen?.current_associate === 'boolean'
        ? t(chosen.current_associate ? 'gdip.current.associate' : 'gdip.current.not_associate') : null,
    ].filter(Boolean).join(' · ');
    reconcileKeyed(response, [
      ...(currentState ? [item('current-state', currentState, () => h('p', { class: 'dim' }, currentState))] : []),
      ...(scoped && !selectorCurrent(entry) ? [item('candidate-scope', false,
        () => h('p', { class: 'dim' }, t('gdip.selectors.candidate_scope')))] : []),
      ...((entry?.candidate_available === false || noChoices) && !quote ? [item('eligibility',
        [entry?.reason_code, entry?.reason_text],
        () => h('div', { class: 'dim gdip-event-reason' }, eventUnavailable(entry) ? eventOptionReason(t, entry)
          : unavailableReason(entry?.reason_code, 'gdip.candidate_unavailable')))] : []),
      ...(message ? [item('message', message, () => message.unqualified ? definitionNotice(message.unqualified) : message.error
        ? errorState(t, message.error, t(message.key)) : stateBox('caution', t(message.key)))] : []),
      ...(quote ? [item('quote', [stale, quote.view, quote.used], () =>
        stale ? stateBox('caution', t('gdip.stale')) : quotePanel(quote.view, scoped, directDiplomaticAction(entry)))] : []),
    ]);
  }

  function render(reset = false) {
    const commitment = data?.commitment;
    const commitmentState = canonical(commitment);
    if (renderedCommitment !== commitmentState) {
      renderedCommitment = commitmentState;
      mount(commitmentPanel, commitment ? h('div', { class: 'notice-line info' },
        h('a', { href: `#/diplomacy/politics/${encodeURIComponent(commitment.commitment_id)}` }, t('gdip.open_commitment')),
        h('p', { class: 'verbatim' }, commitment.text)) : null);
    }
    const next = refreshError ? ['gdip.refresh_failed', refreshError.kind, refreshError.message] : !data ? ['gdip.loading'] :
      data.write_allowed ? [] : ['gdip.read_only', data.reason];
    const sig = canonical(next);
    if (renderedState !== sig) {
      renderedState = sig;
      const reason = refreshError ? null : next[1];
      const unqualified = definitionUnavailable(reason);
      const localized = executionReason(reason);
      mount(status, refreshError ? errorState(t, refreshError, t('gdip.refresh_failed'))
        : unqualified ? definitionNotice(unqualified) : next.length ? stateBox('caution', t(next[0]), localized !== reason ? localized : null,
        localized === reason ? reason : null) : null);
    }
    renderRoster();
    renderInbox();
    renderReceipts();
    renderDetails(reset);
  }

  async function refresh() {
    if (loading) return;
    loading = true;
    const requested = commitmentId;
    const params = new URLSearchParams();
    if (ctx.i18n.locale) params.set('locale', ctx.i18n.locale);
    if (requested) params.set('commitment_id', requested);
    const result = await ctx.api.get(params.size ? `${PATH}?${params}` : PATH);
    loading = false;
    if (requested !== commitmentId) return refresh();
    const previous = operationState(action());
    const source = selectorIdentity(action());
    const routeScope = canonical(scope());
    refreshError = result.ok ? null : result.error;
    if (result.ok) {
      data = result.data;
      if (routeScope !== canonical(scope())) {
        selected = null;
        quote = null;
        message = null;
        transientReceipts.clear();
      }
      if (!action()) {
        selected = null;
        quote = null;
        message = null;
      }
      if (candidateScoped(action()) && source !== selectorIdentity(action())) {
        quote = null;
        message = null;
      }
      if (eventUnavailable(action())) {
        quote = null;
        message = null;
      }
    }
    if (previous !== operationState(action())) revision++;
    render();
  }

  function canQuote(entry, target) {
    return entry && target && !eventUnavailable(entry) && !busy && !refreshError && data.write_allowed && entry.authorization === 'granted'
      && (!candidateScoped(entry) || (entry.candidate_available !== false && selectorCurrent(entry) && selectorQualified(entry)));
  }

  function canSubmit(entry, target) {
    return canQuote(entry, target) && quote?.view.instanceId && !quote.used && writeDisposition(entry, {
      writeAllowed: !refreshError && data.write_allowed, stale: quoteStale(quote, identity(entry, target)),
    }).ok;
  }

  async function requestQuote() {
    const entry = action();
    const target = entry && targetFor(entry);
    if (!canQuote(entry, target)) return renderDetails();
    const signature = quoteSignature(identity(entry, target));
    const body = { ...scope(), operation_id: entry.id, target,
      ...(commitmentId ? { related_commitment: commitmentId } : {}) };
    message = null;
    busy = true;
    quote = null;
    renderDetails();
    const result = await ctx.api.post(`${PATH}/quote`, body);
    busy = false;
    const current = action();
    const currentTarget = current && targetFor(current);
    if (canQuote(current, currentTarget) && signature === quoteSignature(identity(current, currentTarget))) {
      if (result.ok) quote = { signature, view: quoteView(result.data), used: false, requestId: crypto.randomUUID() };
      else message = { key: 'gdip.quote_failed', error: result.error,
        unqualified: definitionUnavailable(result.error.payload?.detail, result.error.message) };
    }
    renderDetails();
  }

  async function submit() {
    const entry = action(), offer = quote;
    if (!canSubmit(entry, entry && targetFor(entry))) return renderDetails();
    const exactScope = scope();
    const exactCommitment = commitmentId;
    const body = { ...exactScope, operation_id: entry.id, request_id: offer.requestId, instance_id: offer.view.instanceId,
      ...(commitmentId ? { related_commitment: commitmentId } : {}) };
    offer.used = true;
    busy = true;
    renderDetails();
    const result = await ctx.api.post(`${PATH}/submit`, body);
    busy = false;
    if (canonical(exactScope) === canonical(scope()) && exactCommitment === commitmentId) {
      if (result.ok) transientReceipts.set(offer.requestId, result.data.receipt);
      else {
        const unqualified = definitionUnavailable(result.error.payload?.detail, result.error.message);
        const rejected = ['validation', 'unavailable'].includes(result.error.kind) || [403, 409].includes(result.error.status);
        transientReceipts.set(offer.requestId, { request_id: offer.requestId, operation_id: entry.id,
          status: rejected ? 'rejected' : 'unknown', reason: unqualified?.reason ?? result.error.message });
        if (quote === offer && !unqualified) message = { key: rejected ? 'gdip.submit_failed' : 'gdip.submit_unknown' };
      }
    }
    render();
    await refresh();
  }

  return { el, onShow(params = []) {
    if (commitmentId !== params[0]) {
      commitmentId = params[0];
      data = selected = quote = message = null;
      refreshError = null;
      revision++;
      transientReceipts.clear();
      render();
    }
    renderDetails();
    refresh();
    if (!interval) {
      interval = setInterval(refresh, 4500);
      let date = frame();
      const onFrame = () => {
        if (date === frame()) return;
        date = frame();
        revision++;
        renderDetails();
      };
      const stops = ['status', 'overview'].map(key => ctx.store.on(key, onFrame));
      stopFrameUpdates = () => stops.forEach(stop => stop());
    }
  },
    onHide() {
      clearInterval(interval);
      interval = null;
      stopFrameUpdates?.();
      revision++;
    },
  };
}
