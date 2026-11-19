// Settings: one place for the player's everyday controls (appearance, startup,
// sound, notifications, overlay, performance, language), empire governance and AI
// models, the game session, diplomacy transport, and Advanced › Developer Mode.

import { h, mount } from '../core/dom.js';
import { fmtNumber, fmtAgo, fmtBytes } from '../core/format.js';
import { waitForJob } from '../core/api.js';
import { effectiveQuality } from '../logic/prefs.js';
import { CHAT_ROLES } from '../logic/conversation.js';
import { consoleEl, stateBox, errorState, actionButton, field, check, seg, defList, jsonBlock, roleLabel, provenance, gateNote, lamp } from './ui.js';
import { setupErrorText } from './command.js';
import { celestialIcon, icon } from './icons.js';

const SECTIONS = [
  ['bridge', ['appearance', 'startup', 'sound', 'notifications', 'overlay', 'performance', 'language']],
  ['empire', ['empires', 'session', 'diplomacy']],
  ['system', ['advanced', 'developer']],
];
const PROVIDERS = ['chat_completions_compatible', 'anthropic_messages_compatible', 'responses_compatible'];
const EFFORTS = ['minimal', 'low', 'medium', 'high'];

export function createSettingsPage(ctx) {
  const { t, store, prefs, desktop } = ctx;
  const countryId = ctx.identity.country_id;
  let section = 'appearance';
  const nav = consoleEl({ title: t('nav.settings'), cls: 'set-nav' });
  const content = consoleEl({ title: t('set.appearance'), cls: 'set-content' });
  const el = h('div', { class: 'page', id: 'page-settings' }, h('div', { class: 'set-grid' }, nav, content));
  const swatchCache = new Map();
  let empireEdit = null;   // selected empire id for configuration
  let configState = {};    // country → {data, error, draft}

  function renderNav() {
    const dev = prefs.get().developer.enabled;
    mount(nav.bodyEl, SECTIONS.map(([grp, items]) => [
      h('div', { class: 'grp label' }, t(`set.grp.${grp}`)),
      items.filter((s) => s !== 'developer' || dev).map((s) => h('a', { href: `#/settings/${s}`, 'aria-current': s === section ? 'page' : 'false' }, t(`set.${s}`))),
    ]));
  }

  function render() {
    renderNav();
    content.querySelector('.console-head h2').textContent = t(`set.${section}`);
    const fn = { appearance, startup, sound, notifications, overlay, performance, language, empires, session, diplomacy, advanced, developer }[section] || appearance;
    mount(content.bodyEl, h('div', { class: 'set-section' }, fn()));
  }
  const block = (title, desc, ...body) => h('section', { class: 'set-block' }, title ? h('h3', null, title) : null, desc ? h('p', null, desc) : null, ...body);
  const savePref = async (patch) => { const r = await prefs.set(patch); if (!r.ok) ctx.flash(r.error.message); render(); };

  // ------------------------------------------------------------ appearance
  function swatch(pack) {
    const sw = h('div', { class: 'sw', 'aria-hidden': 'true' });
    const paint = (theme) => {
      const p = theme.palette; const b = theme.atmosphere.body; const L = theme.light;
      sw.style.background = `radial-gradient(120% 140% at ${b ? Math.round(b.x * 100) : 50}% ${b ? Math.round(b.y * 100) : 50}%, ${b && b.type === 'star' ? b.halo : L.color}55, transparent 60%), linear-gradient(160deg, ${p.void_2}, ${p.void})`;
      sw.replaceChildren(
        b ? h('span', { class: `body ${b.type}`, style: { left: `${Math.max(4, Math.min(86, b.x * 100))}%`, top: `${Math.max(6, Math.min(70, b.y * 100))}%`, background: b.type === 'star' ? b.color : '#000', boxShadow: b.type === 'star' ? `0 0 24px 8px ${b.halo}` : `0 0 0 3px ${b.lensing}, 0 0 22px 6px ${b.disk}` } }) : null,
        h('span', { class: 'glass', style: { borderColor: p.edge, background: p.hull, boxShadow: `inset 0 1px 0 ${L.color}` } }),
        h('span', { class: 'ink', style: { color: p.ink } }, h('i', { style: { background: p.signal } }), h('i', { style: { background: p.ok } }), h('i', { style: { background: p.alert } })));
    };
    const cached = swatchCache.get(`${pack.id}:${pack.version}`);
    if (cached) paint(cached);
    else if (pack.valid) ctx.packs.loadTheme(pack).then((r) => { if (r.ok) { swatchCache.set(`${pack.id}:${pack.version}`, r.content); paint(r.content); } });
    return sw;
  }

  function packCard(pack, kind) {
    const isTheme = kind === 'theme';
    const current = isTheme ? (ctx.themeEngine.current && ctx.themeEngine.current.pack.id) : null;
    const def = isTheme ? prefs.get().theme.default : prefs.get().cinematic.id;
    const card = h('article', { class: 'pack-card', 'aria-current': String(isTheme ? pack.id === current : pack.id === def) },
      isTheme ? swatch(pack) : h('div', { class: 'sw cine', 'aria-hidden': 'true' }, h('span', null, '>_')),
      h('div', { class: 'meta' },
        h('div', { class: 'row' }, h('span', { class: 'nm grow' }, pack.name || pack.id), h('span', { class: `badge-s${pack.source === 'user' ? ' on' : ''}` }, pack.source === 'user' ? t('packs.community') : t('packs.official'))),
        h('div', { class: 'ds' }, pack.description || ''),
        h('div', { class: 'tiny dim mono' }, `${pack.id} · ${pack.version || '—'}${pack.author ? ` · ${pack.author}` : ''}`),
        pack.valid ? null : h('div', { class: 'tiny refused' }, t('packs.invalid', { problems: (pack.problems || []).join(', ') }))),
      h('div', { class: 'acts' },
        isTheme ? h('button', { type: 'button', class: 'btn small', disabled: !pack.valid || pack.id === current, on: { click: async () => { const r = await ctx.applyThemeById(pack.id); if (!r.ok) ctx.flash(r.error.message); ctx.sound.play('confirm'); render(); } } }, pack.id === current ? t('packs.active') : t('packs.apply')) : null,
        h('button', { type: 'button', class: 'btn small ghost', disabled: !pack.valid || pack.id === def, on: { click: async () => { if (isTheme) { await ctx.applyThemeById(pack.id); await savePref({ theme: { default: pack.id } }); } else await savePref({ cinematic: { id: pack.id } }); ctx.sound.play('confirm'); } } }, pack.id === def ? t('packs.is_default') : t('packs.make_default')),
        pack.source === 'user' ? actionButton(ctx, { label: t('common.remove'), confirmLabel: t('common.sure'), cls: 'btn small danger', run: async () => { const r = await ctx.packs.remove(kind, pack.id); await ctx.packs.list(); store.set('packs', ctx.packs.current); if (r.ok && isTheme && pack.id === current) await ctx.applyThemeById(prefs.get().theme.default); setTimeout(render, 600); return r; } }) : null));
    return card;
  }

  function installRow(kind) {
    const can = ctx.packs.canInstall;
    return h('div', { class: 'row wrap-row' },
      actionButton(ctx, {
        label: t(kind === 'theme' ? 'packs.install_theme' : 'packs.install_cinematic'), cls: 'btn', disabled: can ? null : t('packs.install_unavailable'),
        run: async () => { const r = await ctx.packs.install(kind); if (r && r.ok && !r.data) return { ok: false, error: { message: t('login.dialog_cancelled') } }; await ctx.packs.list(); store.set('packs', ctx.packs.current); setTimeout(render, 600); return r; },
        classify: () => ({ tier: 'verified', labelKey: 'packs.installed' }),
      }),
      h('span', { class: 'tiny dim' }, t('packs.install_hint')));
  }

  function appearance() {
    const themes = ctx.packs.current.themes || [];
    return [
      block(t('set.themes'), t('set.themes_desc'), h('div', { class: 'pack-cards' }, themes.map((p) => packCard(p, 'theme'))), installRow('theme'),
        ctx.packs.current.error ? h('div', { class: 'notice-line' }, ctx.packs.current.error) : null,
        h('p', { class: 'tiny dim' }, t('set.themes_docs'))),
    ];
  }

  function startup() {
    const p = prefs.get();
    return [
      block(t('set.startup_seq'), t('set.startup_desc'),
        check(t('set.skip_cinematic'), p.cinematic.skip, (v) => savePref({ cinematic: { skip: v } }), { help: t('set.skip_help') })),
      block(t('set.cinematics'), t('set.cinematics_desc'), h('div', { class: 'pack-cards' }, (ctx.packs.current.cinematics || []).map((pk) => packCard(pk, 'cinematic'))), installRow('cinematic')),
    ];
  }

  // ------------------------------------------------------------ sound & notifications
  function slider(label, value, onChange) {
    const out = h('span', { class: 'num tiny dim' }, `${Math.round(value * 100)}%`);
    return field(label, h('div', { class: 'row' }, h('input', { type: 'range', min: 0, max: 100, value: Math.round(value * 100), on: { input: (e) => { out.textContent = `${e.target.value}%`; }, change: (e) => onChange(Number(e.target.value) / 100) } }), out));
  }
  function sound() {
    const s = prefs.get().sound;
    return [block(t('set.sound'), t('set.sound_desc'),
      check(t('set.mute'), s.muted, (v) => savePref({ sound: { muted: v } })),
      h('div', { class: 'form-grid' },
        slider(t('set.vol_master'), s.master, (v) => savePref({ sound: { master: v } })),
        slider(t('set.vol_ui'), s.ui, (v) => savePref({ sound: { ui: v } })),
        slider(t('set.vol_ambience'), s.ambience, (v) => savePref({ sound: { ambience: v } }))),
      h('div', { class: 'row' }, h('button', { type: 'button', class: 'btn small', on: { click: () => { ctx.sound.unlock(); ctx.sound.play('confirm'); } } }, t('set.test_sound')), h('span', { class: 'tiny dim' }, ctx.sound.running ? '' : t('set.sound_locked'))))];
  }
  function notifications() {
    const n = prefs.get().notifications;
    const secs = (k) => field(t(`set.dur_${k}`), h('div', { class: 'row' }, h('input', { type: 'number', min: 2, max: 60, value: Math.round(n.durations[k] / 1000), on: { change: (e) => savePref({ notifications: { durations: { [k]: Number(e.target.value) * 1000 } } }) } }), h('span', { class: 'tiny dim' }, t('set.seconds'))));
    return [block(t('set.notifications'), t('set.notifications_desc'),
      check(t('set.toasts'), n.toasts, (v) => savePref({ notifications: { toasts: v } })),
      field(t('set.min_severity'), seg(['info', 'notice', 'warning', 'critical'].map((s) => [s, t(`sev.${s}`)]), n.minSeverity, (v) => savePref({ notifications: { minSeverity: v } }))),
      h('div', { class: 'form-grid' }, secs('info'), secs('notice'), secs('warning')),
      h('p', { class: 'tiny dim' }, t('set.toast_truth')))];
  }

  // ------------------------------------------------------------ overlay
  let overlayState = null;
  async function loadOverlay() {
    if (!desktop || !desktop.overlay) return;
    const r = await desktop.overlay.state();
    overlayState = r && r.ok ? r.data : { error: r && r.error };
    if (section === 'overlay') render();
  }
  function overlay() {
    if (!desktop || !desktop.overlay) return [stateBox('unavailable', t('state.unavailable'), t('set.overlay_unavailable'))];
    if (!overlayState) { loadOverlay(); return [stateBox('loading', t('state.loading'))]; }
    if (overlayState.error) return [errorState(t, overlayState.error)];
    const o = overlayState;
    const apply = async (patch) => { const r = await desktop.overlay.configure(patch); if (r && r.ok) overlayState = r.data; else ctx.flash((r && r.error && r.error.message) || 'overlay'); render(); };
    const hk = h('input', { type: 'text', value: o.hotkey || '', readOnly: true, 'aria-label': t('set.hotkey'), placeholder: t('set.hotkey_ph'),
      on: { keydown: (e) => { e.preventDefault(); const acc = accelerator(e); if (acc) { hk.value = acc; apply({ hotkey: acc }); } } } });
    return [block(t('set.overlay'), t('set.overlay_desc'),
      check(t('set.overlay_enabled'), o.enabled, (v) => apply({ enabled: v })),
      h('div', { class: 'form-grid' },
        field(t('set.hotkey'), hk, { help: o.hotkeyRegistered === false && o.enabled ? t('set.hotkey_failed') : t('set.hotkey_help') }),
        field(t('set.corner'), seg(['top-left', 'top-right', 'bottom-left', 'bottom-right'].map((c) => [c, t(`set.corner.${c}`)]), o.corner, (v) => apply({ corner: v })))),
      check(t('set.beacon_hidden'), o.beaconHidden, (v) => apply({ beaconHidden: v }), { help: t('set.beacon_hidden_help') }),
      h('div', { class: 'row wrap-row' }, h('button', { type: 'button', class: 'btn small', disabled: !o.enabled, on: { click: async () => { await desktop.overlay.toggle(); loadOverlay(); } } }, t('set.overlay_toggle')),
        h('span', { class: 'tiny dim' }, o.expanded ? t('set.overlay_open') : t('set.overlay_closed'))))];
  }

  // ------------------------------------------------------------ performance & language
  function performance() {
    const q = prefs.get().quality;
    const eff = effectiveQuality(prefs.get(), { dpr: window.devicePixelRatio || 1, width: innerWidth, height: innerHeight, cores: navigator.hardwareConcurrency || 4 });
    return [block(t('set.performance'), t('set.performance_desc'),
      field(t('set.quality'), seg(['auto', 'high', 'medium', 'low'].map((v) => [v, t(`set.q.${v}`)]), q.level, (v) => savePref({ quality: { level: v } })), { help: t('set.quality_effective', { q: t(`set.q.${eff}`) }) }),
      check(t('set.animated_bg'), q.animatedBackground, (v) => savePref({ quality: { animatedBackground: v } }), { help: t('set.animated_bg_help') }),
      field(t('set.reduced_motion'), seg(['system', 'on', 'off'].map((v) => [v, t(`set.rm.${v}`)]), q.reducedMotion, (v) => savePref({ quality: { reducedMotion: v } }))),
      h('p', { class: 'tiny dim' }, t('set.performance_truth')))];
  }
  function language() {
    const cur = prefs.get().locale;
    const opts = [['auto', t('set.lang_auto')], ...ctx.locales.map((l) => [l.id, l.name])];
    return [block(t('set.language'), t('set.language_desc'),
      h('div', { class: 'col' }, opts.map(([id, name]) => h('label', { class: 'check' }, h('input', { type: 'radio', name: 'locale', checked: cur === id, on: { change: () => ctx.setLocale(id) } }), h('span', null, name)))),
      h('p', { class: 'tiny dim' }, t('set.language_note')))];
  }

  // ------------------------------------------------------------ empires & AI
  function selectionData() { return store.get('selection').data; }
  function countries() { const st = store.get('status').data; return (st && st.available_countries) || []; }

  function empires() {
    const sel = selectionData();
    const ov = store.get('overview').data;
    const gate = ctx.can('platform');
    if (!sel) return [store.get('selection').error ? errorState(t, store.get('selection').error) : stateBox('loading', t('state.loading'))];
    const aiPick = new Set((sel.ai_country_ids || []).map(Number));
    const delegated = !!(sel.manage_player && Number(sel.player_country_id) === Number(countryId));
    const choices = countries().filter((c) => c.ai_selectable);
    const draftSel = { manage: delegated, ai: new Set(aiPick) };
    const saveSel = actionButton(ctx, {
      label: t('set.save_selection'), cls: 'btn primary', kind: 'platform',
      run: async () => {
        const r = await ctx.api.post('empire_selection', { manage_player: draftSel.manage, player_country_id: countryId, ai_country_ids: [...draftSel.ai] });
        if (r.ok) { for (const k of ['selection', 'overview', 'health', 'status']) ctx.data.refresh(k); setTimeout(render, 900); }
        return r;
      },
    });
    const managed = [countryId, ...[...aiPick].filter((id) => id !== countryId)];
    if (empireEdit === null || !managed.includes(empireEdit)) empireEdit = countryId;
    return [
      block(t('set.governance'), t('set.governance_desc'),
        check(t('set.delegate'), delegated, (v) => { draftSel.manage = v; }, { help: t('set.delegate_help') }),
        h('div', { class: 'label' }, t('set.ai_empires', { n: sel.max_ai_empires ?? choices.length })),
        choices.length ? h('div', { class: 'recip' }, choices.map((c) => check(c.name || `#${c.country_id}`, aiPick.has(Number(c.country_id)), (v) => { if (v) draftSel.ai.add(Number(c.country_id)); else draftSel.ai.delete(Number(c.country_id)); }))) : h('div', { class: 'tiny dim' }, t('set.no_ai_choices')),
        h('p', { class: 'tiny dim' }, t('set.privacy_note')),
        saveSel, gate.ok ? null : gateNote(gate.reason),
        ov && ov.diplomacy ? h('div', { class: 'tiny dim' }, ov.diplomacy.available ? t('set.diplomacy_on', { n: ov.diplomacy.counterparts }) : (ov.diplomacy.reason || '')) : null),
      block(t('set.models'), t('set.models_desc'),
        h('div', { class: 'row wrap-row' }, h('span', { class: 'label' }, t('set.configure_empire')),
          h('select', { on: { change: (e) => { empireEdit = Number(e.target.value); render(); } } }, managed.map((id) => {
            const c = countries().find((x) => Number(x.country_id) === Number(id));
            return h('option', { value: id, selected: id === empireEdit }, `${c ? c.name : `#${id}`}${id === countryId ? ` · ${t('set.your_empire')}` : ''}`);
          }))),
        empireConfig(empireEdit)),
    ];
  }

  async function loadConfig(id) {
    const st = configState[id] = { ...(configState[id] || {}), loading: true };
    const [c, hl] = await Promise.all([ctx.api.get(`empires/${id}/config`), ctx.api.get(`empires/${id}/health`)]);
    configState[id] = { ...st, loading: false, data: c.ok ? c.data : null, error: c.ok ? null : c.error, health: hl.ok ? hl.data : null, draft: c.ok ? structuredClone(c.data) : null, keys: {} };
    if (section === 'empires') render();
  }

  function empireConfig(id) {
    const cs = configState[id];
    if (!cs) { loadConfig(id); return stateBox('loading', t('state.loading')); }
    if (cs.loading && !cs.data) return stateBox('loading', t('state.loading'));
    if (!cs.data) return errorState(t, cs.error, t('set.config_unavailable'));
    const d = cs.draft;
    d.roles = d.roles || {};
    const health = cs.health || {};
    const errs = (health.config_setup_errors || []);
    const roleCard = (role) => {
      const r = d.roles[role] = d.roles[role] || {};
      const m = r.model = r.model || {};
      const hr = (health.roles || {})[role] || {};
      return h('article', { class: 'role-card' },
        h('header', null, lamp(hr.configured ? 'ok' : 'off'), h('h4', null, roleLabel(t, role)), h('span', { class: 'tiny dim' }, hr.configured ? t('set.configured') : t('set.not_configured'))),
        h('div', { class: 'form-grid' },
          field(t('set.provider'), h('select', { on: { change: (e) => { m.provider = e.target.value; } } }, PROVIDERS.map((p) => h('option', { value: p, selected: (m.provider || PROVIDERS[0]) === p }, t(`set.provider.${p}`))))),
          field(t('set.base_url'), h('input', { type: 'text', value: m.base_url || '', placeholder: 'https://…', on: { input: (e) => { m.base_url = e.target.value.trim(); } } })),
          field(t('set.model'), h('input', { type: 'text', value: m.model || '', placeholder: t('set.model_ph'), on: { input: (e) => { m.model = e.target.value.trim(); } } })),
          field(t('set.api_key'), h('input', { type: 'password', autocomplete: 'off', placeholder: m.has_api_key ? t('set.key_stored') : t('set.key_none'), on: { input: (e) => { cs.keys[role] = e.target.value; } } }), { help: t('set.key_help') }),
          field(t('set.effort'), h('select', { on: { change: (e) => { r.reasoning_effort = e.target.value; } } }, EFFORTS.map((x) => h('option', { value: x, selected: (r.reasoning_effort || 'low') === x }, t(`set.effort.${x}`)))))),
        field(role === 'diplomacy' ? t('set.prompt_diplomacy') : t('set.prompt'), h('textarea', { rows: 3, value: r.system_prompt || '', on: { input: (e) => { r.system_prompt = e.target.value; } } })));
    };
    const save = actionButton(ctx, {
      label: t('set.save_config'), cls: 'btn primary', kind: 'platform',
      run: async () => {
        const roles = {};
        for (const role of CHAT_ROLES) {
          const r = d.roles[role]; if (!r) continue;
          const model = { ...(r.model || {}) }; delete model.has_api_key;
          if (cs.keys[role]) model.api_key = cs.keys[role];
          roles[role] = { ...r, model };
        }
        const body = { roles, leader_review_interval_years: Number(d.leader_review_interval_years || 4), execution_authorized: !!d.execution_authorized, allowed_actions: d.allowed_actions || [] };
        const r = await ctx.api.post(`empires/${id}/config`, body);
        if (r.ok) { delete configState[id]; for (const k of ['health', 'overview', 'plans', 'config']) ctx.data.refresh(k); setTimeout(render, 900); }
        return r;
      },
    });
    const useDefaults = h('button', { type: 'button', class: 'btn small ghost', on: { click: () => applyDesktopDefaults(id) } }, t('set.apply_defaults'));
    return h('div', { class: 'stack' },
      id !== countryId ? h('div', { class: 'notice-line info' }, t('set.other_empire_note')) : null,
      errs.length ? h('ul', { class: 'tiny' }, errs.map((e) => h('li', null, setupErrorText(t, e)))) : null,
      h('div', { class: 'role-cards' }, CHAT_ROLES.map(roleCard)),
      h('p', { class: 'tiny dim' }, t('set.advisers_scope')),
      h('div', { class: 'form-grid' },
        field(t('set.leader_interval'), h('input', { type: 'number', min: 3, max: 5, value: d.leader_review_interval_years ?? 4, on: { change: (e) => { d.leader_review_interval_years = Number(e.target.value); } } }), { help: t('set.leader_interval_help') }),
      ),
      block(t('set.execution'), t('set.execution_desc'),
        check(t('set.execution_authorized'), !!d.execution_authorized, (v) => { d.execution_authorized = v; }, { help: t('set.execution_help') }),
        field(t('set.allowed_actions'), h('input', { type: 'text', value: (d.allowed_actions || []).join(', '), placeholder: t('set.allowed_ph'), on: { input: (e) => { d.allowed_actions = e.target.value.split(',').map((x) => x.trim()).filter(Boolean); } } }), { help: t('set.allowed_help') })),
      h('div', { class: 'row wrap-row' }, save, useDefaults));
  }

  async function applyDesktopDefaults(id) {
    const s = await desktop.settings.get();
    if (!s || !s.ok) { ctx.flash(t('set.defaults_unavailable')); return; }
    const m = s.data.model || {};
    if (!m.base_url || !m.model) { ctx.flash(t('set.defaults_empty')); section = 'session'; render(); return; }
    const cs = configState[id];
    for (const role of CHAT_ROLES) {
      const r = cs.draft.roles[role] = cs.draft.roles[role] || {};
      r.model = { ...(r.model || {}), provider: m.provider || PROVIDERS[0], base_url: m.base_url, model: m.model };
    }
    if (s.data.hasModelApiKey) {
      const r = await desktop.backend.request({ path: `/api/platform/empires/${id}/config`, method: 'POST', body: { roles: Object.fromEntries(CHAT_ROLES.map((role) => [role, { model: cs.draft.roles[role].model }])) }, savedKeyRoles: [...CHAT_ROLES] });
      if (!r || !r.ok) ctx.flash((r && r.error && r.error.message) || 'config'); else { delete configState[id]; ctx.data.refresh('health'); }
    }
    render();
  }

  // ------------------------------------------------------------ session
  let desktopSettings = null;
  function session() {
    const id = (store.get('identity').data || {}).identity || ctx.identity;
    const st = store.get('status').data || {};
    const backend = store.get('backend') || {};
    if (!desktopSettings && desktop && desktop.settings) desktop.settings.get().then((r) => { desktopSettings = r && r.ok ? r.data : { error: r && r.error }; if (section === 'session') render(); });
    let backendSettings = null;
    const autonomy = actionButton(ctx, {
      label: t('set.autonomy_toggle'), cls: 'btn', kind: 'platform',
      run: async () => { const cur = await ctx.api.get('settings'); const on = !(cur.ok && cur.data.autonomy_enabled); const r = await ctx.api.post('settings', { autonomy_enabled: on }); if (r.ok) { ctx.data.refresh('overview'); backendSettings = r.data; } return r; },
      classify: (d) => ({ tier: 'recorded', labelKey: d && d.autonomy_enabled ? 'set.autonomy_now_on' : 'set.autonomy_now_off' }),
    });
    const job = (path, labelKey) => actionButton(ctx, {
      label: t(labelKey), cls: 'btn', kind: 'platform',
      run: async () => { const r = await ctx.api.post(path, {}, { timeoutMs: 60000 }); if (!r.ok) return r; const j = r.data && r.data.job; if (!j) return r; const done = await waitForJob(ctx.api, j, { intervalMs: 1200 }); return done.ok ? { ok: true, data: done.job.result } : { ok: false, error: done.error || { message: t('login.job.failed') } }; },
      classify: () => ({ tier: 'recorded', labelKey: 'state.done' }),
    });
    const ds = desktopSettings && !desktopSettings.error ? desktopSettings : null;
    const model = (ds && ds.model) || {};
    let key = '';
    return [
      block(t('set.identity'), null, defList([
        [t('set.empire'), `${id.name || '—'} #${id.country_id}`], [t('set.save'), id.save_path], [t('set.campaign'), id.campaign_dir],
        [t('set.follow_latest'), id.follow_latest ? t('common.yes') : t('common.no')], [t('set.confirmed'), id.confirmed_at ? fmtAgo(id.confirmed_at, Date.now(), t) : '—'],
        [t('set.native'), st.session?.reason === 'Current native authority unavailable' ? t('platform.native_authority_unavailable') : st.session?.reason || '—']]),
        h('div', { class: 'row wrap-row' }, h('button', { type: 'button', class: 'btn', on: { click: () => ctx.returnToLogin() } }, t('set.switch_identity')))),
      block(t('set.governance_runtime'), t('set.autonomy_desc'), h('div', { class: 'row wrap-row' }, autonomy, job('reload', 'set.reload'), job('connect', 'set.connect')),
        h('p', { class: 'tiny dim' }, t('set.connect_note'))),
      block(t('set.desktop_defaults'), t('set.desktop_defaults_desc'),
        ds ? h('div', { class: 'form-grid' },
          field(t('set.provider'), h('select', { on: { change: (e) => { model.provider = e.target.value; } } }, PROVIDERS.map((p) => h('option', { value: p, selected: (model.provider || PROVIDERS[0]) === p }, t(`set.provider.${p}`))))),
          field(t('set.base_url'), h('input', { type: 'text', value: model.base_url || '', on: { input: (e) => { model.base_url = e.target.value.trim(); } } })),
          field(t('set.model'), h('input', { type: 'text', value: model.model || '', on: { input: (e) => { model.model = e.target.value.trim(); } } })),
          field(t('set.api_key'), h('input', { type: 'password', autocomplete: 'off', placeholder: ds.hasModelApiKey ? t('set.key_stored') : t('set.key_none'), on: { input: (e) => { key = e.target.value; } } }), { help: t('set.key_local_help') })) : stateBox('loading', t('state.loading')),
        ds ? actionButton(ctx, { label: t('common.save'), cls: 'btn', run: async () => { const r = await desktop.settings.set({ model, ...(key ? { modelApiKey: key } : {}) }); if (r && r.ok) { desktopSettings = null; setTimeout(render, 700); } return r; } }) : null),
      block(t('set.backend'), null, defList([[t('set.backend_phase'), t(`login.phase.${backend.phase || 'unknown'}`, { default: backend.phase || '—' })], [t('set.version'), st.version || '—'], [t('set.scheduler'), st.services ? t(`set.scheduler.${st.services.scheduler}`, { default: st.services.scheduler }) : '—']]),
        actionButton(ctx, { label: t('set.restart_backend'), confirmLabel: t('common.sure'), cls: 'btn small danger', run: async () => desktop.backend.restart() })),
    ];
  }

  // ------------------------------------------------------------ diplomacy transport
  let backendCfg = null;
  function diplomacy() {
    if (!backendCfg) { ctx.api.get('settings').then((r) => { backendCfg = r.ok ? r.data : { error: r.error }; if (section === 'diplomacy') render(); }); return [stateBox('loading', t('state.loading'))]; }
    if (backendCfg.error) return [errorState(t, backendCfg.error)];
    const dip = { transport_mode: 'local', ...(backendCfg.diplomacy || {}) };
    let token = '';
    return [block(t('set.dip_transport'), t('set.dip_transport_desc'),
      field(t('set.transport'), seg([['local', t('set.transport.local')], ['matrix_http', t('set.transport.matrix_http')]], dip.transport_mode, (v) => { dip.transport_mode = v; backendCfg.diplomacy = dip; render(); })),
      dip.transport_mode === 'matrix_http' ? h('div', { class: 'form-grid' },
        field(t('set.matrix_homeserver'), h('input', { type: 'text', value: dip.matrix_homeserver || '', placeholder: 'https://matrix.example.org', on: { input: (e) => { dip.matrix_homeserver = e.target.value.trim(); } } })),
        field(t('set.matrix_user'), h('input', { type: 'text', value: dip.matrix_user_id || '', placeholder: '@ogas:example.org', on: { input: (e) => { dip.matrix_user_id = e.target.value.trim(); } } })),
        field(t('set.matrix_token'), h('input', { type: 'password', autocomplete: 'off', placeholder: t('set.key_write_only'), on: { input: (e) => { token = e.target.value; } } }))) : null,
      h('p', { class: 'tiny dim' }, t('set.matrix_note')),
      actionButton(ctx, { label: t('common.save'), cls: 'btn primary', kind: 'platform', run: async () => { const body = { ...dip }; if (token) body.matrix_access_token = token; const r = await ctx.api.post('settings', { diplomacy: body }); if (r.ok) backendCfg = null; return r; } })),
    block(t('set.astrbot'), t('set.astrbot_desc'))];
  }

  // ------------------------------------------------------------ advanced & developer
  function advanced() {
    const on = prefs.get().developer.enabled;
    return [block(t('set.developer_mode'), t('set.developer_desc'),
      check(t('set.developer_toggle'), on, async (v) => { await savePref({ developer: { enabled: v } }); }),
      on ? h('a', { href: '#/settings/developer', class: 'btn small' }, t('set.open_developer')) : null)];
  }

  let devOut = null;
  function developer() {
    if (!prefs.get().developer.enabled) return [stateBox('unavailable', null, t('set.developer_off'))];
    const show = (title, data) => { devOut = { title, data }; render(); };
    let query = '';
    return [
      h('div', { class: 'dev-banner' }, t('set.dev_banner')),
      block(t('dev.tools'), null, h('div', { class: 'row wrap-row' },
        h('button', { type: 'button', class: 'btn small', on: { click: async () => { const r = await ctx.api.get('capabilities'); show(t('dev.capabilities'), r.ok ? r.data : r.error); } } }, t('dev.capabilities')),
        h('button', { type: 'button', class: 'btn small', on: { click: async () => { const r = await ctx.api.get(`execution?country_id=${countryId}`); show(t('dev.ledger'), r.ok ? r.data : r.error); } } }, t('dev.ledger')),
        h('button', { type: 'button', class: 'btn small', on: { click: async () => show(t('dev.logs'), desktop && desktop.backend ? await desktop.backend.logs() : []) } }, t('dev.logs')),
        h('button', { type: 'button', class: 'btn small', on: { click: () => show(t('dev.responses'), ctx.api.lastResponses().slice(0, 40)) } }, t('dev.responses')),
        h('button', { type: 'button', class: 'btn small', on: { click: () => show(t('dev.missing_keys'), ctx.i18n.missing()) } }, t('dev.missing_keys')))),
      block(t('dev.rules'), t('dev.rules_desc'), h('div', { class: 'row' }, h('input', { type: 'text', placeholder: t('dev.rules_ph'), on: { input: (e) => { query = e.target.value; } } }),
        actionButton(ctx, { label: t('dev.run_query'), cls: 'btn small', run: async () => { const r = await ctx.api.post('rules/query', { query, limit: 20, background: true }, { timeoutMs: 60000 }); if (!r.ok) return r; const j = r.data && r.data.job; const done = j ? await waitForJob(ctx.api, j, { intervalMs: 1500 }) : { ok: true, job: { result: r.data } }; show(t('dev.rules'), done.ok ? done.job.result : done.error); return done.ok ? { ok: true, data: undefined } : { ok: false, error: done.error }; }, detail: false }))),
      devOut ? block(devOut.title, null, jsonBlock(devOut.data)) : null,
    ];
  }

  const unsubs = [store.on('packs', () => { if (['appearance', 'startup'].includes(section)) render(); }), store.on('selection', () => { if (section === 'empires') render(); })];
  if (desktop && desktop.overlay && desktop.overlay.onState) desktop.overlay.onState((s) => { overlayState = s; if (section === 'overlay') render(); });
  render();

  return {
    el,
    onShow(params) {
      const s = params && params[0];
      const all = SECTIONS.flatMap(([, i]) => i);
      section = all.includes(s) ? s : 'appearance';
      if (section === 'overlay') loadOverlay();
      if (section === 'empires') { delete configState[empireEdit]; ctx.data.refresh('selection'); }
      if (section === 'diplomacy') backendCfg = null;
      if (section === 'session') desktopSettings = null;
      render();
    },
    destroy() { unsubs.forEach((u) => u()); },
  };
}

// Keyboard event → Electron accelerator ("Alt+Shift+O"); null for lone modifiers.
export function accelerator(e) {
  const k = e.key;
  if (['Control', 'Shift', 'Alt', 'Meta'].includes(k)) return null;
  const parts = [];
  if (e.ctrlKey) parts.push('Ctrl');
  if (e.altKey) parts.push('Alt');
  if (e.shiftKey) parts.push('Shift');
  if (e.metaKey) parts.push('Super');
  if (!parts.length) return null;
  const key = k === ' ' ? 'Space' : k.length === 1 ? k.toUpperCase() : k.replace(/^Arrow/, '');
  return [...parts, key].join('+');
}
