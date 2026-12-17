// Settings › Ministers: how often each minister reviews its department on its own,
// which web search service the ministers may use, and which plugins are switched on.
// Everything is saved with one button per block; nothing changes while you type.

import { h } from '../core/dom.js';
import { CHAT_ROLES } from '../logic/conversation.js';
import { check, field, roleLabel } from './ui.js';

const SEARCH = ['tavily', 'brave', 'exa', 'serper', 'serpapi', 'jina', 'firecrawl', 'bocha', 'searxng', 'custom'];
const NEEDS_ADDRESS = ['searxng', 'custom'];
const WAKE_DEFAULT = { supreme_leader: 12, economy: 3, military: 3, diplomacy: 6 };

export function createMinisterSettings(ctx, { block, rerender, visible }) {
  const { t, api } = ctx;
  let data = null;      // { settings, plugins }
  let error = null;
  let draft = null;     // { months, search, plugins }
  let note = {};        // block → last save result text

  async function load() {
    const [settings, plugins] = await Promise.all([api.get('settings'), api.get('plugins')]);
    error = settings.ok ? (plugins.ok ? null : plugins.error) : settings.error;
    if (!error) {
      data = { settings: settings.data, plugins: plugins.data };
      const search = settings.data.web_search || {};
      draft = {
        months: { ...WAKE_DEFAULT, ...((settings.data.autonomy || {}).wake_months || {}) },
        search: { provider: search.provider || '', base_url: search.base_url || '', api_key: '', custom: JSON.stringify(search.custom || {}, null, 2) },
        plugins: Object.fromEntries(plugins.data.plugins.map((p) => [p.name, p.enabled])),
      };
    }
    if (visible()) rerender();
  }

  async function save(key, patch) {
    const res = await api.post('settings', patch);
    note[key] = res.ok ? t('set.min_saved') : `${t('state.refused')}: ${res.error.message}`;
    await load();
  }

  const saveRow = (key, run) => h('div', { class: 'row' },
    h('button', { type: 'button', class: 'btn primary small', on: { click: run } }, t('set.min_save')),
    h('span', { class: 'tiny dim', role: 'status' }, note[key] || ''));

  function render() {
    if (!data && !error) { load(); return [h('div', { class: 'state loading', role: 'status' }, t('state.loading'))]; }
    if (error) return [h('div', { class: 'state error', role: 'alert' }, error.message)];
    const s = draft.search;
    return [
      block(t('set.wake'), t('set.wake_desc'),
        h('div', { class: 'form-grid' }, CHAT_ROLES.map((role) => field(roleLabel(t, role),
          h('input', { type: 'number', min: 0, max: 120, value: draft.months[role], 'aria-label': roleLabel(t, role),
            on: { input: (e) => { draft.months[role] = Math.max(0, Math.min(120, Number(e.target.value) || 0)); } } }),
          { help: t('set.wake_unit') }))),
        saveRow('wake', () => save('wake', { autonomy: { wake_months: draft.months } }))),
      block(t('set.search'), t('set.search_desc'),
        h('div', { class: 'form-grid' },
          field(t('set.search_provider'), h('select', { 'aria-label': t('set.search_provider'),
            on: { change: (e) => { s.provider = e.target.value; rerender(); } } },
            h('option', { value: '', selected: !s.provider }, t('set.search_none')),
            SEARCH.map((name) => h('option', { value: name, selected: s.provider === name }, t(`set.search.${name}`, { default: name })))) ),
          s.provider && s.provider !== 'searxng' ? field(t('set.search_key'),
            h('input', { type: 'password', autocomplete: 'off', value: s.api_key,
              placeholder: data.settings.web_search?.has_api_key ? t('set.search_key_kept') : '',
              on: { input: (e) => { s.api_key = e.target.value; } } })) : null,
          NEEDS_ADDRESS.includes(s.provider) ? field(t('set.search_address'),
            h('input', { type: 'url', value: s.base_url, on: { input: (e) => { s.base_url = e.target.value; } } })) : null,
          s.provider === 'custom' ? field(t('set.search_custom'),
            h('textarea', { rows: 8, class: 'mono', value: s.custom, on: { input: (e) => { s.custom = e.target.value; } } }),
            { help: t('set.search_custom_help') }) : null),
        saveRow('search', () => {
          const search = s.provider ? { provider: s.provider } : {};
          if (s.base_url && NEEDS_ADDRESS.includes(s.provider)) search.base_url = s.base_url;
          if (s.api_key) search.api_key = s.api_key;
          if (s.provider === 'custom') {
            try { search.custom = JSON.parse(s.custom || '{}'); } catch { note.search = t('set.search_custom_invalid'); rerender(); return; }
          }
          save('search', { web_search: search });
        })),
      block(t('set.plugins'), t('set.plugins_desc'),
        data.plugins.plugins.length ? data.plugins.plugins.map((p) => check(
          `${p.name}${p.version ? ` ${p.version}` : ''}${p.author ? ` · ${p.author}` : ''}`,
          draft.plugins[p.name], (v) => { draft.plugins[p.name] = v; },
          { help: [p.description, p.tools.length ? t('set.plugins_tools', { tools: p.tools.join(', ') }) : null].filter(Boolean).join(' ') }))
          : h('p', { class: 'tiny dim' }, t('set.plugins_none')),
        Object.entries(data.plugins.errors || {}).map(([name, message]) =>
          h('div', { class: 'notice-line alert', role: 'alert' }, `${name}: ${message}`)),
        h('p', { class: 'tiny dim' }, t('set.plugins_where', { path: data.plugins.directories.at(-1) })),
        saveRow('plugins', () => save('plugins', { plugins: draft.plugins }))),
    ];
  }

  return { render, reload: load };
}
