// Modules: optional OGAS modules (built-in Galaxy Meeting diplomacy and any
// installable archive), their install/enable state, restart requirements, and
// the live services of the local platform.

import { h, mount } from '../core/dom.js';
import { fmtBytes, humanize } from '../core/format.js';
import { waitForJob } from '../core/api.js';
import { consoleEl, stateBox, errorState, staleNote, actionButton, defList, lamp, gateNote } from './ui.js';

export function createModulesPage(ctx) {
  const { t, store, desktop } = ctx;
  const list = consoleEl({ title: t('mod.modules'), cls: 'mod-list' });
  const services = consoleEl({ title: t('mod.services'), cls: 'mod-services' });
  const el = h('div', { class: 'page', id: 'page-modules' }, h('div', { class: 'mod-grid' }, list, services));
  let bundled = null;

  async function loadBundled() {
    if (!desktop || !desktop.modules) { bundled = []; return; }
    const r = await desktop.modules.bundled();
    bundled = r && r.ok ? r.data || [] : [];
    render();
  }

  async function install(moduleId, source) {
    const r = await ctx.api.post('modules', { action: 'install', module_id: moduleId, url: source.url, sha256: source.sha256 }, { timeoutMs: 60000 });
    if (!r.ok) return r;
    const job = r.data && r.data.job;
    const done = job ? await waitForJob(ctx.api, job, { intervalMs: 1200 }) : { ok: true, job: { result: r.data } };
    ctx.data.refresh('modules');
    return done.ok ? { ok: true, data: done.job.result } : { ok: false, error: done.error };
  }

  function moduleCard(m) {
    const name = t(`mod.name.${m.module_id}`, { default: humanize(m.module_id) });
    const installed = !!m.version || m.enabled !== undefined;
    const archives = (bundled || []).filter((b) => b.module_id === m.module_id);
    const gate = ctx.can('platform');
    const state = m.error ? 'error' : m.loaded ? 'ok' : m.enabled === false ? 'off' : installed ? 'caution' : 'off';
    return h('article', { class: 'mod-card' },
      h('header', { class: 'row' }, lamp(state), h('h3', { class: 'grow' }, name),
        h('span', { class: 'badge-s' }, m.loaded ? t('mod.loaded') : installed ? (m.enabled === false ? t('mod.disabled') : t('mod.installed')) : t('mod.builtin_idle'))),
      h('p', { class: 'small dim' }, t(`mod.desc.${m.module_id}`, { default: '' })),
      defList([[t('mod.version'), m.version || '—'], [t('mod.enabled'), m.enabled === undefined ? '—' : m.enabled ? t('common.yes') : t('common.no')], [t('mod.loaded_label'), m.loaded ? t('common.yes') : t('common.no')]]),
      m.error ? h('div', { class: 'notice-line alert' }, m.error) : null,
      m.restart_required ? h('div', { class: 'notice-line' }, t('mod.restart_required'), h('span', { class: 'grow' }),
        actionButton(ctx, { label: t('mod.restart_now'), cls: 'btn small', run: async () => desktop.backend.restart(), classify: () => ({ tier: 'submitted', labelKey: 'mod.restarting' }) })) : null,
      h('div', { class: 'row wrap-row' },
        installed ? actionButton(ctx, {
          label: m.enabled === false ? t('mod.enable') : t('mod.disable'), cls: 'btn small', kind: 'platform',
          run: async () => {
            const current = store.get('modules').data?.modules?.find(item => item.module_id === m.module_id);
            if (!current || current.enabled !== m.enabled) return { ok: false, error: { message: t('mod.state_changed') } };
            const r = await ctx.api.post('modules', { action: current.enabled === false ? 'enable' : 'disable', module_id: current.module_id });
            ctx.data.refresh('modules'); ctx.data.refresh('overview'); return r;
          },
        }) : null,
        archives.map((a) => actionButton(ctx, { label: t('mod.install_bundled', { v: a.version || a.filename }), cls: 'btn small primary', kind: 'platform', run: () => install(m.module_id, a) })),
        desktop && desktop.dialogs ? actionButton(ctx, {
          label: t('mod.install_file'), cls: 'btn small ghost', kind: 'platform',
          run: async () => { const pick = await desktop.dialogs.chooseModuleArchive(t('mod.choose_archive')); if (!pick || !pick.ok) return pick || { ok: false, error: { message: '—' } }; if (!pick.data) return { ok: false, error: { message: t('login.dialog_cancelled') } }; return install(m.module_id, pick.data); },
        }) : null,
        gate.ok ? null : gateNote(gate.reason)),
      archives.length ? h('div', { class: 'tiny dim' }, archives.map((a) => `${a.filename} · ${fmtBytes(a.size)} · sha256 ${String(a.sha256).slice(0, 12)}…`).join(' / ')) : null);
  }

  function render() {
    const slice = store.get('modules');
    const mods = (slice.data && slice.data.modules) || [];
    const st = store.get('status').data || {};
    const sv = st.services || {};
    // Each console carries lamps and action states; rebuilding them on every
    // poll tick restarts their animations. Content signatures gate both, so a
    // slice carrying a fresh timestamp but identical content stays untouched.
    // Sign only what the cards render: payload bookkeeping (timestamps a
    // backend may add per request) must not rebuild anything.
    const gate = ctx.can('platform');
    const listSig = JSON.stringify([ctx.i18n.locale,
      mods.map((m) => [m.module_id, m.version, m.enabled, m.loaded, m.error, m.restart_required]),
      !!slice.data, slice.error?.kind, slice.error?.message, bundled, gate.ok, gate.ok ? null : gate.reason]);
    if (listSig !== sigs.list) {
      sigs.list = listSig;
      if (!slice.data) mount(list.bodyEl, slice.error ? errorState(t, slice.error) : stateBox('loading', t('state.loading')));
      else mount(list.bodyEl, staleNote(t, slice), h('p', { class: 'small dim' }, t('mod.intro')),
        mods.length ? h('div', { class: 'stack' }, mods.map(moduleCard)) : stateBox('empty', null, t('mod.none')));
    }
    const svcSig = JSON.stringify([ctx.i18n.locale, sv, Object.keys(sv).length ? null : 'loading']);
    if (svcSig !== sigs.services) {
      sigs.services = svcSig;
      mount(services.bodyEl,
        h('div', { class: 'stack' }, Object.keys(sv).length ? Object.entries(sv).map(([k, v]) => h('div', { class: 'row' }, lamp(['running'].includes(v) ? 'ok' : v === 'manual' ? 'caution' : 'off'), h('span', { class: 'grow' }, t(`mod.svc.${k}`, { default: humanize(k) })), h('span', { class: 'tiny dim' }, t(`mod.svc_state.${v}`, { default: v })))) : stateBox('loading', t('state.loading'))),
        h('p', { class: 'tiny dim' }, t('mod.packs_note')),
        h('a', { href: '#/settings/appearance', class: 'btn small ghost' }, t('mod.open_packs')));
    }
  }
  const sigs = { list: null, services: null };

  const unsubs = [store.on('modules', render), store.on('status', render), store.on('link', render)];
  render();
  return { el, onShow() { ctx.data.refresh('modules'); if (bundled === null) loadBundled(); render(); }, destroy() { unsubs.forEach((u) => u()); } };
}
