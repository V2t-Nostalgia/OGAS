import { h, patchList } from '../core/dom.js';
import { check, gateNote, roleLabel } from './ui.js';
import { canChangeDesktopGrant, desktopGrantGroups, desktopGrantText, revocationText } from '../logic/execution.js';
import { automaticPauseLabel } from '../logic/automatic-pause.js';
import { managedLocked } from '../logic/overview.js';

// The local player names one empire at a time. No operation is inferred from toggling delegation.
export function createManagedEmpires(ctx) {
  const { store, t } = ctx;
  const el = h('div', { class: 'col' });
  const data = () => store.get('managedEmpires') || {};
  const text = (key, args) => t(`managed.${key}`, args);
  let selected = '', scope = null, busy = false, notice = '', signature;
  const expanded = new Set();
  const name = row => `${row.name || t('game.unnamed_empire')} (#${row.country_id})`;
  function reason() {
    const session = store.get('status').data?.session;
    if (managedLocked(session) && !(session?.autonomy_revocation_reason && data().data?.release_only &&
        !session.sticky_locked && !session.multiplayer_guard?.sticky_locked && !session.multiplayer_guard?.room_state))
      return 'multiplayer_locked';
    if (data().error || store.get('status').error || !ctx.can('platform').ok) return 'offline';
    const view = data().data;
    if (!view) return 'loading';
    if (!view.available) return view.reason;
    if (view.session_id !== ctx.identity.session_id || view.player_country_id !== ctx.identity.country_id
      || session?.desktop_execution?.reason === 'campaign_identity_required') return 'campaign_identity_required';
    return null;
  }
  function rows() {
    return reason() ? [] : data().data.empires.filter(r => r.country_id !== ctx.identity.country_id);
  }
  async function change(id, operation, shownScope, sequence) {
    const view = data().data;
    const row = rows().find(r => r.country_id === id);
    if (busy || !row || view.scope !== shownScope || row.claim_sequence !== sequence
      || !row.operations.includes(operation) || (operation === 'claim' && row.state === 'released' && selected !== String(id))) return;
    busy = true;
    notice = '';
    refresh();
    try {
      const result = await ctx.api.post('bridge/managed-empires', {
        session_id: view.session_id, player_country_id: view.player_country_id, scope: view.scope,
        country_id: id, operation, claim_sequence: sequence,
      });
      if (result.ok) {
        notice = text('ack', { name: name(row), state: text('state.' + result.data.state) });
        if (result.data.meeting_error) notice += ' ' + text('meeting_unavailable');
        selected = '';
      } else notice = text('failed');
    } catch {
      notice = text('failed');
    } finally {
      for (const key of ['selection', 'overview', 'modules', 'status']) ctx.data.refresh(key);
      try {
        await ctx.data.refreshManaged();
      } finally {
        busy = false;
        refresh();
      }
    }
  }
  async function configure(row, shown, route, patch) {
    const active = rows().find(r => r.country_id === row.country_id && r.state === 'active');
    if (busy || shown !== scope || !active?.execution || active.claim_sequence !== row.claim_sequence) return;
    const execution = active.execution;
    if (patch.action_type) {
      const action = execution.actions.find(a => a.action_type === patch.action_type);
      if (!action || !canChangeDesktopGrant(execution, action, true)) return;
    } else if (execution.automatic_pause?.campaign_id !== patch.campaign_id) return;
    busy = true;
    notice = '';
    refresh();
    try {
      const result = await ctx.api.post(route, { session_id: execution.session_id, country_id: row.country_id, ...patch });
      if (!result.ok) notice = text('failed');
      await ctx.data.refreshManaged();
    } catch {
      notice = text('failed');
    } finally {
      busy = false;
      refresh();
    }
  }
  function controls(row) {
    const execution = row.execution;
    if (!execution || row.state !== 'active') return null;
    const shown = scope, id = row.country_id, pause = execution.automatic_pause;
    const panel = h('details', { open: expanded.has(id), on: { toggle: () => {
      if (el.contains(panel)) panel.open ? expanded.add(id) : expanded.delete(id);
    } } }, h('summary', null, text('permissions', { name: name(row) })));
    if (pause?.supported) {
      const unsupported = pause.capability?.reason === 'adapter_without_pause_control';
      panel.append(check(t('pause.settings.allow'), pause.enabled, enabled =>
        configure(row, shown, 'bridge/automatic-pause', { campaign_id: pause.campaign_id, enabled }), {
        name: 'managed-auto-' + id,
        disabled: busy || !pause.campaign_id || (!pause.enabled && (unsupported || !!execution.reason || !execution.granted_actions.length)),
        help: unsupported ? t('pause.settings.adapter_unavailable')
          : !execution.granted_actions.length ? text('grant_first') : t('pause.settings.help'),
      }));
      if (pause.external_pause) panel.append(gateNote(text(pause.external_pause.event_popup
        ? 'event_pause' : 'outside_pause', { date: pause.external_pause.game_date || '—' })));
      if (pause.observation_date && pause.decision_date) panel.append(h('p', { class: 'small' },
        text('window_dates', { observed: pause.observation_date, decision: pause.decision_date })));
      if (pause.permission_issue) panel.append(gateNote(automaticPauseLabel(t, { phase: 'pause_rejected', reason: pause.permission_issue })));
    }
    for (const group of desktopGrantGroups(execution)) {
      panel.append(h('div', { class: 'col execution-grant-group' }, h('span', { class: 'label' }, roleLabel(t, group.department)),
        group.actions.map(a => {
          const { label, help } = desktopGrantText(t, a, ctx.i18n.locale);
          return check(label, a.granted, enabled =>
            configure(row, shown, 'bridge/execution-grants', { action_type: a.action_type, enabled }), {
            name: `managed-action-${id}-${a.action_type}`, help, disabled: busy || !canChangeDesktopGrant(execution, a, true),
          });
        })));
    }
    return panel;
  }
  function refresh() {
    const view = data().data;
    const why = reason();
    const overview = store.get('overview').data;
    const governance = overview?.governance;
    const meeting = !why && overview?.diplomacy?.available && view.empires.some(r => r.state === 'active');
    if (scope !== view?.scope || why) {
      expanded.clear();
      selected = '';
      notice = '';
      scope = view?.scope;
    }
    const revoked = store.get('status').data?.session?.autonomy_revocation_reason;
    const next = JSON.stringify([why, revoked, why ? null : view, busy, notice, ctx.i18n.locale,
      meeting && [governance?.delegated, governance?.autonomy_enabled]]);
    if (next === signature) return;
    signature = next;
    if (why) {
      patchList(el, [{ key: next, create: () => gateNote(why === 'multiplayer_locked'
        ? revocationText(t, revoked) || t('execution.grant.multiplayer_locked') : text('reason.' + why)) }]);
      return;
    }
    const all = rows();
    if (!all.length) { patchList(el, [{ key: next, create: () => h('p', { class: 'dim small' }, text('empty')) }]); return; }
    const candidates = all.filter(r => r.state === 'released');
    if (!candidates.some(r => String(r.country_id) === selected)) selected = '';
    const btn = (row, op) => h('button', { type: 'button', class: op === 'release' ? 'btn small danger' : 'btn small',
      disabled: busy, on: { click: () => change(row.country_id, op, view.scope, row.claim_sequence) } }, text('op.' + op));
    const blocks = [];
    const add = (identity, create) => blocks.push({
      key: JSON.stringify([scope, ctx.i18n.locale, ...identity]), create,
    });
    if (view.release_only) add(['release_only', revoked], () =>
      gateNote(revocationText(t, revoked) || t('execution.grant.multiplayer_locked')));
    if (candidates.length) add(['claim', busy, candidates], () => {
      const picker = h('select', { 'aria-label': text('choose'), disabled: busy, on: { change: () => {
        selected = picker.value;
        claim.disabled = busy || !candidate()?.operations.includes('claim');
      } } }, h('option', { value: '' }, text('choose')),
      candidates.map(row => h('option', { value: row.country_id }, name(row))));
      picker.value = selected;
      const candidate = () => candidates.find(r => String(r.country_id) === selected);
      const claim = h('button', { type: 'button', class: 'btn small primary',
        disabled: busy || !candidate()?.operations.includes('claim'), on: { click: () => {
          const row = candidate();
          if (row) return change(row.country_id, 'claim', view.scope, row.claim_sequence);
        } } }, text('op.claim'));
      return h('div', { class: 'row wrap-row' }, picker, claim);
    });
    if (!view.paused) add(['pause'], () => gateNote(text('pause_game')));
    for (const row of all) {
      if (row.state === 'released') continue;
      // A grant poll updates only the controls. A different claim must invalidate the old click.
      const identity = [row.country_id, row.claim_sequence, row.state, busy];
      add(['operations', ...identity, row.name, row.operations, row.observation_failed, row.ended_at], () => h('div', { class: 'row wrap-row' },
        h('span', { class: 'grow wrap' }, name(row)),
        h('span', { class: 'badge-s' }, text('state.' + row.state)),
        row.ended_at ? h('span', { class: 'tiny dim num' }, row.ended_at) : null,
        row.observation_failed ? h('span', { class: 'small warn', role: 'status' }, text('observation_failed')) : null,
        row.operations.map(op => btn(row, op))));
      if (row.execution && row.state === 'active') {
        add(['permissions', ...identity, row.name, row.execution], () => controls(row));
      }
    }
    if (busy || notice) add(['notice', busy, notice], () =>
      h('div', { role: 'status', class: 'small' }, busy ? text('pending') : notice));
    if (all.some(r => r.selected)) add(['models'], () => h('p', { class: 'small dim' }, text('models')));
    if (meeting) add(['meeting', governance?.delegated, governance?.autonomy_enabled], () =>
      h('div', { class: 'row wrap-row' },
        h('a', { class: 'btn small', href: '#/diplomacy' }, text('open')),
        governance?.delegated === false ? h('span', { class: 'small' }, text('correspondence')) : null,
        governance?.autonomy_enabled === false
          ? h('a', { href: '#/settings/session', class: 'small' }, text('autonomy'))
          : null));
    patchList(el, blocks);
  }
  return { el, refresh, selected: () => rows().filter(r => r.selected).map(r => r.country_id) };
}
