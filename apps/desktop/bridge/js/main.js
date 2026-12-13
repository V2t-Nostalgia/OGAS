// OGAS Bridge entry: preferences → locale → theme → login terminal → startup cinematic → bridge.
import { createStore } from './core/store.js';
import { createApi } from './core/api.js';
import { h } from './core/dom.js';
import { setFormatLocale } from './core/format.js';
import { normalizePrefs, deepMerge, effectiveQuality, effectiveReducedMotion } from './logic/prefs.js';
import { canPerform } from './logic/linkstate.js';
import { campaignBlocks, campaignMismatch, modeBlocks, planningMode, reasonCode } from './logic/launch.js';
import { createSoundEngine } from './engine/sound.js';
import { createAmbience } from './engine/ambience.js';
import { createThemeEngine } from './engine/theme.js';
import { createPackLoader } from './engine/packs-loader.js';
import { runCinematic } from './engine/cinematic.js';
import { createTactileLight } from './engine/tactile.js';
import { runLogin, fileName } from './views/login.js';
import { createDataService } from './views/data.js';
import { createShell } from './views/shell.js';
import { LOCALES, createAppI18n, applyLocale, systemLanguages } from './locales/index.js';

const LOCAL_PREFS_KEY = 'ogas.bridge.prefs';
const NO_CINEMATIC_KEY = 'ogas.bridge.noCinematic';

export async function createPrefs(desktop) {
  let raw = null;
  let mode = 'desktop';
  const api = desktop && desktop.preferences;
  if (api && typeof api.get === 'function') {
    try { const r = await api.get(); if (r && r.ok) raw = r.data; } catch { /* fall back */ }
  }
  if (!raw) {
    mode = 'local'; // ASSUMPTION(Q4): localStorage of the ogas://app origin when preferences are unavailable
    try { raw = JSON.parse(localStorage.getItem(LOCAL_PREFS_KEY) || '{}'); } catch { raw = {}; }
  }
  let prefs = normalizePrefs(raw);
  const listeners = new Set();
  return {
    get: () => prefs,
    mode,
    async set(patch) {
      prefs = normalizePrefs(deepMerge(prefs, patch));
      let res = { ok: true };
      if (mode === 'desktop') {
        try { res = (await api.set(patch)) || { ok: true }; } catch (e) { res = { ok: false, error: { message: String(e.message || e) } }; }
      } else {
        try { localStorage.setItem(LOCAL_PREFS_KEY, JSON.stringify(prefs)); } catch (e) { res = { ok: false, error: { message: String(e.message || e) } }; }
      }
      listeners.forEach((fn) => fn(prefs, patch));
      return res;
    },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}

function applyDocumentLocale(i18n) {
  document.documentElement.lang = i18n.locale;
  document.documentElement.dir = i18n.dir;
  setFormatLocale(i18n.locale);
}

async function boot() {
  const desktop = window.ogasDesktop;
  const store = createStore();
  const prefs = await createPrefs(desktop);
  const i18n = await createAppI18n(prefs.get().locale, systemLanguages());
  applyDocumentLocale(i18n);
  document.title = i18n.t('app.title');

  const themeListeners = new Set();
  const sound = createSoundEngine();
  sound.setVolumes(prefs.get().sound);
  const ambience = createAmbience(document.getElementById('ambience'));
  ambience.setActivity('hidden');
  const themeEngine = createThemeEngine({ onApply: (theme, pack) => { ambience.setTheme(theme); sound.setTheme(theme, pack); themeListeners.forEach((fn) => fn(theme, pack)); } });
  const packs = createPackLoader(desktop, i18n.t);

  const ctx = {
    desktop, store, i18n, t: i18n.t, plural: i18n.plural, prefs, sound, ambience, themeEngine, packs,
    api: createApi(desktop, { t: i18n.t }),
    identity: null,
    bridgeAwake: false,
    onTheme(fn) { themeListeners.add(fn); return () => themeListeners.delete(fn); },
    locales: LOCALES,
    syncPlayerLanguage() {
      return ctx.api.post('settings', { player_language: i18n.locale });
    },
    // Change the interface language. Before the bridge exists the login terminal
    // re-renders in place; afterwards the bridge reloads (all state is server-side)
    // without replaying the startup cinematic.
    async setLocale(id) {
      await prefs.set({ locale: id });
      await applyLocale(i18n, id, systemLanguages());
      if (ctx.bridgeAwake) {
        await ctx.syncPlayerLanguage();
        ctx.reload({ resumeVerified: true });
        return;
      }
      applyDocumentLocale(i18n);
      document.title = i18n.t('app.title');
      if (ctx.onLocaleChange) ctx.onLocaleChange();
    },
    cycleLocale() {
      if (LOCALES.length < 2) return;
      const i = LOCALES.findIndex((l) => l.id === i18n.locale);
      ctx.setLocale(LOCALES[(i + 1) % LOCALES.length].id);
    },
    async applyThemeById(id) {
      await packs.list();
      const pack = packs.find('theme', id) || packs.find('theme', 'blue-white-star') || packs.current.themes.find((p) => p.valid);
      if (!pack) return { ok: false, error: { message: i18n.t('packs.none_valid') } };
      const loaded = await packs.loadTheme(pack);
      if (!loaded.ok) {
        if (pack.id !== 'blue-white-star') { const fb = packs.find('theme', 'blue-white-star'); if (fb) await themeEngine.apply(await packs.loadTheme(fb)); }
        return { ok: false, error: { message: (loaded.errors || []).join(', ') } };
      }
      await themeEngine.apply(loaded);
      // Record what the bridge shows so the in-game overlay can wear the same light.
      if (prefs.get().theme.active !== pack.id) prefs.set({ theme: { active: pack.id } });
      return { ok: true };
    },
    // Is an action class allowed right now? {ok, reason} — reason is a localized sentence.
    //  'platform' — OGAS-internal mutations (chat, diplomacy, planning, configuration of the session)
    //  'game'     — native game writes (need a live native session for the player's empire)
    //  'live'     — OGAS actions that reach the live game session (connect, military orders);
    //               like 'platform', but refused in read-only planning mode
    can(kind) {
      const link = store.get('link');
      const state = link ? link.state : 'boot';
      const status = (store.get('status') || {}).data;
      if (modeBlocks(status, kind)) {
        const code = reasonCode((planningMode(status) || {}).reason_code);
        return { ok: false, reason: i18n.t('gate.read_only_planning', { reason: code ? i18n.t(`launch.reason.${code}`) : i18n.t('launch.mode.read_only') }) };
      }
      if (campaignBlocks(status, kind)) {
        const m = campaignMismatch(status);
        if (m) {
          const key = m.reason === 'galaxy_uuid_mismatch' ? 'gate.campaign_uuid_mismatch' : 'gate.campaign_mismatch';
          return { ok: false, reason: i18n.t(key, { campaign: m.actual.campaign }) };
        }
        return { ok: false, reason: i18n.t('gate.campaign_unverified') };
      }
      const cls = kind === 'live' ? 'platform' : kind;
      if (canPerform(state, cls)) return { ok: true, reason: null };
      if (cls === 'game' && state === 'observing') return { ok: false, reason: i18n.t('gate.no_native') };
      if (state === 'boot') return { ok: false, reason: i18n.t('gate.linking') };
      return { ok: false, reason: i18n.t('gate.link_down') };
    },
    reload({ resumeVerified = false } = {}) {
      try { sessionStorage.setItem(NO_CINEMATIC_KEY, resumeVerified ? 'locale' : '1'); } catch { /* ignore */ }
      if (ctx.data) ctx.data.stop();
      location.reload();
    },
    returnToLogin() {
      try { sessionStorage.setItem(NO_CINEMATIC_KEY, '1'); } catch { /* ignore */ }
      if (ctx.data) ctx.data.stop();
      location.hash = '';
      location.reload();
    },
  };
  window.__ogasBridge = ctx; // debugging handle (harness/devtools); holds no secrets

  // quality / motion
  const mqReduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  let onBattery = false;
  function applyQuality() {
    const p = prefs.get();
    const q = effectiveQuality(p, { dpr: window.devicePixelRatio || 1, width: window.innerWidth, height: window.innerHeight, cores: navigator.hardwareConcurrency || 4, onBattery });
    const root = document.documentElement;
    root.classList.remove('q-high', 'q-medium', 'q-low');
    root.classList.add(`q-${q}`);
    const reduced = effectiveReducedMotion(p, mqReduced.matches);
    root.classList.toggle('reduced', reduced);
    root.classList.toggle('still', !p.quality.animatedBackground);
    ctx.reducedMotion = reduced;
    ctx.quality = q;
    ambience.setQuality(q);
    ambience.setAnimated(p.quality.animatedBackground);
    ambience.setReducedMotion(reduced);
    sound.setVolumes(p.sound);
  }
  ctx.applyQuality = applyQuality;
  mqReduced.addEventListener('change', applyQuality);
  prefs.onChange(applyQuality);
  window.addEventListener('resize', () => { if (prefs.get().quality.level === 'auto') applyQuality(); });
  applyQuality();

  await packs.list();
  await ctx.applyThemeById(prefs.get().theme.default);
  packs.onChanged(async () => { await packs.list(); store.set('packs', packs.current); });
  store.set('packs', packs.current);

  // window activity: rendering adapts, data polling continues (only slowed by 1.5×)
  let winState = { focused: document.hasFocus(), minimized: false, visible: true };
  function applyActivity() {
    const hidden = document.visibilityState === 'hidden' || winState.minimized || winState.visible === false;
    const act = hidden ? 'hidden' : winState.focused ? 'foreground' : 'background';
    if (ctx.bridgeAwake) ambience.setActivity(act);
    document.documentElement.dataset.activity = act;
    sound.setHidden(hidden);
    if (ctx.data) ctx.data.setHidden(hidden);
  }
  document.addEventListener('visibilitychange', applyActivity);
  window.addEventListener('focus', () => { winState.focused = true; applyActivity(); });
  window.addEventListener('blur', () => { winState.focused = false; applyActivity(); });
  if (desktop && desktop.app) {
    if (desktop.app.onWindowState) desktop.app.onWindowState((s) => { winState = { ...winState, ...s }; applyActivity(); });
    if (desktop.app.onPowerState) desktop.app.onPowerState((s) => { onBattery = !!(s && s.onBattery); applyQuality(); });
    if (desktop.app.onRoute) desktop.app.onRoute((r) => { if (r && ctx.navigate) ctx.navigate(String(r).startsWith('#') ? r : `#/${String(r).replace(/^\/+/, '')}`); });
  }
  document.addEventListener('pointerdown', () => sound.unlock(), { capture: true });
  document.addEventListener('keydown', () => sound.unlock(), { capture: true });

  if (!desktop) {
    document.body.appendChild(h('div', { class: 'fatal', role: 'alert' }, h('div', null, h('p', null, 'OGAS'), h('p', null, ctx.t('fatal.no_bridge')))));
    return;
  }

  // 1–2. login terminal (real backend start-up, saves, identity)
  const login = await runLogin(ctx, {
    resumeVerified: sessionStorage.getItem(NO_CINEMATIC_KEY) === 'locale',
  });
  await ctx.syncPlayerLanguage();
  ctx.identity = login.identity;
  ctx.saveLabel = fileName(login.identity.save_path);
  ctx.onLocaleChange = null;

  // 3. data starts immediately (in parallel with the cinematic — no artificial delay)
  ctx.data = createDataService(ctx);
  const shell = createShell(ctx);
  const app = shell.el;
  createTactileLight({ enabled: () => !ctx.reducedMotion && ctx.quality !== 'low' && document.visibilityState === 'visible' });
  applyActivity();

  const vars = {
    empire: login.identity.name || ctx.t('game.unnamed_empire'),
    save: ctx.saveLabel,
    game_date: (login.inspect && login.inspect.game_date) || null,
    version: null,
    country_id: login.identity.country_id,
    campaign: login.identity.campaign_dir ? fileName(login.identity.campaign_dir) : null,
  };
  store.on('status', (s) => { if (s.data) { vars.game_date = vars.game_date || (s.data.session && s.data.session.game_date) || null; vars.version = s.data.version || null; } });

  function awaken(style, ms) {
    if (ctx.bridgeAwake) return;
    ctx.bridgeAwake = true;
    sound.setEra('bridge');
    if (style !== 'cut') sound.play('awaken');
    app.style.setProperty('animation-duration', `${Math.max(300, ms || 900)}ms`);
    if (style !== 'cut') app.classList.add('waking');
    applyActivity();
  }

  let noCinema = prefs.get().cinematic.skip;
  let reloaded = false;
  try { if (sessionStorage.getItem(NO_CINEMATIC_KEY)) { noCinema = true; reloaded = true; sessionStorage.removeItem(NO_CINEMATIC_KEY); } } catch { /* ignore */ }
  let cinematic = null;
  let cinPack = null;
  if (!noCinema) {
    const pid = prefs.get().cinematic.id;
    for (const id of [pid, 'ogas-official']) {
      const p = packs.find('cinematic', id);
      if (!p) continue;
      const loaded = await packs.loadCinematic(p);
      if (loaded.ok) { cinematic = loaded.content; cinPack = p; break; }
      console.warn('cinematic pack invalid', id, loaded.errors);
    }
  }
  let played = null;
  if (cinematic) {
    played = await runCinematic(ctx, { root: login.root, pack: cinPack, cinematic, vars, onTransition: awaken });
  } else {
    login.root.classList.add('fade');
    login.root.style.setProperty('--awaken-ms', '260ms');
    awaken(reloaded ? 'cut' : 'fade', 600);
    setTimeout(() => login.root.remove(), 280);
  }
  setTimeout(() => app.classList.remove('waking'), 2000);
  // First entry: show once where the startup sequence can be skipped or disabled.
  if (played && !prefs.get().hints.cinematicSkip) setTimeout(() => shell.showCinematicHint(), 1600);
}

boot().catch((e) => {
  console.error(e);
  document.body.appendChild(h('div', { class: 'fatal', role: 'alert' }, h('div', null, h('p', null, 'OGAS bridge failed to start.'), h('pre', null, String(e && e.stack || e)))));
});
