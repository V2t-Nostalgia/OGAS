import { h } from '../core/dom.js';
import { managedLocked } from '../logic/overview.js';
import { classifyExecution, desktopActionLabel, desktopGrantGroups, desktopGrantText } from '../logic/execution.js';
import { defList, errorState, field, gateNote, modal, roleLabel, stateBox, tierChip } from './ui.js';

const ROLES = ['economy', 'military', 'diplomacy'];

export function createByoaSettings(ctx, { block, visible, rerender }) {
  const { t, api, desktop, identity } = ctx;
  const player = Number(identity.country_id);
  let country = player, claim = null;
  function actors() {
    const state = ctx.store.get('managedEmpires'), view = state?.data;
    const status = ctx.store.get('status');
    if (state?.error || status.error || managedLocked(status.data?.session) || !view?.available
        || view.session_id !== identity.session_id || view.player_country_id !== player) return [];
    return view.empires.filter(r => r.state === 'active' && r.selected && r.execution)
      .map(r => ({ ...r, key: JSON.stringify([view.scope, r.country_id, r.claim_sequence]) }));
  }
  const actor = () => actors().find(row => row.key === claim);
  const execution = () => country === player ? ctx.store.get('status').data?.session?.desktop_execution : actor()?.execution;
  let data = null;
  let error = null;
  let busy = false;
  let dialog = null;
  let visit = 0;
  const initialDraft = () => ({ label: '', department: ROLES[0], mode: 'department_delegate', profile: 'empire_read', hours: '24' });
  let issueDraft = initialDraft();

  async function reload() {
    const opened = visit;
    const [credentials, assignments, grants, receipts, backend] = await Promise.all([
      api.get('byoa/tokens'), api.get('byoa/registrations'),
      api.get('byoa/action-grants'), api.get(`byoa/action-receipts/${player}`), desktop.backend.state(),
    ]);
    if (opened !== visit) return;
    error = [credentials, assignments, grants, receipts].find(result => !result.ok)?.error || null;
    if (!credentials.ok || !assignments.ok) return;
    data = { tokens: credentials.data.tokens, registrations: assignments.data.registrations,
      grants: grants.ok ? grants.data.grants : null, receipts: receipts.ok ? receipts.data.receipts : null,
      url: backend.byoaBaseUrl };
  }

  function showBearer(bearer) {
    const key = h('input', { type: 'text', readonly: true, autocomplete: 'off', spellcheck: false, value: bearer });
    const copied = h('div', { role: 'status', class: 'tiny' });
    dialog = modal(ctx, {
      title: t('byoa.one_time'), body: [
        gateNote(t('byoa.one_time_help')),
        field(t('byoa.token'), key),
        defList([[t('byoa.loopback'), data.url]]), copied,
      ],
      actions: h('button', { class: 'btn primary', type: 'button', on: { click: async () => {
        try {
          await navigator.clipboard.writeText(key.value);
          dialog.close();
          ctx.flash(t('byoa.copied'));
        } catch {
          key.select();
          copied.textContent = t('byoa.copy_manually');
        }
      } } }, t('byoa.copy')),
      onClose: () => { key.value = ''; dialog = null; },
    });
  }

  async function change(path, method, body) {
    if (busy) return;
    const opened = visit;
    busy = true;
    rerender();
    try {
      const result = await api.request(path, { method, body });
      if (opened !== visit) return;
      if (!result.ok) {
        error = result.error;
        return;
      }
      if (result.data.bearer) { issueDraft = initialDraft(); showBearer(result.data.bearer); }
      await reload();
    } finally {
      busy = false;
      if (visible()) rerender();
    }
  }

  function issueForm() {
    const managed = country !== player;
    const choices = actors();
    const picker = choices.length || managed ? field(t('byoa.binding'), h('select', {
      disabled: busy, name: 'byoa-empire', on: { change: event => {
        const next = actors().find(row => row.key === event.target.value);
        if (busy || (!next && event.target.value !== 'player')) return;
        country = next?.country_id ?? player;
        claim = next?.key ?? null;
        issueDraft = initialDraft();
        rerender();
      } },
    }, h('option', { value: 'player', selected: !managed }, t('byoa.player')),
    managed && !actor() ? h('option', { disabled: true, selected: true }, t('state.unavailable')) : null,
    choices.map(row => h('option', { value: row.key, selected: row.key === claim }, `${row.name} (#${row.country_id})`)))) : null;
    if (managed) Object.assign(issueDraft, { mode: 'empire_governor', profile: 'submit_actions' });
    const label = h('input', { required: true, maxlength: 80, type: 'text', value: issueDraft.label,
      on: { input: event => { issueDraft.label = event.target.value; refresh(); } } });
    const department = h('select', { on: { change: event => { issueDraft.department = event.target.value; } } },
      ROLES.map(role => h('option', { value: role, selected: role === issueDraft.department }, roleLabel(t, role))));
    const departmentField = field(t('byoa.department'), department);
    const mode = h('select', { on: { change: (event) => {
      issueDraft.mode = event.target.value;
      departmentField.hidden = issueDraft.mode !== 'department_delegate';
    } } },
    h('option', { value: 'department_delegate', selected: issueDraft.mode === 'department_delegate' }, t('byoa.delegate')),
    h('option', { value: 'empire_governor', selected: issueDraft.mode === 'empire_governor' }, t('byoa.governor')));
    departmentField.hidden = issueDraft.mode !== 'department_delegate';
    const profile = h('select', { 'aria-label': t('byoa.profile'), on: { change: event => { issueDraft.profile = event.target.value; } } },
      h('option', { value: 'empire_read', selected: issueDraft.profile === 'empire_read' }, t('byoa.profile_read')),
      h('option', { value: 'submit_actions', selected: issueDraft.profile === 'submit_actions' }, t('byoa.profile_submit')));
    const lifetime = h('input', { type: 'number', min: 1, max: 720, step: 1, value: issueDraft.hours, required: true,
      on: { input: event => { issueDraft.hours = event.target.value; refresh(); } } });
    mode.disabled = profile.disabled = managed;
    const valid = () => (!managed || actor()) && label.value.trim() && Number.isInteger(Number(lifetime.value)) && +lifetime.value >= 1 && +lifetime.value <= 720;
    const submit = h('button', { type: 'submit', class: 'btn primary' }, t('byoa.issue'));
    const refresh = () => { submit.disabled = busy || !valid(); };
    refresh();
    return h('form', { on: { submit: (event) => {
      event.preventDefault();
      const cleaned = label.value.trim();
      if (busy || !valid()) return;
      change('byoa/tokens', 'POST', {
        country_id: country, mode: mode.value, profile: profile.value, label: cleaned,
        ...(mode.value === 'department_delegate' ? { department: department.value } : {}),
        expires_in_seconds: Number(lifetime.value) * 3600,
      });
    } } },
    h('div', { class: 'form-grid' }, picker, field(t('byoa.label'), label), field(t('byoa.mode'), mode),
      departmentField, field(t('byoa.profile'), profile), field(t('byoa.hours'), lifetime)),
    submit);
  }

  function tokenCard(token, registrations) {
    const active = !token.revoked_at && Date.parse(token.expires_at) > Date.now();
    const assignment = registrations.find((row) => row.token_id === token.token_id);
    const own = token.session_id === identity.session_id && String(token.country_id) === String(country) && (country === player || actor());
    const governor = token.mode === 'empire_governor';
    const status = token.revoked_at ? 'byoa.revoked' : active ? 'byoa.active' : 'byoa.expired';
    const button = (key, fn) => h('button', { type: 'button', class: 'btn small', disabled: busy, on: { click: fn } }, t(key));
    return h('article', { class: 'role-card' },
      h('header', null, h('h4', null, token.label), h('span', { class: 'tiny dim' }, t(status))),
      defList([
        [t('byoa.mode'), t(governor ? 'byoa.governor' : 'byoa.delegate')],
        [t('byoa.profile'), t(token.profile === 'submit_actions' ? 'byoa.profile_submit'
          : token.profile === 'omniscient_read' ? 'byoa.profile_omniscient' : 'byoa.profile_read')],
        token.department ? [t('byoa.department'), roleLabel(t, token.department)] : null,
        [t('byoa.binding'), `${token.session_id} · #${token.country_id}`],
        [t('byoa.expiry'), new Date(token.expires_at).toLocaleString()],
        assignment ? [t('byoa.assignment'), t(!active || assignment.state === 'paused' ? 'byoa.assignment_paused' : 'byoa.assignment_ready')] : null,
      ]),
      h('div', { class: 'row wrap-row' },
        !token.revoked_at ? button('byoa.revoke', () => change(`byoa/tokens/${token.token_id}`, 'DELETE')) : null,
        assignment ? button(governor ? 'byoa.unregister' : 'byoa.reclaim',
          () => change(`byoa/registrations/${assignment.registration_id}`, 'DELETE')) : null,
        active && own && ['empire_read', 'submit_actions'].includes(token.profile) && !assignment && (governor || token.department)
          ? button(governor ? 'byoa.register' : 'byoa.assign', () => change('byoa/registrations', 'POST', {
            country_id: country, token_id: token.token_id,
            ...(governor ? {} : { department: token.department }),
          })) : null));
  }

  function externalGrants() {
    const desktop = execution();
    if (!data?.grants || desktop?.country_id !== country) return stateBox('empty', t('byoa.no_actions'));
    const granted = new Set(data.grants[String(country)] || []);
    const local = new Set(desktop.granted_actions);
    const groups = desktopGrantGroups(desktop).map(group => ({
      ...group, actions: group.actions.filter(action => action.supported || granted.has(action.action_type)),
    })).filter(group => group.actions.length);
    if (!groups.length) return stateBox('empty', t('byoa.no_actions'));
    return groups.map(group => h('div', { class: 'col execution-grant-group' },
      h('span', { class: 'label' }, roleLabel(t, group.department)),
      group.actions.map(action => {
        const action_type = action.action_type;
        const { label } = desktopGrantText(t, action, ctx.i18n.locale);
        const active = granted.has(action_type);
        const enabled = local.has(action_type) && action.supported && !desktop.reason;
        return h('label', { class: 'row wrap-row' },
          h('input', { type: 'checkbox', name: `external-action-${action_type}`, checked: active,
            disabled: busy || (!active && !enabled), on: { change: event => change('byoa/action-grants', 'POST',
              { country_id: country, action_type, enabled: event.target.checked }) } }),
          h('span', null, label),
          enabled ? null : h('span', { class: 'tiny dim' }, t(local.has(action_type)
            ? 'byoa.external_action_unavailable' : 'byoa.needs_local_grant')));
      })));
  }

  function receiptRows() {
    if (!data?.receipts) return stateBox('empty', t('byoa.receipts_unavailable'));
    if (!data.receipts.length) return stateBox('empty', t('byoa.no_receipts'));
    return data.receipts.map(receipt => {
      const raw = receipt.confirmed_by_save ? 'confirmed_by_save' : receipt.effect_refuted_by_save
        ? 'effect_refuted_by_save' : receipt.state === 'accepted' ? 'provisional_pending_save'
          : receipt.state === 'rejected' ? 'rejected_before_post' : 'uncertain';
      const { tier, labelKey } = classifyExecution({ raw_state: raw });
      const specific = raw === 'uncertain' ? labelKey : `execution.receipt.${raw === 'provisional_pending_save' ? 'pending_save' : raw}`;
      return h('article', { class: 'role-card' },
        h('header', null, h('h4', null, desktopActionLabel(t, execution(), receipt.action_type, ctx.i18n.locale,
          t('execution.grant.unnamed_action'))), tierChip(t, tier, specific)),
        defList([[t('byoa.request_id'), receipt.request_id]]),
        receipt.checked_snapshot_id || receipt.error_code ? h('details', { class: 'more' },
          h('summary', null, t('command.receipt')), defList([
            [t('byoa.checked_save'), receipt.checked_snapshot_id],
            [t('byoa.receipt_error'), receipt.error_code],
          ])) : null);
    });
  }

  return {
    statusSignature() {
      const current = execution();
      return JSON.stringify([actors().map(row => [row.key, row.name]),
        current && [current.country_id, current.reason, current.granted_actions, current.actions]]);
    },
    show() {
      visit += 1;
      data = error = null;
      reload().catch((caught) => { error = caught; }).finally(() => { if (visible()) rerender(); });
    },
    leave() {
      visit += 1;
      if (country !== player) { country = player; claim = null; issueDraft = initialDraft(); }
      dialog?.close();
    },
    render() {
      return [
        error ? errorState(t, error, t('byoa.failure')) : null,
        block(t('byoa.issue'), t('byoa.scope'), issueForm(), defList([[t('byoa.loopback'), data?.url]])),
        block(t('byoa.tokens'), t('byoa.assign_help'), !data
          ? error ? null : stateBox('loading', t('state.loading'))
          : data.tokens.length ? data.tokens.map((token) => tokenCard(token, data.registrations))
            : stateBox('empty', t('byoa.none'))),
        block(t('byoa.action_grants'), t('byoa.action_grants_help'), externalGrants()),
        country !== player ? gateNote(t('byoa.managed_receipts')) : block(t('byoa.receipts'), t('byoa.receipts_help'),
          h('button', { type: 'button', class: 'btn small', disabled: busy, on: { click: async () => {
            await reload();
            if (visible()) rerender();
          } } }, t('byoa.refresh_receipts')), receiptRows()),
      ];
    },
  };
}
