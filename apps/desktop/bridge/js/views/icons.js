// Original line icons (24×24, stroke = currentColor).
import { svg } from '../core/dom.js';

const P = {
  overview: ['M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18', 'M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8', 'M3 12h3M18 12h3M12 3v3M12 18v3'],
  command: ['M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9z', 'M12 8.5v7M8.6 10.2l6.8 3.6M15.4 10.2l-6.8 3.6'],
  military: ['M4 18l8-12 8 12', 'M8 18l4-6 4 6', 'M12 2v3'],
  diplomacy: ['M9 7a5 5 0 1 0 0 10a5 5 0 1 0 0-10', 'M15 7a5 5 0 1 0 0 10a5 5 0 1 0 0-10'],
  modules: ['M12 3l8 4.5v9L12 21l-8-4.5v-9z', 'M4 7.5l8 4.5 8-4.5M12 12v9'],
  settings: ['M12 8.5a3.5 3.5 0 1 0 0 7a3.5 3.5 0 1 0 0-7', 'M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1'],
  events: ['M5 17h14l-1.6-2.2V10a5.4 5.4 0 0 0-10.8 0v4.8z', 'M10 20h4'],
  comms: ['M4 5h16v10H9l-5 4z', 'M8 9h8M8 12h5'],
  plus: ['M12 5v14M5 12h14'],
  minus: ['M5 12h14'],
  fit: ['M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'],
  expand: ['M14 4h6v6m0-6-7 7M10 20H4v-6m0 6 7-7'],
  collapse: ['M20 4l-7 7m0-6v6h6M4 20l7-7m-6 0h6v6'],
  globe: ['M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18Z', 'M3 12h18M12 3c5 5 5 13 0 18-5-5-5-13 0-18Z'],
  close: ['M6 6l12 12M18 6L6 18'],
  check: ['M5 12.5l4.5 4.5L19 7.5'],
  send: ['M4 12l16-8-6 16-2.5-6.5z', 'M11.5 13.5L20 4'],
  layers: ['M12 4l9 5-9 5-9-5z', 'M3 14l9 5 9-5'],
  external: ['M14 4h6v6M20 4l-9 9M18 14v6H4V6h6'],
  refresh: ['M20 11a8 8 0 1 0-2.3 5.7', 'M20 5v6h-6'],
  sigil: ['M12 2l8.7 5v10L12 22l-8.7-5V7z', 'M12 6.5l4.8 2.75v5.5L12 17.5l-4.8-2.75v-5.5z', 'M12 2v4.5M12 17.5V22M3.3 7l3.9 2.25M16.8 14.75L20.7 17M20.7 7l-3.9 2.25M7.2 14.75L3.3 17'],
};

export function icon(name, { size = null, title = null } = {}) {
  const el = svg('svg', { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': title ? null : 'true', role: title ? 'img' : null, width: size, height: size });
  if (title) el.appendChild(svg('title', {}, title));
  for (const d of P[name] || []) el.appendChild(svg('path', { d }));
  return el;
}

export function celestialIcon(kind) {
  const el = svg('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true' });
  const parts = {
    star: [['circle', { cx: 12, cy: 12, r: 3.2, fill: 'currentColor' }], ['path', { d: 'M12 2.5v5M12 16.5v5M2.5 12h5M16.5 12h5M6 6l2.6 2.6M15.4 15.4L18 18M18 6l-2.6 2.6M8.6 15.4L6 18', stroke: 'currentColor', 'stroke-width': 1.1, 'stroke-linecap': 'round', fill: 'none', opacity: 0.75 }]],
    sun: [['circle', { cx: 12, cy: 12, r: 4.8, fill: 'currentColor' }], ['circle', { cx: 12, cy: 12, r: 8, fill: 'none', stroke: 'currentColor', 'stroke-width': 1, opacity: 0.5 }], ['circle', { cx: 12, cy: 12, r: 10.8, fill: 'none', stroke: 'currentColor', 'stroke-width': 0.6, opacity: 0.25 }]],
    blackhole: [['ellipse', { cx: 12, cy: 12, rx: 10.5, ry: 3.4, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4 }], ['circle', { cx: 12, cy: 12, r: 4.2, fill: '#000', stroke: 'currentColor', 'stroke-width': 1.2 }]],
    ring: [['circle', { cx: 12, cy: 12, r: 7, fill: 'none', stroke: 'currentColor', 'stroke-width': 2 }]],
    dot: [['circle', { cx: 12, cy: 12, r: 5, fill: 'currentColor' }]],
  };
  for (const [tag, attrs] of parts[kind] || parts.dot) el.appendChild(svg(tag, attrs));
  return el;
}
