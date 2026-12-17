// Galaxy / empire map. Draws ONLY systems, lanes, ownership and fleets from
// bridge/galaxy (cached in ctx.galaxy). Renders on demand — no idle frames.

import { h } from '../core/dom.js';
import { fitTransform, worldToScreen, screenToWorld, centeredTransform, zoomAt, panBy, zoomLimits, splitForces, aggregateFleets, fleetTracks, mapBounds } from '../logic/galaxy.js';
import { territoryFields, mapDetailLevel, labelPriority, labelBox } from '../logic/territory.js';
import { icon } from './icons.js';
import { stateBox, errorState } from './ui.js';

// Overview and Military draw the same normalized geometry in independent views.
// Only world-space paths are shared. A new geometry releases the old entry.
const pathsByGeometry = new WeakMap();

const STAR_TINT = {
  sc_b: '#b9d4ff', sc_a: '#dfe8ff', sc_f: '#fff6e0', sc_g: '#ffe9a8', sc_k: '#ffc07a', sc_m: '#ff8f6b',
  sc_black_hole: '#5b4a6e', sc_neutron_star: '#9ff3ff', sc_pulsar: '#9ff3ff', sc_t: '#c06a5a',
};

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}
function hueFor(id) { let x = (Number(id) + 7) * 2654435761 >>> 0; return x % 360; }

export function surveyLabel(t, status) {
  if (status === 'surveyed') return t('map.surveyed');
  return t(status === 'partial' ? 'map.survey_partial' : 'map.survey_unknown');
}

export function createGalaxyMap(ctx, opts = {}) {
  const { t } = ctx;
  let g = ctx.galaxy;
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
    h('button', { class: 'icon-btn', type: 'button', title: t('map.labels'), 'aria-label': t('map.labels'), 'aria-pressed': 'true', on: { click: (e) => { labels = !labels; e.currentTarget.setAttribute('aria-pressed', String(labels)); draw(); } } }, icon('layers')),
    opts.expansionButton, opts.chartButton);
  const wrap = h('div', { class: 'map-wrap grab', tabindex: 0, role: 'application', 'aria-label': opts.ariaLabel || t('map.aria') }, staticCv, dynCv, empty, note, tools, legend, tip);

  let W = 0, H = 0, dpr = 1;
  let view = null;           // transform
  let fitted = null;
  let userMoved = false;
  let lastRevision = -1;
  let lastEmptySig = null;
  let lastLegendLocale = null;
  let labels = true;
  let hover = null;
  let hoverAt = null;
  let tipSig = null;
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
    if (!r.width || !r.height) return;
    const nw = Math.max(1, Math.round(r.width)), nh = Math.max(1, Math.round(r.height));
    const ndpr = Math.min(2, window.devicePixelRatio || 1);
    if (nw === W && nh === H && ndpr === dpr) return;
    const center = userMoved && view && fitted ? screenToWorld(view, W / 2, H / 2) : null;
    const zoom = center ? view.scale / fitted.scale : 1;
    W = nw; H = nh; dpr = ndpr;
    for (const c of [staticCv, dynCv]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const geo = g.geometry;
    if (geo) {
      fitted = fitTransform(geo.bounds, W, H, 28);
      view = center ? centeredTransform(center, fitted.scale * zoom, W, H) : fitted;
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
    // A route can focus the theatre before ResizeObserver delivers its first frame.
    resize();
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
  const sprites = new Map();
  let spacingWorld = 20;
  let fleetCache;
  let labelCache;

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

  function detailLevel() {
    return view && fitted ? mapDetailLevel(view.scale * spacingWorld, view.scale / fitted.scale) : 'panorama';
  }

  function preparePaths(geo) {
    let cached = pathsByGeometry.get(geo);
    if (cached && cached.dynamic === g.dynamic && cached.playerId === playerId) return cached;
    const owners = new Map(geo.systems.map(s => [s.id, ownerKey(g.dyn(s.id))]));
    const signature = [...owners.values()].join(',');
    if (cached?.signature !== signature) {
      const { fields, step } = territoryFields(geo.systems, geo.hyperlanes, id => owners.get(id), spacingWorld);
      const own = new Path2D(), other = new Path2D();
      for (const [a, b] of geo.hyperlanes) {
        const sa = g.system(a), sb = g.system(b);
        if (!sa || !sb) continue;
        const lane = owners.get(a) === 'self' && owners.get(b) === 'self' ? own : other;
        lane.moveTo(sa.mx, sa.my);
        lane.lineTo(sb.mx, sb.my);
      }
      cached = { signature, paths: new Map(), own, other };
      for (const [key, { cells, edges }] of fields) {
        const field = new Path2D(), border = new Path2D();
        for (const [x, y] of cells) field.rect(x, y, step, step);
        for (const [ax, ay, bx, by] of edges) {
          border.moveTo(ax, ay);
          border.lineTo(bx, by);
        }
        cached.paths.set(key, { field, border });
      }
      pathsByGeometry.set(geo, cached);
    }
    cached.dynamic = g.dynamic;
    cached.playerId = playerId;
    return cached;
  }

  function renderTerritory(c, geo, level) {
    const territoryCache = preparePaths(geo);
    c.save();
    c.translate(view.tx, view.ty);
    c.scale(view.scale, view.scale);
    c.lineCap = 'square';
    c.lineWidth = 0.85 / view.scale;
    for (const [key, { field, border }] of territoryCache.paths) {
      const self = key === 'self';
      c.fillStyle = c.strokeStyle = self ? colors.signal : ownerColor({ owner_country_id: Number(key) });
      c.globalAlpha = self ? 0.17 : 0.09;
      c.fill(field);
      c.globalAlpha = self ? 0.74 : 0.66;
      c.stroke(border);
    }
    // Lane paths use the same world transform. Widths stay in screen pixels.
    c.lineCap = 'round';
    const stroke = (path, color, width, alpha) => {
      c.strokeStyle = color; c.lineWidth = width / view.scale; c.globalAlpha = alpha;
      c.stroke(path);
    };
    const { own, other } = territoryCache;
    if (level === 'panorama') {
      stroke(other, colors.ink2, 0.8, 0.14);
      stroke(own, colors.signal2, 1, 0.34);
    } else {
      stroke(other, colors.ink2, 3, 0.05);
      stroke(other, colors.ink2, 0.8, 0.26);
      stroke(own, colors.signal, 4, 0.09);
      stroke(own, colors.signal2, 1, 0.5);
    }
    c.restore();
  }

  function renderStatic() {
    const geo = g.geometry;
    const c = staticCv.getContext('2d');
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, W, H);
    if (!geo || !view) return;
    renderTerritory(c, geo, detailLevel());
    c.globalAlpha = 1;
    // systems: glowing points tinted by star class with a brighter core
    const dot = Math.max(1.1, Math.min(3, view.scale * 1.2));
    for (const s of geo.systems) {
      const p = worldToScreen(view, s.mx, s.my);
      if (p.x < -12 || p.y < -12 || p.x > W + 12 || p.y > H + 12) continue;
      const d = g.dyn(s.id);
      const tint = STAR_TINT[s.star_class] || (s.star_class && s.star_class.startsWith('sc_binary') ? '#fff0d0' : colors.ink2);
      const dim = s.charted_only ? 0.32 : d && !d.owned_by_player && d.survey_status !== 'surveyed' ? 0.45 : 1;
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
    const level = detailLevel();
    // colonies & starbases: light marks, never heavier than the star itself
    for (const s of (dyn && dyn.systems) || []) {
      if (level === 'panorama' && s.id !== selected) continue;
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
    if (fleetCache?.geometry !== geo || fleetCache.dynamic !== dyn) {
      const groups = aggregateFleets(opts.showFleets !== false ? dyn?.fleets : [], playerId);
      fleetCache = { geometry: geo, dynamic: dyn, groups };
    }
    const agg = fleetCache.groups;
    const markers = [];
    if (opts.showFleets !== false && dyn) {
      c.save();
      c.lineWidth = 1;
      c.globalAlpha = selected == null ? 0.55 : 0.95;
      if (fleetCache.selected !== selected || fleetCache.level !== level) {
        fleetCache.tracks = fleetTracks(dyn.fleets || [], g.adjacency, selected, level);
        fleetCache.selected = selected;
        fleetCache.level = level;
      }
      for (const track of fleetCache.tracks) {
        const a = screenOf(track.from), b = screenOf(track.to);
        if (!a || !b) continue;
        c.strokeStyle = track.hostile ? colors.alert : colors.signal2;
        if (track.directionOnly) {
          c.setLineDash([]);
          directionMark(c, a, b, dot);
        } else {
          c.setLineDash([3, 4]);
          c.beginPath();
          c.moveTo(a.x, a.y); c.lineTo(b.x, b.y);
          c.stroke();
        }
      }
      c.restore();
      const markerWidth = n => 13 + (n > 1 ? String(n).length * 8 : 0);
      for (const [sid, a] of agg) {
        const p = screenOf(sid);
        if (!p) continue;
        if (level === 'panorama' && sid !== selected && !a.major && !a.hostile.length) continue;
        if (a.militaryCount) {
          markers.push({ x: p.x + dot, y: p.y - dot - 13, w: markerWidth(a.militaryCount), h: 15 });
          chevron(c, p.x + dot + 5, p.y - dot - 5, colors.signal2, a.militaryCount, opts.emphasizeMilitary);
        }
        else if (a.own.length) { c.fillStyle = colors.ink3; c.beginPath(); c.arc(p.x + dot + 4, p.y - dot - 3, 1.6, 0, Math.PI * 2); c.fill(); }
        if (a.hostile.length) {
          const w = markerWidth(a.hostile.length);
          markers.push({ x: p.x - dot - w, y: p.y - dot - 13, w, h: 15 });
          triangle(c, p.x - dot - 6, p.y - dot - 5, colors.alert, a.hostile.length, opts.emphasizeMilitary);
        }
        if (a.other.length && !a.hostile.length) { c.fillStyle = colors.ink2; c.globalAlpha = 0.7; c.beginPath(); c.arc(p.x - dot - 4, p.y - dot - 3, 1.6, 0, Math.PI * 2); c.fill(); c.globalAlpha = 1; }
      }
    }
    if (overlay) { c.save(); overlay(c, screenOf, { view, W, H, colors, dot, withAlpha }); c.restore(); }
    // labels
    if (labels) drawLabels(c, geo, dot, level, agg, markers);
    // hover/selected rings
    for (const [id, col, w] of [[selected, colors.signal2, 1.6], [hover, colors.ink, 1]]) {
      if (id === null || id === undefined) continue;
      const p = screenOf(id);
      if (!p) continue;
      c.strokeStyle = col; c.lineWidth = w;
      c.beginPath(); c.arc(p.x, p.y, dot + 5, 0, Math.PI * 2); c.stroke();
    }
  }

  function directionMark(c, a, b, dot) {
    const dx = b.x - a.x, dy = b.y - a.y;
    const length = Math.hypot(dx, dy);
    if (length < 1) return;
    const ux = dx / length, uy = dy / length;
    const distance = dot + 10;
    const x = a.x + ux * distance, y = a.y + uy * distance;
    c.beginPath();
    c.moveTo(x - ux * 4 - uy * 2.5, y - uy * 4 + ux * 2.5);
    c.lineTo(x, y);
    c.lineTo(x - ux * 4 + uy * 2.5, y - uy * 4 - ux * 2.5);
    c.stroke();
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

  function drawLabels(c, geo, dot, level, fleets, occupied) {
    const font = cssVar('--font-display', 'sans-serif');
    if (labelCache?.geometry !== geo || labelCache.dynamic !== g.dynamic ||
        labelCache.selected !== selected || labelCache.highlight !== highlight || labelCache.font !== font) {
      const ordered = geo.systems.filter(s => s.name).map(s => {
        const d = g.dyn(s.id);
        const group = fleets.get(s.id);
        const war = d?.owner_country_id != null && g.country(d.owner_country_id)?.relation === 'at_war';
        const threat = war || !!group?.hostile.length;
        const own = d?.owned_by_player;
        const rank = labelPriority({ selected: s.id === selected, highlighted: highlight.has(s.id),
          owned: own, colonies: d?.colonies, starbase: d?.starbase, threat, major: group?.major, chartedOnly: s.charted_only });
        return { s, rank, own, threat, widths: {} };
      }).sort((a, b) => b.rank - a.rank);
      labelCache = { geometry: geo, dynamic: g.dynamic, selected, highlight, font, ordered };
    }
    const stars = [];
    for (const el of [tools, note, legend]) {
      occupied.push({ x: el.offsetLeft, y: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight });
    }
    // Ordinary labels avoid all visible stars, including those without room for text.
    const candidates = [];
    for (const label of labelCache.ordered) {
      const { s, rank } = label;
      const p = worldToScreen(view, s.mx, s.my);
      if (p.x < 0 || p.y < 0 || p.x > W || p.y > H) continue;
      stars.push({ x: p.x - 3, y: p.y - 3, w: 6, h: 6 });
      if (level === 'panorama' && rank < 4) continue;
      if (level === 'region' && rank < 3 && (s.charted_only || view.scale * spacingWorld < 38)) continue;
      candidates.push({ label, p });
    }
    c.save();
    c.textBaseline = 'middle';
    c.strokeStyle = colors.void;
    c.lineWidth = 3;
    c.lineJoin = 'round';
    const bounds = { w: W, h: H };
    let ordinary = false;
    for (const { label, p } of candidates) {
      const { s, rank, own, threat, widths } = label;
      if (!ordinary && rank < 3) {
        occupied.push(...stars);
        ordinary = true;
      }
      const active = s.id === selected;
      const size = active ? 14 : level === 'local' ? 13 : 12;
      c.font = (rank >= 3 ? '600 ' : '500 ') + size + 'px ' + font;
      const width = widths[size] ??= c.measureText(s.name).width;
      const box = labelBox(p, width, dot + (active ? 7 : 4), bounds, occupied, active);
      if (!box) continue;
      const margin = level === 'region' ? 6 : 2;
      occupied.push({ x: box.x - margin, y: box.y - margin, w: box.w + 2 * margin, h: box.h + 2 * margin });
      const x = box.x + 4, y = box.y + box.h / 2;
      c.fillStyle = active ? colors.ink : threat ? colors.alert : own || rank >= 4 ? colors.signal2 : colors.ink2;
      c.strokeText(s.name, x, y);
      c.fillText(s.name, x, y);
    }
    c.restore();
  }

  function render() {
    raf = 0;
    wrap.dataset.detailLevel = detailLevel();
    if (!colors) readColors();
    if (staticDirty) { renderStatic(); staticDirty = false; }
    renderDynamic();
  }

  // --- interaction ------------------------------------------------------------
  const selection = h('div',{hidden:true});
  if(opts.selectBox){
    Object.assign(selection.style,{position:'absolute',pointerEvents:'none',border:'1px solid currentColor',background:'#5bf2'});
    wrap.appendChild(selection);
  }
  let drag = null;
  wrap.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('.map-tools')) return;
    wrap.setPointerCapture(e.pointerId);
    const r = wrap.getBoundingClientRect();
    const hit = opts.draggable && nearestAt(e.clientX - r.left, e.clientY - r.top);
    drag = { x: e.clientX, y: e.clientY, moved: false, box: e.shiftKey && opts.selectBox,
      waypoint: hit && opts.draggable(hit.id) ? hit.id : null };
    if (!pickMode) wrap.classList.add('grabbing');
  });
  wrap.addEventListener('pointermove', (e) => {
    const r = wrap.getBoundingClientRect();
    const sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      if (drag.moved && drag.box) {
        selection.hidden=false;
        Object.assign(selection.style,{left:Math.min(sx,drag.x-r.left)+'px',top:Math.min(sy,drag.y-r.top)+'px',
          width:Math.abs(dx)+'px',height:Math.abs(dy)+'px'});
        return;
      }
      if (drag.moved && drag.waypoint != null) {
        hover = nearestAt(sx, sy)?.id ?? null;
        tip.hidden = true;
        draw();
        return;
      }
      if (drag.moved && view) { view = panBy(view, dx, dy); drag.x = e.clientX; drag.y = e.clientY; userMoved = true; staticDirty = true; hover = null; tip.hidden = true; draw(); return; }
    }
    const s = nearestAt(sx, sy);
    const id = s ? s.id : null;
    if (id !== hover) { hover = id; draw(); showTip(s, sx, sy); }
    else if (s) positionTip(sx, sy);
    if (s) hoverAt = [sx, sy];
  });
  wrap.addEventListener('pointerleave', () => { hover = null; tip.hidden = true; draw(); });
  wrap.addEventListener('pointercancel', () => { drag = null; selection.hidden=true; wrap.classList.remove('grabbing'); });
  wrap.addEventListener('pointerup', (e) => {
    wrap.classList.remove('grabbing');
    const d = drag; drag = null;
    if (!d) return;
    const r = wrap.getBoundingClientRect();
    const s = nearestAt(e.clientX - r.left, e.clientY - r.top);
    if (d.moved) {
      if(d.box){
        selection.hidden=true;
        d.box(id=>{
          const p=screenOf(id);
          if(!p)return false;
          const x=p.x+r.left,y=p.y+r.top;
          return (x-d.x)*(x-e.clientX)<=0 && (y-d.y)*(y-e.clientY)<=0;
        });
        return;
      }
      if (d.waypoint != null && s && s.id !== d.waypoint) opts.moveWaypoint(d.waypoint, s.id);
      return;
    }
    if (pickMode && opts.onPick) { if (s) opts.onPick(s.id, e); return; }
    if (!s && opts.keepSelection) return;
    selected = s ? s.id : null;
    draw();
    if (opts.onSelect) opts.onSelect(selected, e);
  });
  wrap.addEventListener('dblclick', (e) => {
    if (!opts.doubleClickZoom || pickMode || e.target.closest('.map-tools') || !view) return;
    const r = wrap.getBoundingClientRect();
    const system = nearestAt(e.clientX - r.left, e.clientY - r.top);
    if (!system) return;
    const scale = zoomAt(view, 1.8, W / 2, H / 2, zoomLimits(fitted)).scale;
    view = centeredTransform({ x: system.mx, y: system.my }, scale, W, H);
    tip.hidden = true; hover = null;
    userMoved = true; staticDirty = true; draw();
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
    hoverAt = [sx, sy];
    const d = g.dyn(s.id) || {};
    const owner = d.owner_country_id == null ? null : g.country(d.owner_country_id);
    const fleets = ((g.dynamic && g.dynamic.fleets) || []).filter((f) => f.system_id != null && Number(f.system_id) === s.id);
    const { fleets: own, stations } = splitForces(fleets.filter((f) =>
      !f.hostile && f.owner_country_id != null && Number(f.owner_country_id) === Number(playerId)));
    const hostile = fleets.filter((f) => f.hostile);
    const sig = JSON.stringify([ctx.i18n.locale, s, d, owner?.name, own.map(f => f.name), stations.length, hostile.length]);
    if (sig === tipSig) { tip.hidden = false; positionTip(sx, sy); return; }
    tipSig = sig;
    const lines = s.charted_only ? [
      s.name ? h('div', { class: 't' }, s.name) : null,
      h('div', { class: 'tiny dim' }, t('map.charted_only')),
    ] : [
      h('div', { class: 't' }, s.name || t('map.unnamed_system')),
      h('div', { class: 'dim tiny' }, s.star_class_name || t('map.star_unknown')),
      h('div', { class: 'tiny' }, `${t('map.owner')}: ${owner?.name || t('map.owner_unknown')}${d.owned_by_player ? ` (${t('map.you')})` : ''}`),
      h('div', { class: 'tiny dim' }, surveyLabel(t, d.survey_status)),
      d.colonies ? h('div', { class: 'tiny' }, `${t('map.colonies')}: ${d.colonies}`) : null,
      d.starbase ? h('div', { class: 'tiny' }, t('map.starbase')) : null,
      own.length ? h('div', { class: 'tiny', style: { color: 'var(--signal-2)' } }, `${t('map.own_fleets')}: ${opts.summaryHover ? own.length : own.map((f) => f.name || t('map.unnamed_fleet')).join(', ')}`) : null,
      stations.length ? h('div', { class: 'tiny' }, t('map.station_count', { n: stations.length })) : null,
      hostile.length ? h('div', { class: 'tiny', style: { color: 'var(--alert)' } }, `${t('map.hostile_fleets')}: ${hostile.length}`) : null];
    tip.replaceChildren(...lines.filter(Boolean));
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
      // The empty-state box is static content; churning it on every galaxy
      // sync restarts the state lamp's pulse for no visible reason.
      const emptySig = JSON.stringify([ctx.i18n.locale, gs?.error?.kind, gs?.error?.message]);
      if (emptySig !== lastEmptySig) {
        lastEmptySig = emptySig;
        empty.replaceChildren(gs && gs.error ? errorState(t, gs.error, t('map.galaxy_unavailable')) : stateBox('loading', t('state.loading'), t('map.loading')));
      }
      note.textContent = '';
      staticDirty = true; draw();
      return;
    }
    if (!geo.systems.length) {
      empty.hidden = false;
      if (lastEmptySig !== 'empty') { lastEmptySig = 'empty'; empty.replaceChildren(stateBox('empty', null, t('map.no_systems'))); }
    } else empty.hidden = true;
    if (g.revision !== lastRevision) {
      lastRevision = g.revision;
      const mb = mapBounds(geo.bounds);
      spacingWorld = mb ? Math.sqrt(((mb.maxX - mb.minX + 1) * (mb.maxY - mb.minY + 1)) / Math.max(1, geo.systems.length)) : 20;
      fitted = W ? fitTransform(geo.bounds, W, H, 28) : null;
      if (!userMoved || !view) view = fitted;
      staticDirty = true;
    } else if (gs?.changes && (gs.changes.full || gs.changes.countries || gs.changes.systems?.size)) {
      staticDirty = true; // ownership and country relationships color the static layer
    }
    if (!tip.hidden && hover != null && hoverAt) showTip(g.system(hover), ...hoverAt);
    const known = geo.systems.length;
    note.textContent = `${t(g === ctx.galaxy ? 'map.known_only' : 'map.charted_count', { n: known })}${g.meta.game_date ? ` · ${g.meta.game_date}` : ''}${gs && gs.error ? ` · ${t('state.stale')}` : ''}`;
    renderLegend();
    draw();
  }

  function renderLegend() {
    // Static labels: build once per language, never per sync.
    const locale = (ctx.i18n && ctx.i18n.locale) || 'unknown';
    if (lastLegendLocale === locale) return;
    lastLegendLocale = locale;
    legend.replaceChildren(
      h('span', null, h('i', { style: { background: 'var(--signal)' } }), t('map.l_own')),
      h('span', null, h('i', { style: { background: 'hsl(200 45% 62%)' } }), t('map.l_other')),
      h('span', null, h('i', { style: { background: 'var(--alert)' } }), t('map.l_war')),
      h('span', null, '▲ ', t('map.l_fleet')),
      h('span', { style: { color: 'var(--alert)' } }, '▼ ', t('map.l_hostile')));
  }

  const unsub = ctx.store.on('galaxy', sync);
  const unsubTheme = ctx.onTheme ? ctx.onTheme(() => { colors = labelCache = null; sprites.clear(); staticDirty = true; draw(); }) : null;
  const ro = new ResizeObserver(() => resize());
  ro.observe(wrap);
  sync();

  return {
    el: wrap,
    redraw: () => draw(),
    useProjection(value) {
      if (value === g) return;
      g = value;
      lastRevision = -1;
      hover = null;
      tip.hidden = true;
      userMoved = false;
      sync();
    },
    setOverlay(fn) { overlay = fn; draw(); },
    setPickMode(v) { pickMode = !!v; wrap.classList.toggle('pick', pickMode); wrap.classList.toggle('grab', !pickMode); },
    setSelected(id) { selected = id; draw(); },
    setHighlight(ids) { highlight = new Set((ids || []).map(Number)); draw(); },
    setEmphasis(mil) { opts.emphasizeMilitary = !!mil; draw(); },
    focusSystems,
    fit,
    // Client coordinates of a system (automation and keyboard affordances).
    screenPoint(id) { const p = screenOf(id); if (!p) return null; const r = wrap.getBoundingClientRect(); return { x: r.left + p.x, y: r.top + p.y }; },
    destroy() { unsub(); if (unsubTheme) unsubTheme(); ro.disconnect(); },
  };
}
