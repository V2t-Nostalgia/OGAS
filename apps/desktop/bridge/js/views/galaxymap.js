// Galaxy / empire map. Draws ONLY systems, lanes, ownership and fleets from
// bridge/galaxy (cached in ctx.galaxy). Renders on demand — no idle frames.

import { h } from '../core/dom.js';
import { fitTransform, worldToScreen, screenToWorld, zoomAt, panBy, zoomLimits, aggregateFleets, mapBounds } from '../logic/galaxy.js';
import { icon } from './icons.js';
import { stateBox, errorState } from './ui.js';

const STAR_TINT = {
  sc_b: '#b9d4ff', sc_a: '#dfe8ff', sc_f: '#fff6e0', sc_g: '#ffe9a8', sc_k: '#ffc07a', sc_m: '#ff8f6b',
  sc_black_hole: '#5b4a6e', sc_neutron_star: '#9ff3ff', sc_pulsar: '#9ff3ff', sc_t: '#c06a5a',
};

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}
function hueFor(id) { let x = (Number(id) + 7) * 2654435761 >>> 0; return x % 360; }

export function createGalaxyMap(ctx, opts = {}) {
  const { t } = ctx;
  const g = ctx.galaxy;
  const staticCv = h('canvas', { 'aria-hidden': 'true' });
  const dynCv = h('canvas', { 'aria-hidden': 'true' });
  const tip = h('div', { class: 'map-tip', hidden: true });
  const note = h('div', { class: 'map-note' });
  const legend = h('div', { class: 'map-legend' });
  const empty = h('div', { class: 'map-empty', hidden: true });
  const tools = h('div', { class: 'map-tools' },
    h('button', { class: 'icon-btn', type: 'button', title: t('map.zoom_in'), 'aria-label': t('map.zoom_in'), on: { click: () => zoomBy(1.4) } }, icon('plus')),
    h('button', { class: 'icon-btn', type: 'button', title: t('map.zoom_out'), 'aria-label': t('map.zoom_out'), on: { click: () => zoomBy(1 / 1.4) } }, icon('minus')),
    h('button', { class: 'icon-btn', type: 'button', title: t('map.fit'), 'aria-label': t('map.fit'), on: { click: () => fit(true) } }, icon('fit')),
    h('button', { class: 'icon-btn', type: 'button', title: t('map.labels'), 'aria-label': t('map.labels'), 'aria-pressed': 'true', on: { click: (e) => { labels = !labels; e.currentTarget.setAttribute('aria-pressed', String(labels)); draw(); } } }, icon('layers')));
  const wrap = h('div', { class: 'map-wrap grab', tabindex: 0, role: 'application', 'aria-label': opts.ariaLabel || t('map.aria') }, staticCv, dynCv, empty, note, tools, legend, tip);

  let W = 0, H = 0, dpr = 1;
  let view = null;           // transform
  let fitted = null;
  let userMoved = false;
  let lastRevision = -1;
  let labels = true;
  let hover = null;
  let selected = null;
  let pickMode = false;
  let overlay = opts.overlay || null;
  let highlight = new Set();
  let staticDirty = true;
  let raf = 0;
  let colors = null;
  let playerId = ctx.identity.country_id;

  function readColors() {
    colors = {
      ink: cssVar('--ink', '#e8f2ff'), ink2: cssVar('--ink-2', '#a8bcd6'), ink3: cssVar('--ink-3', '#7d93b0'),
      signal: cssVar('--signal', '#7cc8ff'), signal2: cssVar('--signal-2', '#b8f1ff'), alert: cssVar('--alert', '#ff6f7d'),
      caution: cssVar('--caution', '#f2c46d'), ok: cssVar('--ok', '#6fe3b0'), edge: cssVar('--edge', 'rgba(150,196,255,.16)'), void: cssVar('--void', '#02050b'),
      uncertain: cssVar('--uncertain', '#c7a7ff'),
    };
  }

  function resize() {
    const r = wrap.getBoundingClientRect();
    const nw = Math.max(1, Math.round(r.width)), nh = Math.max(1, Math.round(r.height));
    const ndpr = Math.min(2, window.devicePixelRatio || 1);
    if (nw === W && nh === H && ndpr === dpr) return;
    W = nw; H = nh; dpr = ndpr;
    for (const c of [staticCv, dynCv]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const geo = g.geometry;
    if (geo) {
      const prevFit = fitted;
      fitted = fitTransform(geo.bounds, W, H, 28);
      if (!userMoved || !view) view = fitted;
      else if (prevFit) { /* keep user transform */ }
    }
    staticDirty = true;
    draw();
  }

  function fit(sound) {
    const geo = g.geometry;
    if (!geo) return;
    fitted = fitTransform(geo.bounds, W, H, 28);
    view = fitted; userMoved = false; staticDirty = true; draw();
    if (sound) ctx.sound.play('tap');
  }

  function focusSystems(ids) {
    const pts = ids.map((id) => g.system(id)).filter(Boolean);
    if (!pts.length) return;
    const b = { min_x: Infinity, max_x: -Infinity, min_y: Infinity, max_y: -Infinity };
    for (const s of pts) { b.min_x = Math.min(b.min_x, s.x); b.max_x = Math.max(b.max_x, s.x); b.min_y = Math.min(b.min_y, s.y); b.max_y = Math.max(b.max_y, s.y); }
    const pad = Math.max(30, (b.max_x - b.min_x + b.max_y - b.min_y) * 0.25);
    b.min_x -= pad; b.max_x += pad; b.min_y -= pad; b.max_y += pad;
    view = fitTransform(b, W, H, 40);
    const lim = fitted ? zoomLimits(fitted) : { min: 0.01, max: 100 };
    if (view.scale > lim.max) view = zoomAt(view, lim.max / view.scale, W / 2, H / 2, lim);
    userMoved = true; staticDirty = true; draw();
  }

  function zoomBy(f, sx = W / 2, sy = H / 2) {
    if (!view) return;
    view = zoomAt(view, f, sx, sy, fitted ? zoomLimits(fitted) : undefined);
    userMoved = true; staticDirty = true; draw();
  }

  function draw() { if (!raf) raf = requestAnimationFrame(render); }

  function screenOf(id) {
    const s = g.system(id);
    if (!s || !view) return null;
    return worldToScreen(view, s.mx, s.my);
  }

  // ---- hologram rendering ----------------------------------------------------
  // Static layer (re-rendered only when the view transform or geometry changes):
  //   territory fields → hyperlane threads → glowing system points.
  // Dynamic layer (cheap, every data change): colonies/starbases, fleets, overlay,
  //   labels, hover/selection rings.
  const terrCv = document.createElement('canvas');
  const sprites = new Map();
  let spacingWorld = 20;

  function ownerKey(dyn) {
    if (!dyn || dyn.owner_country_id === null || dyn.owner_country_id === undefined) return null;
    if (dyn.owned_by_player || Number(dyn.owner_country_id) === Number(playerId)) return 'self';
    return String(dyn.owner_country_id);
  }

  function ownerColor(dyn, alpha = 1) {
    const key = ownerKey(dyn);
    if (!key) return null;
    if (key === 'self') return colors.signal;
    const c = g.country(dyn.owner_country_id);
    if (c && c.relation === 'at_war') return colors.alert;
    return `hsla(${hueFor(dyn.owner_country_id)}, 45%, 62%, ${alpha})`;
  }

  function glowSprite(color) {
    let s = sprites.get(color);
    if (s) return s;
    s = document.createElement('canvas');
    s.width = s.height = 48;
    const sg = s.getContext('2d');
    const grad = sg.createRadialGradient(24, 24, 0, 24, 24, 24);
    grad.addColorStop(0, withAlpha(color, 0.95));
    grad.addColorStop(0.18, withAlpha(color, 0.55));
    grad.addColorStop(0.45, withAlpha(color, 0.12));
    grad.addColorStop(1, withAlpha(color, 0));
    sg.fillStyle = grad;
    sg.fillRect(0, 0, 48, 48);
    sprites.set(color, s);
    return s;
  }

  function spacingPx() { return view ? view.scale * spacingWorld : 20; }

  // Territory: the union of discs around a country's systems, blurred into one
  // soft luminous field (rendered at half resolution to stay cheap).
  function renderTerritory(c, geo) {
    const k = 0.5;
    const tw = Math.max(1, Math.round(W * k)), th = Math.max(1, Math.round(H * k));
    if (terrCv.width !== tw || terrCv.height !== th) { terrCv.width = tw; terrCv.height = th; }
    const tc = terrCv.getContext('2d');
    const R = Math.max(7, Math.min(90, spacingPx() * 0.66));
    const groups = new Map();
    for (const s of geo.systems) {
      const key = ownerKey(g.dyn(s.id));
      if (!key) continue;
      const p = worldToScreen(view, s.mx, s.my);
      if (p.x < -R * 2 || p.y < -R * 2 || p.x > W + R * 2 || p.y > H + R * 2) continue;
      if (!groups.has(key)) groups.set(key, { pts: [], dyn: g.dyn(s.id) });
      groups.get(key).pts.push(p);
    }
    // others first, the player's own field on top
    const order = [...groups.keys()].sort((a, b) => (a === 'self') - (b === 'self'));
    for (const key of order) {
      const grp = groups.get(key);
      const self = key === 'self';
      const color = self ? colors.signal : ownerColor(grp.dyn, 1);
      tc.setTransform(1, 0, 0, 1, 0, 0);
      tc.globalCompositeOperation = 'source-over';
      tc.clearRect(0, 0, tw, th);
      tc.fillStyle = '#fff';
      tc.beginPath();
      for (const p of grp.pts) { tc.moveTo(p.x * k + R * k, p.y * k); tc.arc(p.x * k, p.y * k, R * k, 0, Math.PI * 2); }
      tc.fill();
      tc.globalCompositeOperation = 'source-in';
      tc.fillStyle = color;
      tc.fillRect(0, 0, tw, th);
      c.save();
      // soft field
      c.filter = `blur(${Math.round(R * 0.5)}px)`;
      c.globalAlpha = self ? 0.30 : 0.13;
      c.drawImage(terrCv, 0, 0, W, H);
      // faint plateau that reads as a border edge
      c.filter = `blur(${Math.max(1, Math.round(R * 0.08))}px)`;
      c.globalAlpha = self ? 0.07 : 0.035;
      c.drawImage(terrCv, 0, 0, W, H);
      c.restore();
    }
    tc.globalCompositeOperation = 'source-over';
  }

  function renderStatic() {
    const geo = g.geometry;
    const c = staticCv.getContext('2d');
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, W, H);
    if (!geo || !view) return;
    renderTerritory(c, geo);
    // hyperlanes as faint luminous threads; brighter inside the player's territory
    const own = [], other = [];
    for (const [a, b] of geo.hyperlanes) {
      const sa = g.system(a), sb = g.system(b);
      if (!sa || !sb) continue;
      const da = g.dyn(a), db = g.dyn(b);
      (ownerKey(da) === 'self' && ownerKey(db) === 'self' ? own : other).push([worldToScreen(view, sa.mx, sa.my), worldToScreen(view, sb.mx, sb.my)]);
    }
    c.lineCap = 'round';
    const stroke = (list, color, width, alpha) => {
      if (!list.length) return;
      c.strokeStyle = color; c.lineWidth = width; c.globalAlpha = alpha;
      c.beginPath();
      for (const [pa, pb] of list) { c.moveTo(pa.x, pa.y); c.lineTo(pb.x, pb.y); }
      c.stroke();
    };
    stroke(other, colors.ink2, 3, 0.05);
    stroke(other, colors.ink2, 0.8, 0.26);
    stroke(own, colors.signal, 4, 0.09);
    stroke(own, colors.signal2, 1, 0.5);
    c.globalAlpha = 1;
    // systems: glowing points tinted by star class with a brighter core
    const dot = Math.max(1.1, Math.min(3, view.scale * 1.2));
    for (const s of geo.systems) {
      const p = worldToScreen(view, s.mx, s.my);
      if (p.x < -12 || p.y < -12 || p.x > W + 12 || p.y > H + 12) continue;
      const d = g.dyn(s.id);
      const tint = STAR_TINT[s.star_class] || (s.star_class && s.star_class.startsWith('sc_binary') ? '#fff0d0' : colors.ink2);
      const dim = d && d.surveyed === false ? 0.45 : 1;
      const size = dot * 8;
      c.globalAlpha = 0.75 * dim;
      c.drawImage(glowSprite(tint), p.x - size / 2, p.y - size / 2, size, size);
      c.globalAlpha = 0.95 * dim;
      c.fillStyle = s.star_class === 'sc_black_hole' ? '#000' : '#fffaf2';
      c.beginPath(); c.arc(p.x, p.y, Math.max(0.7, dot * 0.55), 0, Math.PI * 2); c.fill();
      if (s.star_class === 'sc_black_hole') { c.strokeStyle = colors.caution; c.lineWidth = 0.8; c.globalAlpha = 0.8; c.beginPath(); c.arc(p.x, p.y, dot + 1.4, 0, Math.PI * 2); c.stroke(); }
    }
    c.globalAlpha = 1;
  }

  function withAlpha(col, a) {
    const m = /^#([0-9a-f]{6})/i.exec(col);
    if (m) { const n = parseInt(m[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; }
    const s = /^#([0-9a-f]{3})$/i.exec(col);
    if (s) { const [r, gg, b] = s[1].split('').map((x) => parseInt(x + x, 16)); return `rgba(${r},${gg},${b},${a})`; }
    const f = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i.exec(col);
    if (f) return `rgba(${f[1]},${f[2]},${f[3]},${a})`;
    const hsl = /^hsla?\(([^,]+),([^,]+),([^,)]+)/i.exec(col);
    if (hsl) return `hsla(${hsl[1]},${hsl[2]},${hsl[3]},${a})`;
    return col;
  }

  function renderDynamic() {
    const c = dynCv.getContext('2d');
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, W, H);
    const geo = g.geometry;
    if (!geo || !view) return;
    const dyn = g.dynamic;
    const dot = Math.max(1.1, Math.min(3, view.scale * 1.2));
    // colonies & starbases: light marks, never heavier than the star itself
    for (const s of (dyn && dyn.systems) || []) {
      if (!s.colonies && !s.starbase) continue;
      const p = screenOf(s.id);
      if (!p) continue;
      const col = ownerColor(s) || colors.ink2;
      if (s.starbase) {
        c.strokeStyle = col; c.globalAlpha = 0.42; c.lineWidth = 0.75;
        const r = dot + 3;
        c.beginPath(); c.moveTo(p.x, p.y - r); c.lineTo(p.x + r, p.y); c.lineTo(p.x, p.y + r); c.lineTo(p.x - r, p.y); c.closePath(); c.stroke();
      }
      if (s.colonies) { c.strokeStyle = col; c.globalAlpha = 0.8; c.lineWidth = 1; c.beginPath(); c.arc(p.x, p.y, dot + 1.2, 0, Math.PI * 2); c.stroke(); }
      c.globalAlpha = 1;
    }
    // highlighted systems (e.g. attention refs)
    for (const id of highlight) {
      const p = screenOf(id);
      if (!p) continue;
      c.strokeStyle = colors.caution; c.lineWidth = 1.2;
      c.beginPath(); c.arc(p.x, p.y, dot + 7, 0, Math.PI * 2); c.stroke();
    }
    // fleets
    if (opts.showFleets !== false && dyn) {
      const agg = aggregateFleets(dyn.fleets || [], playerId);
      for (const f of dyn.fleets || []) {
        if (!f.in_transit || f.target_system_id === null || f.target_system_id === undefined) continue;
        const a = screenOf(f.system_id), b = screenOf(f.target_system_id);
        if (!a || !b) continue;
        c.setLineDash([3, 4]);
        c.strokeStyle = f.hostile ? colors.alert : colors.signal2;
        c.globalAlpha = 0.7; c.lineWidth = 1;
        c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(b.x, b.y); c.stroke();
        c.setLineDash([]); c.globalAlpha = 1;
      }
      for (const [sid, a] of agg) {
        const p = screenOf(sid);
        if (!p) continue;
        const ownMil = a.own.filter((f) => f.kind !== 'civilian');
        if (ownMil.length) chevron(c, p.x + dot + 5, p.y - dot - 5, colors.signal2, ownMil.length, opts.emphasizeMilitary);
        else if (a.own.length) { c.fillStyle = colors.ink3; c.beginPath(); c.arc(p.x + dot + 4, p.y - dot - 3, 1.6, 0, Math.PI * 2); c.fill(); }
        if (a.hostile.length) triangle(c, p.x - dot - 6, p.y - dot - 5, colors.alert, a.hostile.length, opts.emphasizeMilitary);
        if (a.other.length && !a.hostile.length) { c.fillStyle = colors.ink2; c.globalAlpha = 0.7; c.beginPath(); c.arc(p.x - dot - 4, p.y - dot - 3, 1.6, 0, Math.PI * 2); c.fill(); c.globalAlpha = 1; }
      }
    }
    if (overlay) { c.save(); overlay(c, screenOf, { view, W, H, colors, dot, withAlpha }); c.restore(); }
    // labels
    if (labels) drawLabels(c, geo, dot);
    // hover/selected rings
    for (const [id, col, w] of [[selected, colors.signal2, 1.6], [hover, colors.ink, 1]]) {
      if (id === null || id === undefined) continue;
      const p = screenOf(id);
      if (!p) continue;
      c.strokeStyle = col; c.lineWidth = w;
      c.beginPath(); c.arc(p.x, p.y, dot + 5, 0, Math.PI * 2); c.stroke();
    }
  }

  function chevron(c, x, y, col, n, big) {
    const s = big ? 5.5 : 4.2;
    c.fillStyle = col; c.strokeStyle = 'rgba(0,0,0,.6)'; c.lineWidth = 1;
    c.beginPath(); c.moveTo(x - s, y + s * 0.6); c.lineTo(x, y - s * 0.7); c.lineTo(x + s, y + s * 0.6); c.lineTo(x, y + s * 0.1); c.closePath(); c.stroke(); c.fill();
    if (n > 1) { c.font = `600 ${big ? 10 : 9}px ${cssVar('--font-mono', 'monospace')}`; c.fillStyle = col; c.fillText(String(n), x + s + 1.5, y + 3); }
  }
  function triangle(c, x, y, col, n, big) {
    const s = big ? 5.5 : 4.4;
    c.fillStyle = col; c.strokeStyle = 'rgba(0,0,0,.6)'; c.lineWidth = 1;
    c.beginPath(); c.moveTo(x, y + s); c.lineTo(x - s, y - s * 0.7); c.lineTo(x + s, y - s * 0.7); c.closePath(); c.stroke(); c.fill();
    if (n > 1) { c.font = `600 ${big ? 10 : 9}px ${cssVar('--font-mono', 'monospace')}`; c.textAlign = 'right'; c.fillText(String(n), x - s - 1.5, y + 3); c.textAlign = 'left'; }
  }

  // Labels: small spaced capitals; placement rejects any label whose measured
  // box would overlap an already placed one (owned/important systems first).
  function drawLabels(c, geo, dot) {
    const font = cssVar('--font-display', 'sans-serif');
    const sp = spacingPx();
    const zoomedIn = sp > 30;
    c.font = `600 9.5px ${font}`;
    c.textBaseline = 'middle';
    if ('letterSpacing' in c) c.letterSpacing = '1.4px';
    const placed = [];
    const overlaps = (r) => placed.some((q) => r.x < q.x + q.w && r.x + r.w > q.x && r.y < q.y + q.h && r.y + r.h > q.y);
    const rank = (s) => (s.id === selected ? 4 : 0) + (highlight.has(s.id) ? 3 : 0) + (g.dyn(s.id)?.owned_by_player ? 2 : 0);
    const ordered = [...geo.systems].sort((a, b) => rank(b) - rank(a));
    for (const s of ordered) {
      if (!s.name) continue;
      const d = g.dyn(s.id);
      const own = d && d.owned_by_player;
      const important = rank(s) > 0;
      if (!zoomedIn && !(important && sp > 12)) continue;
      const p = worldToScreen(view, s.mx, s.my);
      if (p.x < 0 || p.y < 0 || p.x > W || p.y > H) continue;
      const text = String(s.name).toUpperCase();
      const w = c.measureText(text).width;
      const r = { x: p.x + dot + 4, y: p.y - 6, w: w + 2, h: 12 };
      if (r.x + r.w > W - 4) { r.x = p.x - dot - 4 - r.w; }
      if (overlaps(r)) continue;
      placed.push(r);
      c.fillStyle = own ? colors.signal2 : colors.ink3;
      c.globalAlpha = own ? 0.92 : 0.7;
      c.shadowColor = 'rgba(0,0,0,.85)'; c.shadowBlur = 4;
      c.fillText(text, r.x, p.y + 0.5);
      c.shadowBlur = 0;
    }
    if ('letterSpacing' in c) c.letterSpacing = '0px';
    c.globalAlpha = 1;
  }

  function render() {
    raf = 0;
    if (!colors) readColors();
    if (staticDirty) { renderStatic(); staticDirty = false; }
    renderDynamic();
  }

  // --- interaction ------------------------------------------------------------
  let drag = null;
  wrap.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('.map-tools')) return;
    wrap.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, moved: false };
    if (!pickMode) wrap.classList.add('grabbing');
  });
  wrap.addEventListener('pointermove', (e) => {
    const r = wrap.getBoundingClientRect();
    const sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      if (drag.moved && view) { view = panBy(view, dx, dy); drag.x = e.clientX; drag.y = e.clientY; userMoved = true; staticDirty = true; tip.hidden = true; draw(); return; }
    }
    const s = nearestAt(sx, sy);
    const id = s ? s.id : null;
    if (id !== hover) { hover = id; draw(); showTip(s, sx, sy); }
    else if (s) positionTip(sx, sy);
  });
  wrap.addEventListener('pointerleave', () => { hover = null; tip.hidden = true; draw(); });
  wrap.addEventListener('pointerup', (e) => {
    wrap.classList.remove('grabbing');
    const d = drag; drag = null;
    if (!d || d.moved) return;
    const r = wrap.getBoundingClientRect();
    const s = nearestAt(e.clientX - r.left, e.clientY - r.top);
    if (pickMode && opts.onPick) { if (s) opts.onPick(s.id, e); return; }
    selected = s ? s.id : null;
    draw();
    if (opts.onSelect) opts.onSelect(selected, e);
  });
  wrap.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = wrap.getBoundingClientRect();
    zoomBy(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  wrap.addEventListener('keydown', (e) => {
    if (!view) return;
    const step = 60;
    const map = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (map[e.key]) { view = panBy(view, ...map[e.key]); userMoved = true; staticDirty = true; draw(); e.preventDefault(); }
    else if (e.key === '+' || e.key === '=') { zoomBy(1.3); e.preventDefault(); }
    else if (e.key === '-' || e.key === '_') { zoomBy(1 / 1.3); e.preventDefault(); }
    else if (e.key === '0') { fit(); e.preventDefault(); }
  });

  function nearestAt(sx, sy) {
    if (!view || !g.geometry) return null;
    const w = screenToWorld(view, sx, sy);
    return g.nearest(w.x, w.y, 12 / view.scale);
  }

  function showTip(s, sx, sy) {
    if (!s) { tip.hidden = true; return; }
    const d = g.dyn(s.id) || {};
    const owner = d.owner_country_id !== null && d.owner_country_id !== undefined ? (g.country(d.owner_country_id) || { name: `#${d.owner_country_id}` }) : null;
    const fleets = ((g.dynamic && g.dynamic.fleets) || []).filter((f) => Number(f.system_id) === s.id);
    const own = fleets.filter((f) => !f.hostile && Number(f.owner_country_id) === Number(playerId));
    const hostile = fleets.filter((f) => f.hostile);
    tip.replaceChildren(
      h('div', { class: 't' }, s.name || `#${s.id}`),
      h('div', { class: 'dim tiny' }, s.star_class ? s.star_class.replace(/^sc_/, '').replace(/_/g, ' ') : t('map.star_unknown')),
      h('div', { class: 'tiny' }, owner ? `${t('map.owner')}: ${owner.name}${d.owned_by_player ? ` (${t('map.you')})` : ''}` : t('map.unclaimed')),
      d.surveyed === false ? h('div', { class: 'tiny dim' }, t('map.unsurveyed')) : null,
      d.colonies ? h('div', { class: 'tiny' }, `${t('map.colonies')}: ${d.colonies}`) : null,
      d.starbase ? h('div', { class: 'tiny' }, t('map.starbase')) : null,
      own.length ? h('div', { class: 'tiny', style: { color: 'var(--signal-2)' } }, `${t('map.own_fleets')}: ${own.map((f) => f.name || f.fleet_id).join(', ')}`) : null,
      hostile.length ? h('div', { class: 'tiny', style: { color: 'var(--alert)' } }, `${t('map.hostile_fleets')}: ${hostile.length}`) : null);
    tip.hidden = false;
    positionTip(sx, sy);
  }
  function positionTip(sx, sy) {
    const tw = tip.offsetWidth || 160, th = tip.offsetHeight || 60;
    tip.style.left = `${Math.min(W - tw - 6, sx + 14)}px`;
    tip.style.top = `${Math.min(H - th - 6, Math.max(4, sy - th - 10))}px`;
  }

  // --- data ------------------------------------------------------------------------
  function sync() {
    const gs = ctx.store.get('galaxy');
    const geo = g.geometry;
    if (!geo) {
      empty.hidden = false;
      empty.replaceChildren(gs && gs.error ? errorState(t, gs.error, t('map.galaxy_unavailable')) : stateBox('loading', t('state.loading'), t('map.loading')));
      note.textContent = '';
      staticDirty = true; draw();
      return;
    }
    if (!geo.systems.length) {
      empty.hidden = false;
      empty.replaceChildren(stateBox('empty', null, t('map.no_systems')));
    } else empty.hidden = true;
    if (g.revision !== lastRevision) {
      lastRevision = g.revision;
      const mb = mapBounds(geo.bounds);
      spacingWorld = mb ? Math.sqrt(((mb.maxX - mb.minX + 1) * (mb.maxY - mb.minY + 1)) / Math.max(1, geo.systems.length)) : 20;
      fitted = W ? fitTransform(geo.bounds, W, H, 28) : null;
      if (!userMoved || !view) view = fitted;
      staticDirty = true;
    } else if (gs && gs.changes && gs.changes.systems && gs.changes.systems.size) {
      staticDirty = true; // ownership halos live on the static layer
    }
    const known = geo.systems.length;
    note.textContent = `${t('map.known_only', { n: known })}${g.meta.game_date ? ` · ${g.meta.game_date}` : ''}${gs && gs.error ? ` · ${t('state.stale')}` : ''}`;
    renderLegend();
    draw();
  }

  function renderLegend() {
    legend.replaceChildren(
      h('span', null, h('i', { style: { background: 'var(--signal)' } }), t('map.l_own')),
      h('span', null, h('i', { style: { background: 'hsl(200 45% 62%)' } }), t('map.l_other')),
      h('span', null, h('i', { style: { background: 'var(--alert)' } }), t('map.l_war')),
      h('span', null, '▲ ', t('map.l_fleet')),
      h('span', { style: { color: 'var(--alert)' } }, '▼ ', t('map.l_hostile')));
  }

  const unsub = ctx.store.on('galaxy', sync);
  const unsubTheme = ctx.onTheme ? ctx.onTheme(() => { colors = null; sprites.clear(); staticDirty = true; draw(); }) : null;
  const ro = new ResizeObserver(() => resize());
  ro.observe(wrap);
  sync();

  return {
    el: wrap,
    redraw: () => draw(),
    setOverlay(fn) { overlay = fn; draw(); },
    setPickMode(v) { pickMode = !!v; wrap.classList.toggle('pick', pickMode); wrap.classList.toggle('grab', !pickMode); },
    setSelected(id) { selected = id; draw(); },
    setHighlight(ids) { highlight = new Set((ids || []).map(Number)); staticDirty = true; draw(); },
    setEmphasis(mil) { opts.emphasizeMilitary = !!mil; draw(); },
    focusSystems,
    fit,
    // Client coordinates of a system (automation and keyboard affordances).
    screenPoint(id) { const p = screenOf(id); if (!p) return null; const r = wrap.getBoundingClientRect(); return { x: r.left + p.x, y: r.top + p.y }; },
    destroy() { unsub(); if (unsubTheme) unsubTheme(); ro.disconnect(); },
  };
}
