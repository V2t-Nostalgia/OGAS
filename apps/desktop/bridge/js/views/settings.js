// Settings: one place for the player's everyday controls (appearance, startup,
// sound, notifications, overlay, performance, language), empire governance and AI
// models, the game session, Galaxy Meeting, and Advanced › Developer Mode.

import { h, mount } from '../core/dom.js';
import { fmtNumber, fmtAgo, fmtBytes } from '../core/format.js';
import { waitForJob } from '../core/api.js';
import { canChangeDesktopGrant, desktopGrantGroups, desktopGrantText, revocationText } from '../logic/execution.js';
import { automaticPauseLabel } from '../logic/automatic-pause.js';
import { needsRuntimeCheck, runtimeConnector, runtimeLabel } from '../logic/runtime-connection.js';
import { managedLocked } from '../logic/overview.js';
import { channelVersionKey } from '../logic/channel.js';
import { effectiveQuality } from '../logic/prefs.js';
import { CHAT_ROLES } from '../logic/conversation.js';
import { consoleEl, stateBox, errorState, actionButton, field, check, seg, defList, jsonBlock, roleLabel, provenance, gateNote, lamp } from './ui.js';
import { setupErrorText } from './command.js';
import { celestialIcon, icon } from './icons.js';
import { createLaunchSettings } from './launch.js';
import { createByoaSettings } from './byoa.js';
import { createManagedEmpires } from './managed-empires.js';

const SECTIONS = [
  ['bridge', ['appearance', 'startup', 'sound', 'notifications', 'overlay', 'performance', 'language']],
  ['empire', ['empires', 'byoa', 'session', 'launch', 'playsets', 'diplomacy']],
  ['system', ['advanced', 'developer', 'about']],
];
const PROVIDERS = ['chat_completions_compatible', 'anthropic_messages_compatible', 'responses_compatible'];
const EFFORTS = ['minimal', 'low', 'medium', 'high'];
const MODEL_BUDGET_FIELDS = [
  ['model_context_window_tokens', 'set.model_context_tokens'],
  ['max_input_tokens', 'set.model_input_tokens'],
  ['max_output_tokens', 'set.model_output_tokens'],
];

function validBudget(value, max = Number.MAX_SAFE_INTEGER) {
  return value == null || (Number.isSafeInteger(value) && value >= 1 && value <= max);
}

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
  let selectionDraft = null;
  const shown = {};        // section → signature of the data it last rendered
  const reconnect = runtimeConnector(ctx);
  const management = createManagedEmpires(ctx);

  function renderNav() {
    const dev = prefs.get().developer.enabled;
    const signature = JSON.stringify([ctx.i18n.locale, dev, section]);
    if (signature === shown.nav) return;
    shown.nav = signature;
    mount(nav.bodyEl, SECTIONS.map(([grp, items]) => [
      h('div', { class: 'grp label' }, t(`set.grp.${grp}`)),
      items.filter((s) => s !== 'developer' || dev).map((s) => h('a', { href: `#/settings/${s}`, 'aria-current': s === section ? 'page' : 'false' }, t(`set.${s}`))),
    ]));
  }

  let empirePane;
  function renderEmpires() {
    const [top, ...rest] = empires();
    // Rebuilding the surrounding configuration must not detach a pressed lifecycle button.
    const root = content.bodyEl;
    if (!selectionData()) {
      mount(root, h('div', { class: 'set-section' }, top));
      return;
    }
    if (empirePane?.section.parentNode !== root || empirePane.locale !== ctx.i18n.locale) {
      const before = h('div', { style: { display: 'contents' } });
      const after = h('div', { style: { display: 'contents' } });
      const section = h('div', { class: 'set-section' }, before,
        block(t('managed.title'), t('managed.help'), management.el), after);
      mount(root, section);
      empirePane = { section, before, after, locale: ctx.i18n.locale };
    }
    mount(empirePane.before, top);
    mount(empirePane.after, rest);
  }

  function render() {
    renderNav();
    content.querySelector('.console-head h2').textContent = t(`set.${section}`);
    if (section === 'launch') launchUi.renderLaunch(content.bodyEl);
    else if (section === 'empires') renderEmpires();
    else {
      const fn = { appearance, startup, sound, notifications, overlay, performance, language, byoa: byoaUi.render, session, playsets: launchUi.playsets, diplomacy, advanced, developer, about }[section] || appearance;
      mount(content.bodyEl, h('div', { class: 'set-section' }, fn()));
    }
    if (launchUi.watches[section]) shown[section] = launchUi.watches[section].signature();
    if (section === 'empires') shown.empires = empiresSignature();
    if (section === 'developer') shown.inspectionLocked = managedLocked(store.get('status')?.data?.session);
    if (section === 'byoa') shown.byoa = byoaUi.statusSignature();
  }
  const block = (title, desc, ...body) => h('section', { class: 'set-block' }, title ? h('h3', null, title) : null, desc ? h('p', null, desc) : null, ...body);
  const launchUi = createLaunchSettings(ctx, { block, rerender: () => render(), visible: (s) => section === s && !el.hidden });
  const byoaUi = createByoaSettings(ctx, { block, rerender: render, visible: () => section === 'byoa' && !el.hidden });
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

  function empiresSignature() {
    const status = store.get('status');
    const gate = ctx.can('platform');
    const execution = status.data?.session?.desktop_execution;
    const pause = execution?.automatic_pause;
    return JSON.stringify([selectionData(), store.get('selection').error, countries(), management.selected(),
      store.get('overview').data?.diplomacy, gate.ok, gate.reason, status.error, status.data?.session?.autonomy_revocation_reason,
      needsRuntimeCheck(status.data?.session), execution && [execution.session_id, execution.country_id, execution.reason,
        execution.actions, execution.granted_actions, execution.player_event_selection_supported,
        execution.player_event_categories, execution.player_event_irreversible], pause && [pause.supported, pause.campaign_id,
        pause.enabled, pause.minimum_game_days, pause.timeout_seconds, pause.planning_timeout_seconds,
        pause.research_lookahead_game_days, pause.permission_issue, pause.capability]]);
  }

  function empires() {
    const sel = selectionData();
    const ov = store.get('overview').data;
    const gate = ctx.can('platform');
    if (!sel) return [store.get('selection').error ? errorState(t, store.get('selection').error) : stateBox('loading', t('state.loading'))];
    const aiExperiment = sel.ai_diplomacy_experiment === true;
    const aiPick = new Set(aiExperiment ? (sel.ai_country_ids || []).map(Number) : []);
    const delegated = !!(sel.manage_player && Number(sel.player_country_id) === Number(countryId));
    const choices = countries().filter((c) => c.ai_selectable);
    if (!selectionDraft?.dirty) selectionDraft = { manage: delegated, ai: new Set(aiPick), dirty: false };
    const draftSel = selectionDraft;
    const saveSel = actionButton(ctx, {
      label: t('set.save_selection'), cls: 'btn primary', kind: 'platform',
      run: async () => {
        const offered = new Set(countries().filter(c => c.ai_selectable).map(c => Number(c.country_id)));
        const ai_country_ids = selectionData()?.ai_diplomacy_experiment
          ? [...selectionDraft.ai].filter(id => offered.has(id)) : [];
        const r = await ctx.api.post('empire_selection', { manage_player: selectionDraft.manage, player_country_id: countryId, ai_country_ids });
        if (r.ok) { selectionDraft.dirty = false; for (const k of ['selection', 'overview', 'health', 'status']) ctx.data.refresh(k); }
        return r;
      },
    });
    management.refresh();
    const managed = [...new Set([countryId, ...aiPick, ...management.selected()])];
    if (empireEdit === null || !managed.includes(empireEdit)) empireEdit = countryId;
    return [
      block(t('set.governance'), t('set.governance_desc'),
        check(t('set.delegate'), draftSel.manage, (v) => { draftSel.manage = v; draftSel.dirty = true; }, { help: t('set.delegate_help') }),
        aiExperiment ? h('div', { class: 'label' }, t('set.ai_empires', { n: sel.max_ai_empires ?? choices.length })) : null,
        aiExperiment ? h('p', { class: 'tiny dim' }, t('set.ai_diplomacy_help')) : null,
        aiExperiment ? (choices.length ? h('div', { class: 'recip' }, choices.map((c) => check(c.name || t('game.unnamed_empire'), draftSel.ai.has(Number(c.country_id)), (v) => { if (v) draftSel.ai.add(Number(c.country_id)); else draftSel.ai.delete(Number(c.country_id)); draftSel.dirty = true; }))) : h('div', { class: 'tiny dim' }, t('set.no_ai_choices'))) : null,
        aiExperiment ? h('p', { class: 'tiny dim' }, t('set.privacy_note')) : null,
        saveSel, gate.ok ? null : gateNote(gate.reason),
        ov && ov.diplomacy ? h('div', { class: 'tiny dim' }, ov.diplomacy.available ? t('set.diplomacy_on', { n: ov.diplomacy.counterparts }) : (ov.diplomacy.reason || '')) : null),
      executionGrants(),
      block(t('set.models'), t('set.models_desc'),
        h('div', { class: 'row wrap-row' }, h('span', { class: 'label' }, t('set.configure_empire')),
          h('select', { on: { change: (e) => { empireEdit = Number(e.target.value); render(); } } }, managed.map((id) => {
            const c = countries().find((x) => Number(x.country_id) === Number(id));
            return h('option', { value: id, selected: id === empireEdit }, `${c?.name || t('game.unnamed_empire')}${id === countryId ? ` · ${t('set.your_empire')}` : ''}`);
          }))),
        empireConfig(empireEdit)),
    ];
  }

  let grantBusy = false;
  let grantResult = null;
  let grantError = null;

  function executionGrants() {
    const slice = store.get('status');
    const execution = grantResult || slice.data?.session?.desktop_execution;
    if (!execution || execution.country_id !== countryId) return null;
    const canEnable = !slice.error && ctx.can('platform').ok;
    const reason = revocationText(t, slice.data?.session?.autonomy_revocation_reason)
      || (execution.reason && t(`execution.grant.${execution.reason}`, { default: execution.reason }));
    const categories = execution.player_event_categories || [];
    const irreversible = execution.player_event_irreversible;
    const hasEventGrant = categories.some(row => row.granted) || irreversible?.granted;
    const eventUsable = canEnable && !execution.reason && execution.player_event_selection_supported === true;
    async function change(patch) {
      const status = store.get('status');
      const current = status.data?.session?.desktop_execution;
      const { action_type, event_category, event_irreversible, enabled } = patch;
      const action = current?.actions?.find(item => item.action_type === action_type);
      const setting = event_irreversible ? current?.player_event_irreversible
        : current?.player_event_categories?.find(item => item.category === event_category);
      const online = !status.error && ctx.can('platform').ok;
      if (grantBusy || !current || current.session_id !== execution.session_id || current.country_id !== countryId ||
          (action_type && (!action || !canChangeDesktopGrant(current, action, online))) ||
          ((event_category || event_irreversible) &&
            (!setting || (enabled && (!online || current.reason || current.player_event_selection_supported !== true))))) {
        render(); return;
      }
      grantBusy = true; grantError = null; render();
      const { session_id, country_id } = current;
      const r = await ctx.api.post('bridge/execution-grants', { session_id, country_id, ...patch }, { timeoutMs: 15000 });
      if (r.ok) grantResult = r.data;
      else if (r.error.kind === 'transport') grantError = t('set.grant_unconfirmed');
      else grantError = t(`execution.grant.${r.error.message}`, { default: r.error.message });
      grantBusy = false;
      render();
      for (const key of ['status', 'overview']) ctx.data.refresh(key);
    }
    const currentExecution = slice.data?.session?.desktop_execution;
    const pause = currentExecution?.automatic_pause;
    const adapterUnsupported = pause?.capability?.supported === false
      && pause.capability.reason === 'adapter_without_pause_control';
    const pauseBlocked = ['multiplayer_locked', 'adapter_required', 'read_only'].includes(currentExecution?.reason)
      || pause?.permission_issue?.startsWith('multiplayer_');
    async function changePause(patch) {
      const status = store.get('status');
      const current = status.data?.session?.desktop_execution;
      const automatic = current?.automatic_pause;
      if (grantBusy || status.error || !ctx.can('platform').ok || current?.session_id !== execution.session_id ||
          current?.country_id !== countryId || !automatic?.campaign_id || automatic.campaign_id !== pause?.campaign_id ||
          automatic.capability?.supported === false) { render(); return; }
      grantBusy = true; grantError = null; render();
      const { session_id, country_id } = current;
      const r = await ctx.api.post('bridge/automatic-pause', { session_id, country_id, campaign_id: automatic.campaign_id, ...patch });
      if (r.ok) {
        const latest = store.get('status');
        const session = latest.data?.session;
        const desktop = session?.desktop_execution;
        if (desktop?.automatic_pause?.campaign_id === r.data.campaign_id) {
          store.set('status', { ...latest, data: { ...latest.data, session: { ...session,
            desktop_execution: { ...desktop, automatic_pause: r.data },
          } } });
        }
      } else grantError = t('pause.settings.error');
      grantBusy = false; render();
      ctx.data.refresh('status');
    }
    return block(t('set.execution'), t('execution.grant.help'),
      reason ? gateNote(reason) : null,
      grantError ? h('div', { class: 'notice-line', role: 'alert' }, grantError,
        h('button', { type: 'button', class: 'btn small', disabled: grantBusy,
          on: { click: () => ctx.data.refresh('status') } }, t('set.grant_refresh'))) : null,
      needsRuntimeCheck(slice.data?.session) ? h('div', { class: 'notice-line', role: 'status' },
        t('set.native_recovery'), h('a', { class: 'btn small', href: '#/settings/session' }, t('set.connection_check'))) : null,
      slice.error ? errorState(t, slice.error) : null,
      h('button', { type: 'button', class: 'btn small',
        disabled: grantBusy || (!execution.granted_actions.length && !hasEventGrant),
        on: { click: () => change({ action_type: null, enabled: false }) } }, t('execution.grant.revoke_all')),
      ...desktopGrantGroups(execution).map((group) => h('div', { class: 'col execution-grant-group' },
        h('span', { class: 'label' }, t(group.name_key, { default: group.name || roleLabel(t, group.department) })),
        ...group.actions.map((a) => {
          const { label, help } = desktopGrantText(t, a, ctx.i18n.locale);
          if (a.action_type === 'select_event_option') {
            return h('div', { class: 'col' }, h('span', null, label),
              h('span', { class: 'tiny dim' }, t(execution.player_event_selection_supported === true && categories.length
                ? 'execution.grant.event_scope' : 'execution.grant.event_unavailable')));
          }
          return check(label, a.granted, enabled => change({ action_type: a.action_type, enabled }), {
            name: `execution-action-${a.action_type}`,
            disabled: grantBusy || !canChangeDesktopGrant(execution, a, canEnable),
            help,
          });
        }))),
      execution.player_event_selection_supported === true || hasEventGrant ? h('div', { class: 'col execution-grant-group' },
        h('span', { class: 'label' }, t('execution.grant.event_categories')),
        ...categories.map(row => check(row.label, row.granted, enabled => change({ event_category: row.category, enabled }), {
          name: `execution-event-${row.category}`, disabled: grantBusy || (!row.granted && !eventUsable),
        })),
        irreversible ? check(t('execution.grant.event_irreversible'), irreversible.granted,
          enabled => change({ event_irreversible: true, enabled }), {
            name: 'execution-event-irreversible', disabled: grantBusy || (!irreversible.granted && !eventUsable),
            help: t('execution.grant.event_irreversible_help'),
          }) : null) : null,
      pause?.supported ? h('div', { class: 'col' },
        !adapterUnsupported && pause.enabled && pause.permission_issue ? gateNote(pause.permission_issue === 'session_control_requires_bound_session'
          ? t('pause.reason.bind') : automaticPauseLabel(t, { phase: 'pause_rejected', reason: pause.permission_issue })) : null,
        check(t('pause.settings.allow'), pause.enabled, enabled => changePause({ enabled }), {
          disabled: adapterUnsupported || grantBusy || !canEnable || !pause.campaign_id || (!pause.enabled && pauseBlocked),
          help: adapterUnsupported ? null : t('pause.settings.help'),
        }),
        adapterUnsupported ? gateNote(t('pause.settings.adapter_unavailable')) : null,
        pause.enabled && !adapterUnsupported ? gateNote(t('pause.settings.cadence')) : null,
        pause.enabled && !adapterUnsupported ? h('div', { class: 'form-grid' },
          field(t('pause.settings.interval'), h('input', { type: 'number', min: 1, max: 360, step: 1,
            value: pause.minimum_game_days, disabled: grantBusy || !canEnable,
            on: { change: e => { if (e.target.checkValidity() && e.target.value) changePause({ minimum_game_days: Number(e.target.value) }); } } })),
          field(t('pause.settings.timeout'), h('input', { type: 'number', min: 15, max: 180, step: 1,
            value: pause.timeout_seconds, disabled: grantBusy || !canEnable,
            on: { change: e => { if (e.target.checkValidity() && e.target.value) changePause({ timeout_seconds: Number(e.target.value) }); } } })),
          field(t('pause.settings.planning_timeout'), h('input', { type: 'number', min: 30, max: 600, step: 1,
            value: pause.planning_timeout_seconds, disabled: grantBusy || !canEnable,
            on: { change: e => { if (e.target.checkValidity() && e.target.value) changePause({ planning_timeout_seconds: Number(e.target.value) }); } } })),
          Number.isInteger(pause.research_lookahead_game_days) ? field(t('pause.settings.research_lookahead'),
            h('input', { type: 'number', min: 1, max: 360, step: 1, name: 'research_lookahead_game_days',
              value: pause.research_lookahead_game_days, disabled: grantBusy || !canEnable,
              on: { change: e => { if (e.target.checkValidity() && e.target.value)
                changePause({ research_lookahead_game_days: Number(e.target.value) }); } } })) : null) : null) : null,
    );
  }

  async function loadConfig(id) {
    const st = configState[id] = { ...(configState[id] || {}), loading: true };
    const [c, hl] = await Promise.all([ctx.api.get(`empires/${id}/config`), ctx.api.get(`empires/${id}/health`)]);
    configState[id] = { ...st, loading: false, data: c.ok ? c.data : null, error: c.ok ? null : c.error, health: hl.ok ? hl.data : null, draft: c.ok ? structuredClone(c.data) : null, keys: {} };
    if (section === 'empires') render();
  }

  function budgetField(values, key, label, max = Number.MAX_SAFE_INTEGER) {
    return field(t(label), h('input', {
      type: 'number', name: key, min: 1, max, step: 1, value: values[key] ?? '',
      on: { input: ({ target }) => {
        values[key] = target.value || target.validity.badInput ? target.valueAsNumber : null;
      } },
    }));
  }

  function modelBudgetFields(model) {
    return MODEL_BUDGET_FIELDS.map(([key, label]) => budgetField(model, key, label));
  }

  function modelBudgetError(model) {
    if (MODEL_BUDGET_FIELDS.some(([key]) => !validBudget(model[key]))) return 'set.model_budget_invalid';
    const window = model.model_context_window_tokens ?? 32768;
    if (window < 2 || (model.max_output_tokens ?? 0) >= window) {
      return 'set.model_budget_no_input';
    }
    return null;
  }

  const configError = key => ({ ok: false, error: { message: t(key) } });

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
        h('div', { class: 'form-grid' }, ...modelBudgetFields(m)),
        h('p', { class: 'tiny dim' }, t('set.model_budget_help')),
        hr.model_budget ? h('p', { class: 'tiny dim', 'data-model-budget': role }, t('set.model_budget_active', {
          context: fmtNumber(hr.model_budget.model_context_window_tokens, { compact: false }),
          input: fmtNumber(hr.model_budget.max_input_tokens, { compact: false }),
          output: fmtNumber(hr.model_budget.max_output_tokens, { compact: false }),
        })) : null,
        field(role === 'diplomacy' ? t('set.prompt_diplomacy') : t('set.prompt'),
          h('textarea', { rows: 3, value: r.system_prompt || '', on: { input: (e) => { r.system_prompt = e.target.value; } } }),
          { help: t('set.prompt_help') }));
    };
    const save = actionButton(ctx, {
      label: t('set.save_config'), cls: 'btn primary', kind: 'platform',
      run: async () => {
        const roles = {};
        for (const role of CHAT_ROLES) {
          const r = d.roles[role]; if (!r) continue;
          const model = { ...(r.model || {}) }; delete model.has_api_key;
          const error = modelBudgetError(model);
          if (error) return configError(error);
          if (cs.keys[role]) model.api_key = cs.keys[role];
          roles[role] = { ...r, model };
        }
        if (!validBudget(d.max_tool_schemas, 32)) return configError('set.model_tool_invalid');
        const body = { roles, max_tool_schemas: d.max_tool_schemas ?? null,
          leader_review_interval_years: Number(d.leader_review_interval_years || 4) };
        if (!store.get('status').data?.session?.desktop_execution) {
          body.execution_authorized = !!d.execution_authorized;
          body.allowed_actions = d.allowed_actions || [];
        }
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
        budgetField(d, 'max_tool_schemas', 'set.model_tool_schema_limit', 32)),
      h('p', { class: 'tiny dim' }, t('set.model_tool_help')),
      health.max_tool_schemas != null ? h('p', { class: 'tiny dim', 'data-tool-budget': '' },
        t('set.model_tool_active', { count: fmtNumber(health.max_tool_schemas, { compact: false }) })) : null,
      h('div', { class: 'form-grid' },
        field(t('set.leader_interval'), h('input', { type: 'number', min: 3, max: 5, value: d.leader_review_interval_years ?? 4, on: { change: (e) => { d.leader_review_interval_years = Number(e.target.value); } } }), { help: t('set.leader_interval_help') }),
      ),
      store.get('status').data?.session?.desktop_execution ? null : block(t('set.execution'), t('set.execution_desc'),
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
    const budgets = Object.fromEntries(MODEL_BUDGET_FIELDS.map(([key]) => [key, m[key] ?? null]));
    for (const role of CHAT_ROLES) {
      const r = cs.draft.roles[role] = cs.draft.roles[role] || {};
      r.model = { ...(r.model || {}), ...budgets, provider: m.provider || PROVIDERS[0], base_url: m.base_url, model: m.model };
    }
    if (s.data.hasModelApiKey) {
      const r = await desktop.backend.request({ path: `/api/platform/empires/${id}/config`, method: 'POST', body: { roles: Object.fromEntries(CHAT_ROLES.map((role) => [role, cs.draft.roles[role]])) }, savedKeyRoles: [...CHAT_ROLES] });
      if (!r || !r.ok) ctx.flash((r && r.error && r.error.message) || 'config'); else { delete configState[id]; ctx.data.refresh('health'); }
    }
    render();
  }

  // ------------------------------------------------------------ session
  let desktopSettings = null;
  let appInfo;
  desktop?.app?.info?.().then(result => {
    if (!result.ok) return;
    appInfo = result.data;
    if (section === 'about' || section === 'session') render();
  });

  function desktopVersionRows() {
    return [
      [t('set.desktop_version'), appInfo?.version ? t(channelVersionKey('set.desktop_version_value', appInfo), { version: appInfo.version }) : '—'],
      [t('set.desktop_build'), appInfo?.buildId || '—'],
      ...(appInfo?.acceptanceCandidate ? [[t('set.build_purpose'), t('set.acceptance_candidate')]] : []),
    ];
  }

  function about() {
    return [block('OGAS', null, defList(desktopVersionRows()))];
  }

  let runtimeRow, connectAction;
  function updateRuntimeRow() {
    if (section !== 'session' || !runtimeRow) return;
    const session = store.get('status').data?.session;
    const label = runtimeLabel(t, session);
    if (runtimeRow.textContent !== label) runtimeRow.textContent = label;
    const action = t(needsRuntimeCheck(session) ? 'set.reconnect' : 'set.connect');
    if (connectAction.button.textContent !== action) connectAction.button.textContent = action;
  }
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
    const job = (path, labelKey, kind = 'platform') => actionButton(ctx, {
      label: t(labelKey), cls: 'btn', kind,
      run: async () => { const r = await ctx.api.post(path, {}, { timeoutMs: 60000 }); if (!r.ok) return r; const j = r.data && r.data.job; if (!j) return r; const done = await waitForJob(ctx.api, j, { intervalMs: 1200 }); return done.ok ? { ok: true, data: done.job.result } : { ok: false, error: done.error || { message: t('login.job.failed') } }; },
      classify: () => ({ tier: 'recorded', labelKey: 'state.done' }),
    });
    const ds = desktopSettings && !desktopSettings.error ? desktopSettings : null;
    runtimeRow = h('span', { class: 'session-runtime', role: 'status' });
    connectAction = actionButton(ctx, {
      label: t('set.connect'), kind: 'live', run: reconnect, detail: false,
      classify: () => ({ tier: 'recorded', labelKey: 'set.native_confirmed' }),
    });
    updateRuntimeRow();
    const model = (ds && ds.model) || {};
    let key = '';
    return [
      block(t('set.identity'), null, defList([
        [t('set.empire'), `${id.name || '—'} #${id.country_id}`], [t('set.save'), id.save_path], [t('set.campaign'), id.campaign_dir],
        [t('set.follow_latest'), id.follow_latest ? t('common.yes') : t('common.no')], [t('set.confirmed'), id.confirmed_at ? fmtAgo(id.confirmed_at, Date.now(), t) : '—'],
        [t('set.native'), runtimeRow]]),
        h('div', { class: 'row wrap-row' }, h('button', { type: 'button', class: 'btn', on: { click: () => ctx.returnToLogin() } }, t('set.switch_identity')))),
      block(t('launch.room.title'), null, h('p', null, t('launch.room.help'))),
      block(t('set.governance_runtime'), t('set.autonomy_desc'), h('div', { class: 'row wrap-row' }, autonomy, job('reload', 'set.reload'), connectAction),
        st.session?.desktop_execution?.paused === false ? h('p', { class: 'tiny dim' }, t('chat.gate.pause_game')) : null,
        ctx.can('live').ok ? null : gateNote(ctx.can('live').reason),
        h('p', { class: 'tiny dim' }, t('set.connect_note'))),
      block(t('set.desktop_defaults'), t('set.desktop_defaults_desc'),
        ds ? h('div', { class: 'form-grid' },
          field(t('set.provider'), h('select', { on: { change: (e) => { model.provider = e.target.value; } } }, PROVIDERS.map((p) => h('option', { value: p, selected: (model.provider || PROVIDERS[0]) === p }, t(`set.provider.${p}`))))),
          field(t('set.base_url'), h('input', { type: 'text', value: model.base_url || '', on: { input: (e) => { model.base_url = e.target.value.trim(); } } })),
          field(t('set.model'), h('input', { type: 'text', value: model.model || '', on: { input: (e) => { model.model = e.target.value.trim(); } } })),
          ...modelBudgetFields(model),
          field(t('set.api_key'), h('input', { type: 'password', autocomplete: 'off', placeholder: ds.hasModelApiKey ? t('set.key_stored') : t('set.key_none'), on: { input: (e) => { key = e.target.value; } } }), { help: t('set.key_local_help') })) : stateBox('loading', t('state.loading')),
        ds ? h('p', { class: 'tiny dim' }, t('set.model_budget_help')) : null,
        ds ? actionButton(ctx, { label: t('common.save'), cls: 'btn', run: async () => {
          const error = modelBudgetError(model);
          if (error) return configError(error);
          const r = await desktop.settings.set({ model, ...(key ? { modelApiKey: key } : {}) });
          if (r && r.ok) { desktopSettings = null; setTimeout(render, 700); }
          return r;
        } }) : null),
      block(t('set.backend'), null, defList([
        [t('set.backend_phase'), t(`login.phase.${backend.phase || 'unknown'}`, { default: backend.phase || '—' })],
        [t('set.version'), st.version || '—'],
        ...desktopVersionRows(),
        [t('set.scheduler'), st.services ? t(`set.scheduler.${st.services.scheduler}`, { default: st.services.scheduler }) : '—'],
      ]),
        actionButton(ctx, { label: t('set.restart_backend'), confirmLabel: t('common.sure'), cls: 'btn small danger', run: async () => desktop.backend.restart() })),
    ];
  }

  function diplomacy() {
    return [block(t('set.galaxy_meeting'), t('set.galaxy_meeting_desc'))];
  }

  // ------------------------------------------------------------ advanced & developer
  function advanced() {
    const on = prefs.get().developer.enabled;
    return [block(t('set.developer_mode'), t('set.developer_desc'),
      check(t('set.developer_toggle'), on, async (v) => {
        clearInspection();
        await savePref({ developer: { enabled: v } });
      }, { help: t('dev.managed_warning') }),
      on ? h('a', { href: '#/settings/developer', class: 'btn small' }, t('set.open_developer')) : null)];
  }

  let devOut = null;
  let inspection = null, inspectionVisit = 0;
  function clearInspection() {
    inspectionVisit++;
    inspection = null;
  }
  function inspectManaged() {
    const locked = () => managedLocked(store.get('status')?.data?.session);
    if (locked()) return gateNote(t('execution.grant.multiplayer_locked'));
    const read = async () => {
      if (locked() || !prefs.get().developer.enabled || inspection?.loading) return;
      const visit = ++inspectionVisit;
      inspection = { loading: true };
      render();
      const result = await ctx.api.get('developer/empires');
      if (visit !== inspectionVisit || section !== 'developer' || locked() || !prefs.get().developer.enabled) return;
      inspection = result.ok && result.data?.read_only && result.data.session_id === ctx.identity.session_id
        ? { rows: result.data.empires } : { failed: true };
      render();
    };
    return block(t('dev.managed'), t('dev.managed_warning'),
      h('button', { type: 'button', class: 'btn small', disabled: !!inspection?.loading, on: { click: read } },
        t(inspection?.loading ? 'state.loading' : 'dev.managed_read')),
      inspection?.failed ? gateNote(t('dev.managed_failed')) : null,
      inspection?.rows?.length === 0 ? h('p', { class: 'small dim' }, t('dev.managed_empty')) : null,
      inspection?.rows?.map(row => h('details', null,
        h('summary', null, `${row.name || t('game.unnamed_empire')} (#${row.country_id})`),
        ['chat', 'plans', 'state'].map(key => h('details', null,
          h('summary', null, t(`dev.managed_${key}`)), jsonBlock(row[key]))))));
  }
  let ruleQuery = '';
  function developer() {
    if (!prefs.get().developer.enabled) return [stateBox('unavailable', null, t('set.developer_off'))];
    const show = (title, data) => { devOut = { title, data }; render(); };
    const queryAction = actionButton(ctx, {
      label: t('dev.run_query'), cls: 'btn small', detail: false,
      disabled: () => ruleQuery.trim() ? null : t('platform.error.rules_query'),
      run: async () => {
        const query = ruleQuery.trim();
        if (!query) return configError('platform.error.rules_query');
        const result = await ctx.api.post('rules/query', { query, limit: 20, background: true }, { timeoutMs: 60000 });
        if (!result.ok) return result;
        const job = result.data?.job;
        if (job) {
          const done = await waitForJob(ctx.api, job, { intervalMs: 1500 });
          if (!done.ok) return { ok: false, error: done.error };
          show(t('dev.rules'), done.job.result);
        } else {
          show(t('dev.rules'), result.data);
        }
        return { ok: true };
      },
    });
    return [
      h('div', { class: 'dev-banner' }, t('set.dev_banner')),
      inspectManaged(),
      block(t('dev.tools'), null, h('div', { class: 'row wrap-row' },
        h('button', { type: 'button', class: 'btn small', on: { click: async () => { const r = await ctx.api.get('capabilities'); show(t('dev.capabilities'), r.ok ? r.data : r.error); } } }, t('dev.capabilities')),
        h('button', { type: 'button', class: 'btn small', on: { click: async () => { const r = await ctx.api.get(`execution?country_id=${countryId}`); show(t('dev.ledger'), r.ok ? r.data : r.error); } } }, t('dev.ledger')),
        h('button', { type: 'button', class: 'btn small', on: { click: async () => show(t('dev.logs'), desktop && desktop.backend ? await desktop.backend.logs() : []) } }, t('dev.logs')),
        h('button', { type: 'button', class: 'btn small', on: { click: () => show(t('dev.responses'), ctx.api.lastResponses().slice(0, 40)) } }, t('dev.responses')),
        h('button', { type: 'button', class: 'btn small', on: { click: () => show(t('dev.missing_keys'), ctx.i18n.missing()) } }, t('dev.missing_keys')))),
      block(t('dev.rules'), t('dev.rules_desc'), h('div', { class: 'row' },
        h('input', { type: 'text', 'aria-label': t('dev.rules'), placeholder: t('dev.rules_ph'), value: ruleQuery,
          on: { input: (e) => { ruleQuery = e.target.value; queryAction.refresh(); } } }),
        queryAction)),
      devOut ? block(devOut.title, null, jsonBlock(devOut.data)) : null,
    ];
  }

  const refreshEmpires = () => {
    if (!el.hidden && section === 'byoa' && shown.byoa !== byoaUi.statusSignature()) render();
    if (el.hidden || section !== 'empires') return;
    management.refresh();
    if (shown.empires !== empiresSignature()) render();
  };
  const unsubs = ['overview', 'selection', 'link', 'managedEmpires'].map(key => store.on(key, refreshEmpires));
  unsubs.push(store.on('health', ({ data }) => {
    const current = configState[countryId];
    if (!data || !current?.data || JSON.stringify(data) === JSON.stringify(current.health)) return;
    current.health = data;
    if (!el.hidden && section === 'empires' && empireEdit === countryId) render();
  }));
  unsubs.push(store.on('status', () => {
    if (section === 'developer') {
      const locked = managedLocked(store.get('status')?.data?.session);
      if (locked !== shown.inspectionLocked) {
        shown.inspectionLocked = locked;
        if (locked) clearInspection();
        render();
      }
    }
    updateRuntimeRow();
    if (!store.get('status').loading) grantResult = null;
    refreshEmpires();
    if (!el.hidden && section === 'byoa' && shown.byoa !== byoaUi.statusSignature()) render();
  }), store.on('packs', () => {
    const signature = JSON.stringify(ctx.packs.current);
    if (shown.packs === signature) return;
    shown.packs = signature;
    if (['appearance', 'startup'].includes(section)) render();
  }));
  // Launch and playset sections follow their slices, but never re-render under an open text field.
  const typing = () => { const a = document.activeElement; return !!(a && content.contains(a) && a.type !== 'checkbox' && ['INPUT', 'TEXTAREA', 'SELECT'].includes(a.tagName)); };
  unsubs.push(store.on('launch', launchUi.followLaunch));
  unsubs.push(store.on('status', launchUi.followLaunch));
  for (const [sec, watch] of Object.entries(launchUi.watches)) for (const key of watch.keys) unsubs.push(store.on(key, () => {
    if (section !== sec || el.hidden || typing()) return;
    const sig = watch.signature();
    if (sig !== shown[sec]) { shown[sec] = sig; render(); }
  }));
  content.addEventListener('focusout', () => queueMicrotask(() => {
    const watch = launchUi.watches[section];
    if (watch && !el.hidden && !typing() && watch.signature() !== shown[section]) render();
  }));
  if (desktop && desktop.overlay && desktop.overlay.onState) desktop.overlay.onState((s) => {
    if (JSON.stringify(overlayState) === JSON.stringify(s)) return;
    overlayState = s;
    if (section === 'overlay') render();
  });
  render();

  return {
    el,
    onShow(params) {
      const s = params && params[0];
      const all = SECTIONS.flatMap(([, i]) => i);
      clearInspection();
      byoaUi.leave();
      section = all.includes(s) ? s : 'appearance';
      if (section === 'byoa') byoaUi.show();
      if (section === 'overlay') loadOverlay();
      if (section === 'empires') {
        delete configState[empireEdit];
        ctx.data.refresh('selection');
        ctx.data.polls?.managedEmpires?.enable();
      } else if (section === 'byoa') ctx.data.polls?.managedEmpires?.enable();
      else ctx.data.polls?.managedEmpires?.disable();
      if (section === 'session') desktopSettings = null;
      launchUi.onShow(section);
      render();
    },
    onHide() {
      if (inspection) { clearInspection(); render(); }
      byoaUi.leave(); ctx.data.polls?.managedEmpires?.disable();
    },
    destroy() { byoaUi.leave(); ctx.data.polls?.managedEmpires?.disable(); unsubs.forEach((u) => u()); },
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
