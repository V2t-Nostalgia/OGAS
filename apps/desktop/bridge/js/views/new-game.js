// New game: saved setups first (one click to start again), then the editor for a new
// or changed setup. A setup is an empire plus the game's own galaxy settings; only
// values from the game's catalog are ever sent.

import { h, mount } from '../core/dom.js';
import { optionsFor } from './single-player.js';
import { button, confirmButton, field, notice, searchBox, select, textInput } from './start-ui.js';

const SUMMARY_KEYS = ['galaxy_size', 'galaxy_shape', 'num_empires', 'difficulty'];

export function settingValue(row, values) {
  const spec = row.by_size?.[values.galaxy_size] ?? row;
  return values[row.key] ?? spec.default;
}

// The constraint between two settings that the game enforces (e.g. end game after mid game).
export function setupProblem(settings, values, label) {
  const current = Object.fromEntries(settings.map((r) => [r.key, settingValue(r, values)]));
  for (const row of settings) {
    if (row.after && current[row.key] <= current[row.after]) return `${label(row)} > ${label(settings.find((r) => r.key === row.after))}`;
    if (row.max_key && current[row.key] > current[row.max_key]) return `${label(row)} ≤ ${label(settings.find((r) => r.key === row.max_key))}`;
  }
  return '';
}

export function createNewGame(ctx, { onStart, onEditEmpire, blocker }) {
  const { api, t, i18n } = ctx;
  const lang = i18n.locale.startsWith('zh') ? 'zh-CN' : 'en';
  const local = (v, fallback) => v?.[lang] || v?.en || fallback;
  const el = h('section', { class: 'newgame' });
  let data = null;
  let error = null;
  let loading = false;
  let stale = true;
  let mode = 'list';
  let picked = null; // selected saved config id
  let draft = null;
  let tabIndex = 0;
  let empireQuery = '';
  let message = null;

  async function request(action, body = {}) {
    const response = await api.post('launch/single-player',
      { ...body, action, authorize: action, confirm: true, locale: lang, id: crypto.randomUUID().replaceAll('-', '') },
      { timeoutMs: 70000 });
    return response.ok ? { ok: true, data: response.data } : { ok: false, message: response.error.message };
  }

  async function load() {
    loading = true;
    render();
    const result = await request('setup');
    loading = false;
    stale = false;
    if (result.ok) { data = result.data; error = null; } else error = result.message;
    if (data && picked && !data.configs.some((c) => c.id === picked)) picked = null;
    if (data && !picked && data.configs.length) picked = recent(data.configs)[0].id;
    render();
  }

  const recent = (configs) => [...configs].sort((a, b) => (b.last_used_at || b.updated_at || 0) - (a.last_used_at || a.updated_at || 0));
  const empire = (key) => data?.empires.find((e) => e.key === key) || null;
  const empireName = (key, fallback) => empire(key)?.label || fallback || key;
  const rowLabel = (row) => local(row.label, row.key);
  const available = (needs) => !needs?.length || needs.some((name) => data.dlcs.includes(name));

  function optionText(row, value) {
    if (value === row.off) return t('single.off');
    return local(row.option_labels?.[value], row.year_origin ? value + row.year_origin : String(value));
  }

  function summary(config) {
    return SUMMARY_KEYS.map((key) => {
      const row = data.settings.find((r) => r.key === key);
      if (!row || !available(row.dlc_any)) return null;
      return `${rowLabel(row)} ${optionText(row, settingValue(row, config.values || {}))}`;
    }).filter(Boolean);
  }

  function startBlocker(key) {
    if (data?.running) return t('start.new.running');
    const reason = blocker?.();
    if (reason) return reason;
    const chosen = empire(key);
    if (!chosen) return t('start.new.empire_missing');
    if (chosen.playable === false) return t('start.new.empire_unplayable');
    return '';
  }

  // ------------------------------------------------------------------ saved setups
  function listView() {
    const configs = recent(data.configs);
    const chosen = configs.find((c) => c.id === picked) || null;
    const why = chosen ? startBlocker(chosen.empire) : '';
    return [
      h('h2', null, t('start.new.title')),
      h('p', { class: 'sc-dim' }, t(configs.length ? 'start.new.lead' : 'start.new.lead_first')),
      message ? notice(message.text, message.tone) : null,
      h('div', { class: 'newgame-cards', role: 'listbox', 'aria-label': t('start.new.saved') },
        configs.map((c) => h('button', {
          type: 'button', class: 'newgame-card', role: 'option', 'aria-selected': String(c.id === picked), dataset: { config: c.id },
          on: { click: () => { picked = c.id; message = null; render(); }, dblclick: () => { if (!startBlocker(c.empire)) start(c); } },
        },
        h('span', { class: 'newgame-card-name' }, c.automatic ? t('start.new.last_used') : c.name),
        h('span', { class: 'newgame-card-empire' }, empireName(c.empire, c.empire_label)),
        h('span', { class: 'newgame-card-facts' }, summary(c).map((s) => h('span', null, s))))),
        h('button', { type: 'button', class: 'newgame-card newgame-card-add', name: 'new-config',
          on: { click: () => edit(null) } }, h('span', { class: 'newgame-card-name' }, `+ ${t('start.new.create')}`),
        h('span', { class: 'sc-dim' }, t('start.new.create_hint')))),
      chosen ? h('div', { class: 'start-actions' },
        h('div', { class: 'start-chosen' },
          h('div', null, `${chosen.automatic ? t('start.new.last_used') : chosen.name} · ${empireName(chosen.empire, chosen.empire_label)}`),
          h('div', { class: 'sc-dim' }, why || t('start.new.start_hint'))),
        h('div', { class: 'sc-row' },
          chosen.automatic ? null : confirmButton(t('start.new.delete'), t('start.new.delete_confirm'), () => remove(chosen), { kind: 'quiet', name: 'delete-config' }),
          button(t('start.new.edit'), { name: 'edit-config', on: () => edit(chosen) }),
          button(t('start.new.start'), { kind: 'primary', name: 'start-config', disabled: !!why, on: () => start(chosen) }))) : null,
    ];
  }

  function start(config) {
    onStart({ empire: config.empire, empire_label: empireName(config.empire, config.empire_label),
      values: config.values || {}, randomize: config.randomize || {}, config_id: config.id === 'last' ? undefined : config.id });
  }

  async function remove(config) {
    const result = await request('config_delete', { config_id: config.id });
    if (result.ok) { data.configs = result.data.configs; picked = null; message = { text: t('start.new.deleted', { name: config.name }), tone: 'info' }; }
    else message = { text: result.message, tone: 'error' };
    if (data.configs.length) picked = recent(data.configs)[0].id;
    render();
  }

  // ------------------------------------------------------------------ editor
  function edit(config) {
    const first = data.empires.find((e) => e.custom && e.playable !== false) || data.empires.find((e) => e.playable !== false);
    draft = config
      ? { id: config.automatic ? null : config.id, name: config.automatic ? '' : config.name, empire: config.empire,
        values: { ...config.values }, randomize: { ...config.randomize } }
      : { id: null, name: '', empire: first?.key || '', values: {}, randomize: {} };
    mode = 'edit';
    tabIndex = 0;
    empireQuery = '';
    message = null;
    render();
  }

  const empireList = h('div', { class: 'newgame-empires', role: 'listbox' });
  function renderEmpires() {
    const match = (e) => !empireQuery || `${e.label || ''} ${e.key}`.toLowerCase().includes(empireQuery);
    mount(empireList, [true, false].map((custom) => {
      const rows = data.empires.filter((e) => e.custom === custom && match(e));
      if (!rows.length) return null;
      return h('div', { class: 'newgame-empire-group' }, h('h4', null, t(custom ? 'single.custom' : 'single.preset')),
        rows.map((e) => h('button', {
          type: 'button', class: 'newgame-empire', role: 'option', disabled: e.playable === false,
          'aria-selected': String(e.key === draft.empire), title: e.key, dataset: { empire: e.key },
          on: { click: () => { draft.empire = e.key; renderEmpires(); renderFooter(); } },
        }, h('span', null, e.label || e.key),
        e.playable === false ? h('span', { class: 'term-tag' }, t('single.unplayable')) : null)));
    }));
  }

  function settingControl(row) {
    const enabled = available(row.dlc_any);
    const value = settingValue(row, draft.values);
    const label = (row.selection === 'exclude' ? `${t('single.exclude')} ` : '') + rowLabel(row)
      + (row.checked_label ? ` · ${local(row.checked_label, '')}` : '');
    let control;
    if (row.type === 'boolean') {
      control = h('input', { type: 'checkbox', class: 'sc-check', checked: !!value, disabled: !enabled, name: row.key,
        on: { change: (e) => { draft.values[row.key] = e.target.checked; renderFooter(); } } });
    } else if (row.type === 'set') {
      const chosen = new Set(value || []);
      control = h('div', { class: 'sc-chips' }, optionsFor(row, draft.values.galaxy_size).map((v) => h('button', {
        type: 'button', class: 'sc-chip', 'aria-pressed': String(chosen.has(v)), disabled: !enabled || !available(row.dlc_by_value?.[v]),
        on: { click: (e) => {
          if (chosen.has(v)) chosen.delete(v); else chosen.add(v);
          draft.values[row.key] = [...chosen];
          e.currentTarget.setAttribute('aria-pressed', String(chosen.has(v)));
        } },
      }, optionText(row, v))));
    } else {
      const choices = optionsFor(row, draft.values.galaxy_size);
      control = select(choices.map((v) => {
        const needs = row.dlc_by_value?.[v];
        return { value: String(v), label: optionText(row, v) + (available(needs) ? '' : ` · ${needs.join(' / ')}`), disabled: !available(needs) };
      }), String(value), (raw) => {
        draft.values[row.key] = choices.find((v) => String(v) === raw);
        if (row.key === 'galaxy_size') {
          for (const other of data.settings) if (other.by_size) delete draft.values[other.key];
          renderSettings();
        }
        renderFooter();
      }, { name: row.key, disabled: !enabled });
    }
    const random = row.storage.randomize_key && enabled ? h('label', { class: 'sc-inline' },
      h('input', { type: 'checkbox', class: 'sc-check', checked: !!draft.randomize[row.key],
        on: { change: (e) => { draft.randomize[row.key] = e.target.checked; } } }), t('single.random')) : null;
    return h('div', { class: 'newgame-setting', dataset: { key: row.key } }, field(label, control,
      enabled ? null : `${t('single.requires')} ${row.dlc_any.join(' / ')}`), random);
  }

  const settingsBox = h('div', { class: 'newgame-settings' });
  function renderSettings() {
    const tabs = [...new Map(data.settings.map((r) => [r.tab, local(r.tab_label, String(r.tab))])).entries()];
    const groups = new Map();
    for (const row of data.settings.filter((r) => r.tab === tabs[tabIndex][0])) {
      if (!groups.has(row.category)) groups.set(row.category, { label: local(row.group_label, row.category), rows: [] });
      groups.get(row.category).rows.push(row);
    }
    mount(settingsBox,
      h('div', { class: 'sc-tabs', role: 'tablist' }, tabs.map(([, label], i) => h('button', {
        type: 'button', role: 'tab', 'aria-selected': String(i === tabIndex), class: 'sc-tab',
        on: { click: () => { tabIndex = i; renderSettings(); } },
      }, label))),
      [...groups.values()].map((group) => h('fieldset', { class: 'newgame-group' }, h('legend', null, group.label),
        h('div', { class: 'newgame-grid' }, group.rows.map(settingControl)))));
  }

  const footer = h('div', { class: 'start-actions' });
  function renderFooter() {
    const problem = setupProblem(data.settings.filter((r) => available(r.dlc_any)), draft.values, rowLabel);
    const why = problem || startBlocker(draft.empire);
    const named = draft.name.trim();
    mount(footer,
      h('div', { class: 'start-chosen' },
        h('div', null, `${empireName(draft.empire)} · ${summary(draft).join(' · ')}`),
        h('div', { class: problem ? 'sc-warn' : 'sc-dim' }, why || t('start.new.start_hint'))),
      h('div', { class: 'sc-row' },
        button(t('start.new.cancel'), { kind: 'quiet', name: 'cancel-config', on: () => { mode = 'list'; draft = null; render(); } }),
        button(t('start.new.save'), { name: 'save-config', disabled: !named || !!problem || !draft.empire, title: named ? null : t('start.new.name_needed'),
          on: () => save(false) }),
        button(t(named ? 'start.new.save_start' : 'start.new.start_once'), { kind: 'primary', name: 'start-draft', disabled: !!why,
          on: () => (named ? save(true) : start({ ...draft, id: 'last' })) })));
  }

  async function save(thenStart) {
    const result = await request('config_save', { config: { id: draft.id, name: draft.name.trim(), empire: draft.empire,
      empire_label: empireName(draft.empire), values: draft.values, randomize: draft.randomize } });
    if (!result.ok) { message = { text: result.message, tone: 'error' }; render(); return; }
    data.configs = result.data.configs;
    const stored = data.configs.find((c) => c.name === draft.name.trim());
    picked = stored?.id || null;
    mode = 'list';
    draft = null;
    message = { text: t('start.new.saved_as', { name: stored?.name || '' }), tone: 'info' };
    if (thenStart && stored) start(stored); else render();
  }

  function editView() {
    renderEmpires();
    renderSettings();
    renderFooter();
    return [
      h('h2', null, t(draft.id ? 'start.new.edit_title' : 'start.new.create')),
      message ? notice(message.text, message.tone) : null,
      h('div', { class: 'newgame-editor' },
        h('section', { class: 'newgame-col' },
          h('h3', null, t('single.empire')),
          searchBox(t('start.new.empire_search'), (q) => { empireQuery = q; renderEmpires(); }),
          empireList,
          h('div', { class: 'sc-row' },
            button(t('start.new.design_new'), { kind: 'quiet', name: 'design-new', on: () => onEditEmpire(null) }),
            button(t('start.new.design_edit'), { kind: 'quiet', name: 'design-edit', on: () => onEditEmpire(draft.empire) }))),
        h('section', { class: 'newgame-col newgame-col-wide' },
          h('h3', null, t('start.new.galaxy')),
          field(t('start.new.name'), textInput(draft.name, (v) => { draft.name = v; renderFooter(); },
            { placeholder: t('start.new.name_placeholder'), maxLength: 60, name: 'config-name' }), t('start.new.name_hint')),
          settingsBox)),
      footer,
    ];
  }

  function render() {
    if (loading && !data) return mount(el, h('h2', null, t('start.new.title')), h('p', { class: 'start-wait' }, t('state.loading'), h('span', { class: 'term-cursor' })));
    if (error && !data) return mount(el, h('h2', null, t('start.new.title')), notice(error, 'error', button(t('login.rescan'), { on: load })));
    if (!data) return mount(el);
    return mount(el, mode === 'edit' && draft ? editView() : listView());
  }

  return {
    el,
    // Re-read the game's lists when the pane is shown again after something changed them.
    refresh() { if (stale && !loading) load(); else if (mode === 'list') render(); },
    invalidate() { stale = true; },
  };
}
