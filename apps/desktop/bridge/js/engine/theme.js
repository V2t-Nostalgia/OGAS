// Applies a validated theme: CSS custom properties, celestial attributes,
// optional pack stylesheet and fonts. Notifies ambience and sound.

import { themeToCssVars, resolvePackUrl } from '../logic/packs.js';

export function createThemeEngine({ root = document.documentElement, onApply } = {}) {
  let current = null;
  const loadedFonts = new Set();

  async function apply(loaded) {
    if (!loaded || !loaded.ok) return false;
    const { pack, content: theme } = loaded;
    const vars = themeToCssVars(theme);
    for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
    root.dataset.celestial = theme.celestial.body;
    root.dataset.theme = pack.id;
    root.dataset.lightRadial = theme.light.radial ? '1' : '0';

    // Optional pack CSS (data only; scripts are never loaded from packs).
    let link = document.getElementById('pack-theme-css');
    if (theme.css) {
      const href = resolvePackUrl(pack.base_url, theme.css);
      if (!link) { link = document.createElement('link'); link.id = 'pack-theme-css'; link.rel = 'stylesheet'; document.head.appendChild(link); }
      if (link.getAttribute('href') !== href) link.setAttribute('href', href);
    } else if (link) link.remove();

    for (const f of theme.fonts || []) {
      const key = `${pack.id}:${f.family}:${f.src}`;
      if (loadedFonts.has(key)) continue;
      try {
        const face = new FontFace(f.family, `url("${resolvePackUrl(pack.base_url, f.src)}")`, { weight: f.weight, style: f.style });
        await face.load();
        document.fonts.add(face);
        loadedFonts.add(key);
        root.style.setProperty(`--font-${f.role}-pack`, `"${f.family}", `);
      } catch { /* font failed: system fallback stays */ }
    }
    current = loaded;
    if (onApply) onApply(theme, pack);
    return true;
  }

  return { apply, get current() { return current; } };
}

// Inline SVG markup for celestial icons (built with DOM APIs by callers).
export const CELESTIAL_ICON = {
  star: [['circle', { cx: 12, cy: 12, r: 3.2, fill: 'currentColor' }], ['path', { d: 'M12 2v5M12 17v5M2 12h5M17 12h5M5 5l3 3M16 16l3 3M19 5l-3 3M8 16l-3 3', stroke: 'currentColor', 'stroke-width': 1.2, 'stroke-linecap': 'round', fill: 'none', opacity: 0.8 }]],
  sun: [['circle', { cx: 12, cy: 12, r: 5, fill: 'currentColor' }], ['circle', { cx: 12, cy: 12, r: 8.5, fill: 'none', stroke: 'currentColor', 'stroke-width': 1, opacity: 0.45 }], ['circle', { cx: 12, cy: 12, r: 11, fill: 'none', stroke: 'currentColor', 'stroke-width': 0.6, opacity: 0.25 }]],
  blackhole: [['ellipse', { cx: 12, cy: 12, rx: 10.5, ry: 3.6, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4, opacity: 0.9 }], ['circle', { cx: 12, cy: 12, r: 4.4, fill: '#000', stroke: 'currentColor', 'stroke-width': 1.2 }]],
  ring: [['circle', { cx: 12, cy: 12, r: 7, fill: 'none', stroke: 'currentColor', 'stroke-width': 2 }]],
  dot: [['circle', { cx: 12, cy: 12, r: 5, fill: 'currentColor' }]],
};
