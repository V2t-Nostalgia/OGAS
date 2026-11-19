// Pack manifest / theme / cinematic validation (contract §4.5; schemas in docs/PACKS.md). DOM-free.

export const PACK_FORMAT = 'ogas-pack/1';
export const THEME_SCHEMA = 'ogas.theme/1';
export const CINEMATIC_SCHEMA = 'ogas.cinematic/1';
export const ALLOWED_EXT = Object.freeze(['.json', '.css', '.png', '.jpg', '.jpeg', '.webp', '.svg', '.gif', '.ogg', '.mp3', '.wav', '.woff2', '.woff', '.ttf', '.otf', '.txt', '.md']);
const ID_RE = /^[a-z0-9][a-z0-9._-]{2,63}$/;

// --- generic -------------------------------------------------------------------
export function validateManifest(m, { kind } = {}) {
  const errors = [];
  if (!m || typeof m !== 'object' || Array.isArray(m)) return { ok: false, errors: ['manifest.not_object'] };
  if (m.format !== PACK_FORMAT) errors.push('manifest.format');
  if (!['theme', 'cinematic'].includes(m.kind)) errors.push('manifest.kind');
  else if (kind && m.kind !== kind) errors.push('manifest.kind_mismatch');
  if (typeof m.id !== 'string' || !ID_RE.test(m.id) || m.id !== m.id.toLowerCase()) errors.push('manifest.id');
  if (typeof m.name !== 'string' || !m.name.trim() || m.name.length > 80) errors.push('manifest.name');
  if (typeof m.version !== 'string' || !/^\d+\.\d+\.\d+([-+][\w.]+)?$/.test(m.version)) errors.push('manifest.version');
  if (m.author !== undefined && typeof m.author !== 'string') errors.push('manifest.author');
  if (m.description !== undefined && typeof m.description !== 'string') errors.push('manifest.description');
  const entryOk = typeof m.entry === 'string' && safeRelPath(m.entry) && m.entry.toLowerCase().endsWith('.json');
  if (!entryOk) errors.push('manifest.entry');
  return { ok: errors.length === 0, errors };
}

export function safeRelPath(p) {
  if (typeof p !== 'string' || !p || p.length > 200) return false;
  if (/^[a-z][a-z0-9+.-]*:/i.test(p) || p.startsWith('/') || p.startsWith('\\') || p.includes('\\')) return false;
  if (p.split('/').some((seg) => seg === '..' || seg === '')) return false;
  const lower = p.toLowerCase();
  return ALLOWED_EXT.some((e) => lower.endsWith(e));
}

export function resolvePackUrl(baseUrl, rel) {
  if (!safeRelPath(rel)) return null;
  const base = String(baseUrl || '');
  return (base.endsWith('/') ? base : `${base}/`) + rel.split('/').map(encodeURIComponent).join('/');
}

// Colors: hex, rgb[a](), hsl[a]() with plain numeric arguments only (no url(), var(), expressions).
const HEX_RE = /^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const FN_RE = /^(rgb|rgba|hsl|hsla)\(\s*[-\d.%\s,/deg]+\)$/i;
export function sanitizeColor(v) {
  if (typeof v !== 'string') return null;
  const s = v.trim();
  return HEX_RE.test(s) || FN_RE.test(s) ? s : null;
}

function num(v, lo, hi, dflt) {
  const n = Number(v);
  if (v === undefined || v === null || !Number.isFinite(n)) return dflt;
  return Math.min(hi, Math.max(lo, n));
}

// --- theme -----------------------------------------------------------------------
export const PALETTE_KEYS = Object.freeze(['void', 'void_2', 'hull', 'hull_strong', 'edge', 'ink', 'ink_2', 'ink_3', 'signal', 'signal_2', 'ok', 'caution', 'alert', 'uncertain', 'recorded', 'pending']);

export const THEME_DEFAULTS = Object.freeze({
  celestial: { body: 'star', icon: 'star' },
  light: { from_deg: 40, color: '#dceeff', temperature_k: 9000, intensity: 1 },
  palette: {
    void: '#02050b', void_2: '#08111f', hull: 'rgba(10,20,36,0.66)', hull_strong: 'rgba(14,28,50,0.9)', edge: 'rgba(150,196,255,0.16)',
    ink: '#e8f2ff', ink_2: '#a8bcd6', ink_3: '#7d93b0', signal: '#7cc8ff', signal_2: '#b8f1ff',
    ok: '#6fe3b0', caution: '#f2c46d', alert: '#ff6f7d', uncertain: '#c7a7ff', recorded: '#8fb4ff', pending: '#9fc4ea',
  },
  surface: { reflection: 0.5, sheen_s: 16, blur_px: 12, shadow_len: 16, shadow: 'rgba(0,3,10,0.55)', radius_px: 3 },
  atmosphere: {
    stars: { density: 0.6, brightness: 0.9, twinkle_s: [3, 9], tint: ['#ffffff'] },
    nebulae: [], body: null, vignette: 0.3, breath_s: 26,
  },
  motion: { tempo: 1 },
  sound: { ambience: { root_hz: 98, spread: 0.5, brightness: 0.5, gain: 0.5 }, ui: { timbre: 'glass', pitch: 1 }, files: {} },
});

export function validateTheme(input) {
  const errors = [];
  const warnings = [];
  if (!input || typeof input !== 'object' || Array.isArray(input)) return { ok: false, errors: ['theme.not_object'], warnings, theme: null };
  if (input.schema !== THEME_SCHEMA) errors.push('theme.schema');
  const D = THEME_DEFAULTS;
  const t = {};

  const c = input.celestial || {};
  t.celestial = {
    body: ['star', 'blackhole', 'custom'].includes(c.body) ? c.body : (warn(warnings, c.body !== undefined, 'theme.celestial.body'), D.celestial.body),
    icon: ['star', 'sun', 'blackhole', 'ring', 'dot'].includes(c.icon) ? c.icon : D.celestial.icon,
    hue: sanitizeColor(c.hue) || null,
  };

  const l = input.light || {};
  const fromDeg = l.from_deg === null ? null : num(l.from_deg, 0, 360, D.light.from_deg);
  t.light = {
    from_deg: fromDeg,
    radial: l.radial === true || fromDeg === null,
    color: sanitizeColor(l.color) || (warn(warnings, l.color !== undefined, 'theme.light.color'), D.light.color),
    temperature_k: num(l.temperature_k, 1000, 40000, D.light.temperature_k),
    intensity: num(l.intensity, 0, 2, D.light.intensity),
  };

  const p = input.palette || {};
  t.palette = {};
  for (const k of PALETTE_KEYS) {
    const v = sanitizeColor(p[k]);
    if (!v && p[k] !== undefined) warnings.push(`theme.palette.${k}`);
    t.palette[k] = v || D.palette[k];
  }
  for (const k of Object.keys(p)) if (!PALETTE_KEYS.includes(k)) warnings.push(`theme.palette.unknown:${k}`);

  const s = input.surface || {};
  t.surface = {
    reflection: num(s.reflection, 0, 1, D.surface.reflection),
    sheen_s: num(s.sheen_s, 4, 240, D.surface.sheen_s),
    blur_px: num(s.blur_px, 0, 40, D.surface.blur_px),
    shadow_len: num(s.shadow_len, 0, 80, D.surface.shadow_len),
    shadow: sanitizeColor(s.shadow) || D.surface.shadow,
    radius_px: num(s.radius_px, 0, 16, D.surface.radius_px),
  };

  const a = input.atmosphere || {};
  const st = a.stars || {};
  const tw = Array.isArray(st.twinkle_s) ? st.twinkle_s : D.atmosphere.stars.twinkle_s;
  const tints = (Array.isArray(st.tint) ? st.tint : []).map(sanitizeColor).filter(Boolean);
  t.atmosphere = {
    stars: {
      density: num(st.density, 0, 2, D.atmosphere.stars.density),
      brightness: num(st.brightness, 0, 1.5, D.atmosphere.stars.brightness),
      twinkle_s: [num(tw[0], 0.5, 60, 3), num(tw[1], 0.5, 120, 9)].sort((x, y) => x - y),
      tint: tints.length ? tints.slice(0, 6) : D.atmosphere.stars.tint,
    },
    nebulae: (Array.isArray(a.nebulae) ? a.nebulae : []).slice(0, 6).map((n) => ({
      x: num(n.x, -1, 2, 0.5), y: num(n.y, -1, 2, 0.5), r: num(n.r, 0.02, 2, 0.4),
      color: sanitizeColor(n.color) || '#335577', alpha: num(n.alpha, 0, 1, 0.15),
    })),
    body: normBody(a.body, warnings),
    vignette: num(a.vignette, 0, 1, D.atmosphere.vignette),
    breath_s: num(a.breath_s, 4, 300, D.atmosphere.breath_s),
  };

  const m = input.motion || {};
  t.motion = { tempo: num(m.tempo, 0.25, 3, D.motion.tempo) };

  const so = input.sound || {};
  const amb = so.ambience || {};
  const ui = so.ui || {};
  const files = {};
  for (const [k, v] of Object.entries(so.files || {})) {
    if (/^[a-z_]{2,24}$/.test(k) && safeRelPath(v) && /\.(ogg|mp3|wav)$/i.test(v)) files[k] = v;
    else warnings.push(`theme.sound.files.${k}`);
  }
  t.sound = {
    ambience: {
      root_hz: num(amb.root_hz, 20, 880, D.sound.ambience.root_hz), spread: num(amb.spread, 0, 1, 0.5),
      brightness: num(amb.brightness, 0, 1, 0.5), gain: num(amb.gain, 0, 1, 0.5),
    },
    ui: { timbre: ['glass', 'warm', 'deep'].includes(ui.timbre) ? ui.timbre : 'glass', pitch: num(ui.pitch, 0.25, 4, 1) },
    files,
  };

  if (input.css !== undefined) {
    if (safeRelPath(input.css) && input.css.toLowerCase().endsWith('.css')) t.css = input.css;
    else errors.push('theme.css');
  }
  t.fonts = [];
  for (const f of Array.isArray(input.fonts) ? input.fonts.slice(0, 6) : []) {
    if (f && typeof f.family === 'string' && /^[\w \-]{1,48}$/.test(f.family) && safeRelPath(f.src) && /\.(woff2?|ttf|otf)$/i.test(f.src)) {
      t.fonts.push({ family: f.family, src: f.src, weight: String(f.weight || '400'), style: f.style === 'italic' ? 'italic' : 'normal', role: ['ui', 'display', 'mono'].includes(f.role) ? f.role : 'ui' });
    } else warnings.push('theme.fonts');
  }
  return { ok: errors.length === 0, errors, warnings, theme: errors.length ? null : t };
}

function warn(list, cond, code) { if (cond) list.push(code); }

function normBody(b, warnings) {
  if (!b) return null;
  if (b.type === 'star') {
    return {
      type: 'star', x: num(b.x, -1, 2, 1), y: num(b.y, -1, 2, 0), radius: num(b.radius, 0.005, 0.5, 0.06),
      color: sanitizeColor(b.color) || '#ffffff', halo: sanitizeColor(b.halo) || '#88bbff', halo_r: num(b.halo_r, 0.05, 3, 0.8), intensity: num(b.intensity, 0, 2, 0.8),
    };
  }
  if (b.type === 'blackhole') {
    return {
      type: 'blackhole', x: num(b.x, -1, 2, 0.6), y: num(b.y, -1, 2, 0.4), radius: num(b.radius, 0.01, 0.5, 0.07),
      disk: sanitizeColor(b.disk) || '#ff9a4a', lensing: sanitizeColor(b.lensing) || '#ffd8a8', tilt: num(b.tilt, 0.05, 1, 0.3),
      rotation_s: num(b.rotation_s, 20, 3600, 240), intensity: num(b.intensity, 0, 2, 0.7),
    };
  }
  warnings.push('theme.atmosphere.body');
  return null;
}

// Map a validated theme to CSS custom properties.
export function themeToCssVars(t) {
  const v = {};
  for (const k of PALETTE_KEYS) v[`--${k.replace(/_/g, '-')}`] = t.palette[k];
  const rad = (t.light.from_deg ?? 0) * Math.PI / 180;
  // Snap floating-point residue (e.g. -cos 90° = -6e-17) so CSS never sees "-0.000".
  const snap = (x) => (Math.abs(x) < 5e-4 ? 0 : x);
  const lx = t.light.radial ? 0 : snap(Math.sin(rad));
  const ly = t.light.radial ? 0 : snap(-Math.cos(rad));
  v['--light'] = t.light.color;
  v['--light-x'] = lx.toFixed(3);
  v['--light-y'] = ly.toFixed(3);
  v['--light-angle'] = `${t.light.radial ? 0 : t.light.from_deg}deg`;
  v['--light-intensity'] = String(t.light.intensity);
  v['--reflect'] = String(t.surface.reflection);
  v['--sheen-dur'] = `${(t.surface.sheen_s / t.motion.tempo).toFixed(2)}s`;
  v['--blur'] = `${t.surface.blur_px}px`;
  v['--shadow-len'] = `${t.surface.shadow_len}px`;
  v['--shadow'] = t.surface.shadow;
  v['--shadow-x'] = `${(-lx * t.surface.shadow_len).toFixed(1)}px`;
  v['--shadow-y'] = `${(-ly * t.surface.shadow_len + (t.light.radial ? t.surface.shadow_len * 0.6 : 0)).toFixed(1)}px`;
  v['--radius'] = `${t.surface.radius_px}px`;
  v['--breath-dur'] = `${(t.atmosphere.breath_s / t.motion.tempo).toFixed(1)}s`;
  v['--vignette'] = String(t.atmosphere.vignette);
  v['--tempo'] = String(t.motion.tempo);
  return v;
}

// --- cinematic -----------------------------------------------------------------
export const STEP_TYPES = Object.freeze(['silence', 'tone', 'sound', 'cursor', 'print', 'image', 'clear', 'progress', 'log', 'transition']);
export const MAX_DECOR_MS = 5000; // decorative time budget: startup is never delayed artificially
const WAVES = ['sine', 'square', 'triangle', 'sawtooth'];
const TRANSITIONS = ['awaken', 'fade', 'cut'];

export const CINEMATIC_STYLE_DEFAULTS = Object.freeze({
  background: '#020302', foreground: '#cfe9c8', dim: '#6f8a69', alert: '#e8e2b0', glow: 0.35, scanlines: 0.1, uppercase: true, font: 'mono',
});

export function validateCinematic(input) {
  const errors = [];
  const warnings = [];
  if (!input || typeof input !== 'object' || Array.isArray(input)) return { ok: false, errors: ['cinematic.not_object'], warnings, cinematic: null };
  if (input.schema !== CINEMATIC_SCHEMA) errors.push('cinematic.schema');
  const st = input.style || {};
  const style = {
    background: sanitizeColor(st.background) || CINEMATIC_STYLE_DEFAULTS.background,
    foreground: sanitizeColor(st.foreground) || CINEMATIC_STYLE_DEFAULTS.foreground,
    dim: sanitizeColor(st.dim) || CINEMATIC_STYLE_DEFAULTS.dim,
    alert: sanitizeColor(st.alert) || CINEMATIC_STYLE_DEFAULTS.alert,
    glow: num(st.glow, 0, 1, CINEMATIC_STYLE_DEFAULTS.glow),
    scanlines: num(st.scanlines, 0, 0.5, CINEMATIC_STYLE_DEFAULTS.scanlines),
    uppercase: st.uppercase !== false,
    font: ['mono', 'sans'].includes(st.font) ? st.font : 'mono',
  };
  const steps = [];
  const raw = Array.isArray(input.steps) ? input.steps : null;
  if (!raw || !raw.length) errors.push('cinematic.steps');
  else if (raw.length > 64) errors.push('cinematic.steps_too_many');
  for (const [i, s] of (raw || []).slice(0, 64).entries()) {
    const n = normStep(s, i, errors);
    if (n) steps.push(n);
  }
  // Every cinematic shows real initialization progress before it ends.
  if (!steps.some((s) => s.type === 'progress')) {
    const ti = steps.findIndex((s) => s.type === 'transition');
    steps.splice(ti >= 0 ? ti : steps.length, 0, { type: 'progress', until: 'ready', sound: true, format: null });
    warnings.push('cinematic.progress_added');
  }
  if (steps.filter((s) => s.type === 'progress').length > 1) errors.push('cinematic.progress_once');
  const ti = steps.findIndex((s) => s.type === 'transition');
  if (ti === -1) { steps.push({ type: 'transition', style: 'fade', ms: 800 }); warnings.push('cinematic.transition_added'); }
  else if (ti !== steps.length - 1) errors.push('cinematic.transition_last');
  const decor = decorativeMs(steps);
  if (decor > MAX_DECOR_MS) errors.push('cinematic.too_long');
  return { ok: errors.length === 0, errors, warnings, cinematic: errors.length ? null : { style, steps, decorMs: decor } };
}

function normStep(s, i, errors) {
  if (!s || typeof s !== 'object' || !STEP_TYPES.includes(s.type)) { errors.push(`cinematic.step${i}.type`); return null; }
  switch (s.type) {
    case 'silence': return { type: 'silence', ms: num(s.ms, 0, 3000, 600) };
    case 'tone': return { type: 'tone', wave: WAVES.includes(s.wave) ? s.wave : 'square', hz: num(s.hz, 20, 8000, 880), ms: num(s.ms, 10, 1500, 160), gain: num(s.gain, 0, 1, 0.2), sweep_to: s.sweep_to === undefined ? null : num(s.sweep_to, 20, 8000, null), wait: s.wait !== false };
    case 'sound':
      if (!safeRelPath(s.src) || !/\.(ogg|mp3|wav)$/i.test(s.src)) { errors.push(`cinematic.step${i}.src`); return null; }
      return { type: 'sound', src: s.src, ms: num(s.ms, 0, 3000, 0), gain: num(s.gain, 0, 1, 0.6) };
    case 'cursor': return { type: 'cursor', ms: num(s.ms, 0, 2000, 500), blink_ms: num(s.blink_ms, 120, 1200, 480) };
    case 'print': {
      if (typeof s.text !== 'string' || s.text.length > 240) { errors.push(`cinematic.step${i}.text`); return null; }
      return { type: 'print', text: s.text, ...(typeof s.text_key === 'string' && /^[a-z0-9_.-]{1,120}$/.test(s.text_key) ? { text_key: s.text_key } : {}), cps: num(s.cps, 20, 4000, 160), sound: ['tick', 'none'].includes(s.sound) ? s.sound : 'tick', style: ['title', 'normal', 'dim'].includes(s.style) ? s.style : 'normal' };
    }
    case 'image':
      if (!safeRelPath(s.src) || !/\.(png|jpe?g|webp|svg|gif)$/i.test(s.src)) { errors.push(`cinematic.step${i}.src`); return null; }
      return { type: 'image', src: s.src, ms: num(s.ms, 0, 3000, 800), alt: typeof s.alt === 'string' ? s.alt.slice(0, 120) : '' };
    case 'clear': return { type: 'clear' };
    case 'progress': return { type: 'progress', until: s.until === 'settled' ? 'settled' : 'ready', sound: s.sound !== false, format: typeof s.format === 'string' && s.format.length <= 120 ? s.format : null };
    case 'log': return { type: 'log', lines: num(s.lines, 1, 12, 4) };
    case 'transition': return { type: 'transition', style: TRANSITIONS.includes(s.style) ? s.style : 'fade', ms: num(s.ms, 0, 2500, 1200) };
    default: return null;
  }
}

export function decorativeMs(steps) {
  let ms = 0;
  for (const s of steps) {
    if (s.type === 'silence' || s.type === 'cursor' || s.type === 'image') ms += s.ms;
    else if (s.type === 'tone' && s.wait) ms += s.ms;
    else if (s.type === 'sound') ms += s.ms;
    else if (s.type === 'print') ms += (s.text.length / s.cps) * 1000;
    else if (s.type === 'transition') ms += s.ms;
  }
  return Math.round(ms);
}
