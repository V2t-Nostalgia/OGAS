// Bridge UI preferences schema (persisted via ogasDesktop.preferences, ≤ 64 KiB). DOM-free.

export const PREFS_VERSION = 1;

export const DEFAULT_PREFS = Object.freeze({
  v: PREFS_VERSION,
  locale: 'auto',
  // default: applied at launch; active: what the bridge shows now (the overlay follows it)
  theme: { default: 'blue-white-star', active: null },
  cinematic: { id: 'ogas-official', skip: false },
  sound: { master: 0.6, ui: 0.7, ambience: 0.3, muted: false },
  quality: { level: 'auto', animatedBackground: true, reducedMotion: 'system' },
  notifications: { toasts: true, durations: { info: 6000, notice: 8000, warning: 12000 }, minSeverity: 'notice' },
  developer: { enabled: false },
  drawer: { role: 'supreme_leader' },
  command: { role: 'supreme_leader' },
  overlay: { theme: null },
  // One-time discoverability hints already shown to this player.
  hints: { cinematicSkip: false },
});

const QUALITY = ['auto', 'high', 'medium', 'low'];
const RM = ['system', 'on', 'off'];
const SEV = ['info', 'notice', 'warning', 'critical'];

function clamp01(v, d) { const n = Number(v); return Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : d; }
function str(v, d, re) { return typeof v === 'string' && (!re || re.test(v)) ? v : d; }

export function normalizePrefs(input) {
  const p = input && typeof input === 'object' ? input : {};
  const D = DEFAULT_PREFS;
  const out = {
    v: PREFS_VERSION,
    locale: str(p.locale, D.locale, /^(auto|[a-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3})$/),
    theme: {
      default: str(p.theme && p.theme.default, D.theme.default, /^[a-z0-9][a-z0-9._-]{2,63}$/),
      active: str(p.theme && p.theme.active, null, /^[a-z0-9][a-z0-9._-]{2,63}$/),
    },
    cinematic: {
      id: str(p.cinematic && p.cinematic.id, D.cinematic.id, /^[a-z0-9][a-z0-9._-]{2,63}$/),
      skip: !!(p.cinematic && p.cinematic.skip),
    },
    sound: {
      master: clamp01(p.sound && p.sound.master, D.sound.master),
      ui: clamp01(p.sound && p.sound.ui, D.sound.ui),
      ambience: clamp01(p.sound && p.sound.ambience, D.sound.ambience),
      muted: !!(p.sound && p.sound.muted),
    },
    quality: {
      level: QUALITY.includes(p.quality && p.quality.level) ? p.quality.level : D.quality.level,
      animatedBackground: p.quality && p.quality.animatedBackground === false ? false : true,
      reducedMotion: RM.includes(p.quality && p.quality.reducedMotion) ? p.quality.reducedMotion : D.quality.reducedMotion,
    },
    notifications: {
      toasts: !(p.notifications && p.notifications.toasts === false),
      durations: {
        info: dur(p.notifications && p.notifications.durations && p.notifications.durations.info, D.notifications.durations.info),
        notice: dur(p.notifications && p.notifications.durations && p.notifications.durations.notice, D.notifications.durations.notice),
        warning: dur(p.notifications && p.notifications.durations && p.notifications.durations.warning, D.notifications.durations.warning),
      },
      minSeverity: SEV.includes(p.notifications && p.notifications.minSeverity) ? p.notifications.minSeverity : D.notifications.minSeverity,
    },
    developer: { enabled: !!(p.developer && p.developer.enabled) },
    drawer: { role: str(p.drawer && p.drawer.role, D.drawer.role, /^[a-z_]{3,32}$/) },
    command: { role: str(p.command && p.command.role, D.command.role, /^[a-z_]{3,32}$/) },
    overlay: { theme: p.overlay && typeof p.overlay.theme === 'string' ? p.overlay.theme : null },
    hints: { cinematicSkip: !!(p.hints && p.hints.cinematicSkip) },
  };
  return out;
}

function dur(v, d) { const n = Number(v); return Number.isFinite(n) ? Math.min(60000, Math.max(2000, Math.round(n))) : d; }

export function deepMerge(base, patch) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return patch === undefined ? base : patch;
  const out = { ...(base && typeof base === 'object' && !Array.isArray(base) ? base : {}) };
  for (const [k, v] of Object.entries(patch)) out[k] = v && typeof v === 'object' && !Array.isArray(v) ? deepMerge(out[k], v) : v;
  return out;
}

// Effective reduced-motion given the preference and the system media query.
export function effectiveReducedMotion(prefs, systemReduced) {
  const rm = prefs && prefs.quality && prefs.quality.reducedMotion;
  if (rm === 'on') return true;
  if (rm === 'off') return false;
  return !!systemReduced;
}

// Effective quality given 'auto' and environment hints.
export function effectiveQuality(prefs, { dpr = 1, width = 1920, height = 1080, cores = 4, onBattery = false } = {}) {
  const lvl = prefs && prefs.quality && prefs.quality.level;
  if (lvl && lvl !== 'auto') return lvl;
  const px = width * height * dpr * dpr;
  if (onBattery || cores <= 2) return 'low';
  if (px >= 8e6) return 'medium'; // 4K-class surfaces (3840×2160 ≈ 8.3 MP): cap ambience cost
  return 'high';
}
