// Execution permissions as one page that is saved once.
//
// The player changes any number of switches — one action, a whole department,
// everything — and nothing is sent until Save. One save is one request, so the
// backend reads the game's evidence once however many switches changed.
// Turning something off is always possible; turning it on needs a live
// single-player session, exactly as before. The irreversible-event switch is
// never part of "turn all on" or of the defaults.

import { h, mount } from '../core/dom.js';
import { desktopGrantGroups, desktopGrantText } from '../logic/execution.js';

// What the server currently holds, in the shape the page edits.
export function grantState(execution) {
  return {
    actions: new Set(execution.granted_actions || []),
    categories: new Set((execution.player_event_categories || []).filter((row) => row.granted).map((row) => row.category)),
    irreversible: execution.player_event_irreversible?.granted === true,
  };
}

export function grantChanges(execution, draft) {
  const saved = grantState(execution);
  const differ = (a, b) => [...a].filter((x) => !b.has(x)).length + [...b].filter((x) => !a.has(x)).length;
  return differ(saved.actions, draft.actions) + differ(saved.categories, draft.categories)
    + (saved.irreversible !== draft.irreversible ? 1 : 0);
}

// The request for one save. Event fields are sent only where the page offers them.
export function grantPayload(execution, draft) {
  const grants = { actions: [...draft.actions].sort() };
  if (execution.player_event_selection_supported === true) grants.event_categories = [...draft.categories].sort();
  if (execution.player_event_irreversible) grants.event_irreversible = draft.irreversible;
  return { session_id: execution.session_id, country_id: execution.country_id, grants };
}

export function createGrantsPanel(ctx, { defaultOn = true, onSaved } = {}) {
  const { t } = ctx;
  const el = h('div', { class: 'grants' });
  let execution = null;
  let online = false;
  let draft = null;
  let busy = false;
  let notice = null;
  let query = '';
  let showUnsupported = false;
  let shown = null;
  const closed = new Set();

  const rows = () => (execution.actions || []).filter((a) => a.capability?.qualification !== 'read_only' && a.action_type !== 'select_event_option');
  // Before the empire is handed over the page can still be prepared; nothing acts until then.
  const waiting = () => execution.reason === 'governance_required';
  const usable = () => online && (!execution.reason || waiting());
  const canTurnOn = (action) => usable() && action.supported;
  const eventsOffered = () => execution.player_event_selection_supported === true && (execution.player_event_categories || []).length > 0;

  function setAll(on, list = rows()) {
    for (const action of list) {
      if (!on) draft.actions.delete(action.action_type);
      else if (canTurnOn(action)) draft.actions.add(action.action_type);
    }
  }

  function applyDefaults() {
    draft.actions = new Set();
    draft.categories = new Set();
    draft.irreversible = false;
    if (defaultOn) {
      setAll(true);
      if (eventsOffered() && usable()) draft.categories = new Set(execution.player_event_categories.map((row) => row.category));
    }
  }

  async function save() {
    if (busy || !grantChanges(execution, draft)) return;
    busy = true;
    notice = null;
    render();
    const result = await ctx.api.post('bridge/execution-grants', grantPayload(execution, draft), { timeoutMs: 20000 });
    busy = false;
    if (result.ok) {
      shown = null;
      execution = { ...execution, ...result.data };
      draft = grantState(execution);
      notice = { text: t('grants.saved'), tone: 'ok' };
      onSaved?.(result.data);
    } else {
      notice = { tone: 'alert', text: result.error.kind === 'transport' ? t('set.grant_unconfirmed')
        : t(`execution.grant.${result.error.message}`, { default: result.error.message }) };
    }
    render();
  }

  function toggle(name, label, checked, onChange, { disabled = false, title, indeterminate = false, tag } = {}) {
    const input = h('input', { type: 'checkbox', name, checked, disabled, on: { change: (e) => { onChange(e.target.checked); render(name); } } });
    input.indeterminate = indeterminate;
    return h('label', { class: `grants-toggle${disabled ? ' disabled' : ''}`, title }, input, h('span', null, label),
      tag ? h('span', { class: 'grants-tag' }, tag) : null);
  }

  function render(focusName) {
    if (!execution) return mount(el);
    const all = rows();
    const supported = all.filter((a) => a.supported || draft.actions.has(a.action_type));
    const on = supported.filter((a) => draft.actions.has(a.action_type)).length;
    const changes = grantChanges(execution, draft);
    const match = (label) => !query || label.toLowerCase().includes(query);
    const groups = desktopGrantGroups(execution).map((group) => {
      const actions = group.actions.filter((a) => a.action_type !== 'select_event_option' && a.capability?.qualification !== 'read_only');
      const offered = actions.filter((a) => a.supported || draft.actions.has(a.action_type));
      const shown = (showUnsupported ? actions : offered)
        .map((a) => ({ a, text: desktopGrantText(t, a, ctx.i18n.locale) })).filter(({ text }) => match(text.label));
      const picked = offered.filter((a) => draft.actions.has(a.action_type)).length;
      return { group, offered, shown, picked };
    }).filter(({ offered, shown }) => offered.length || shown.length);
    const hiddenCount = all.length - supported.length;

    mount(el,
      h('div', { class: 'grants-head' },
        h('span', { class: 'grants-summary', role: 'status' }, t('grants.summary', { on, total: supported.length })),
        h('span', { class: 'spacer' }),
        h('input', { type: 'search', class: 'grants-search', name: 'grants-search', placeholder: t('grants.search'), value: query,
          on: { input: (e) => { query = e.target.value.trim().toLowerCase(); render('grants-search'); } } }),
        h('button', { type: 'button', class: 'btn small', name: 'grants-all-on', disabled: busy || !usable(),
          on: { click: () => { setAll(true); if (eventsOffered()) draft.categories = new Set(execution.player_event_categories.map((r) => r.category)); render(); } } }, t('grants.all_on')),
        h('button', { type: 'button', class: 'btn small', name: 'grants-all-off', disabled: busy,
          on: { click: () => { draft.actions.clear(); draft.categories.clear(); draft.irreversible = false; render(); } } }, t('grants.all_off')),
        h('button', { type: 'button', class: 'btn small ghost', name: 'grants-defaults', disabled: busy || (defaultOn && !usable()),
          on: { click: () => { applyDefaults(); render(); } } }, t('grants.defaults'))),
      execution.reason ? h('div', { class: 'gate-note', role: 'note' }, h('span', { class: 'lamp off' }),
        h('span', null, waiting() ? t('grants.waiting_governance')
          : t('grants.blocked', { reason: t(`execution.grant.${execution.reason}`, { default: execution.reason }) }))) : null,
      groups.length ? groups.map(({ group, offered, shown, picked }) => {
        const key = group.department;
        const name = t(group.name_key, { default: group.name || key });
        return h('details', { class: 'grants-group', open: !closed.has(key) || !!query, dataset: { department: key },
          on: { toggle: (e) => { if (!query) { if (e.target.open) closed.delete(key); else closed.add(key); } } } },
        h('summary', null,
          h('span', { class: 'grants-group-name' }, name),
          h('span', { class: 'grants-count' }, t('grants.department_count', { on: picked, total: offered.length })),
          h('span', { class: 'spacer' }),
          h('span', { on: { click: (e) => e.stopPropagation() } },
            toggle(`grants-department-${key}`, t('grants.department_toggle'), picked > 0 && picked === offered.length,
              (value) => setAll(value, offered), { disabled: busy || (!usable() && !picked) || !offered.length,
                indeterminate: picked > 0 && picked < offered.length }))),
        h('div', { class: 'grants-actions' }, shown.map(({ a, text }) => {
          const granted = draft.actions.has(a.action_type);
          return toggle(`execution-action-${a.action_type}`, text.label, granted,
            (value) => { if (value) draft.actions.add(a.action_type); else draft.actions.delete(a.action_type); },
            { disabled: busy || (!granted && !canTurnOn(a)), title: a.supported ? text.help : `${t('grants.unsupported')} · ${text.help}`,
              tag: a.risk_class === 'irreversible_state_change' ? t('grants.irreversible_tag') : null });
        })));
      }) : h('p', { class: 'dim small' }, t('grants.no_match')),
      hiddenCount ? h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { showUnsupported = !showUnsupported; render(); } } },
        `${t('grants.unsupported')} · ${hiddenCount} ${showUnsupported ? '▴' : '▾'}`) : null,
      eventsOffered() || draft.categories.size || execution.player_event_irreversible ? h('div', { class: 'grants-group grants-events' },
        h('div', { class: 'grants-group-name' }, t('grants.events')),
        eventsOffered() ? h('p', { class: 'dim small' }, t('grants.events_hint')) : null,
        h('div', { class: 'grants-actions' }, (execution.player_event_categories || []).map((row) => {
          const granted = draft.categories.has(row.category);
          return toggle(`execution-event-${row.category}`, row.label, granted,
            (value) => { if (value) draft.categories.add(row.category); else draft.categories.delete(row.category); },
            { disabled: busy || (!granted && (!usable() || !eventsOffered())) });
        })),
        execution.player_event_irreversible ? toggle('execution-event-irreversible', t('grants.irreversible'), draft.irreversible,
          (value) => { draft.irreversible = value; },
          { disabled: busy || (!draft.irreversible && (!usable() || !eventsOffered())), title: t('grants.irreversible_hint'), tag: t('grants.irreversible_tag') }) : null,
        execution.player_event_irreversible ? h('p', { class: 'dim small' }, t('grants.irreversible_hint')) : null) : null,
      h('div', { class: `grants-save${changes ? ' dirty' : ''}`, role: 'status' },
        h('span', null, busy ? t('grants.saving') : changes ? t('grants.dirty', { n: changes }) : notice?.tone === 'ok' ? notice.text : t('grants.clean')),
        notice && notice.tone !== 'ok' ? h('span', { class: 'grants-error', role: 'alert' }, notice.text) : null,
        h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn small ghost', name: 'grants-discard', disabled: busy || !changes,
          on: { click: () => { draft = grantState(execution); notice = null; render(); } } }, t('grants.discard')),
        h('button', { type: 'button', class: 'btn primary', name: 'grants-save', disabled: busy || !changes, on: { click: save } }, t('grants.save'))));
    if (focusName) {
      const target = [...el.querySelectorAll('input')].find((node) => node.getAttribute('name') === focusName);
      target?.focus?.();
      if (target?.type === 'search') target.setSelectionRange?.(target.value.length, target.value.length);
    }
  }

  return {
    el,
    dirty: () => !!(execution && draft && grantChanges(execution, draft)),
    // New server state. Unsaved edits survive a refresh of the same session; a different
    // session or empire starts the page from what that one has saved.
    update(next, { online: isOnline = false } = {}) {
      // The same state again changes nothing on screen (the page keeps its geography).
      const signature = JSON.stringify([next, isOnline]);
      if (signature === shown) return;
      shown = signature;
      const same = execution && next && execution.session_id === next.session_id && execution.country_id === next.country_id;
      const keep = same && draft && grantChanges(execution, draft) > 0;
      execution = next;
      online = isOnline;
      if (!next) { draft = null; return render(); }
      if (!keep) draft = grantState(next);
      if (!busy) render();
    },
  };
}
