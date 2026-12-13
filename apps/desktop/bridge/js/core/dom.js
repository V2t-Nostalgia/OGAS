// Tiny DOM construction helpers (CSP-safe: listeners via addEventListener only).

export function h(tag, attrs, ...children) {
  const el = tag === 'svg' || (attrs && attrs.svg) ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  if (attrs) applyAttrs(el, attrs);
  append(el, children);
  return el;
}

export function svg(tag, attrs, ...children) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) el.setAttribute(k, String(v));
  append(el, children);
  return el;
}

function applyAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false || k === 'svg') continue;
    if (k === 'class') el.setAttribute('class', Array.isArray(v) ? v.filter(Boolean).join(' ') : v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'on') for (const [ev, fn] of Object.entries(v)) { if (fn) el.addEventListener(ev, fn); }
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k === 'ref') v(el);
    else if (k === 'text') el.textContent = v;
    else if (k in el && !k.startsWith('aria') && k !== 'list' && k !== 'role' && !(el instanceof SVGElement)) {
      try { el[k] = v; } catch { el.setAttribute(k, v === true ? '' : String(v)); }
    } else el.setAttribute(k, v === true ? '' : String(v));
  }
}

export function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false || c === true) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function mount(el, ...children) { el.replaceChildren(); append(el, children); return el; }

// Keyed list reconciliation for live-updating lists (conversation threads).
// Rows are {key, create, refresh?}: nodes that already exist in the container are
// reused untouched (CSS entry animations do not replay), only new keys are created,
// only vanished keys are removed. `refresh(node)` runs on reused rows for cheap
// in-place updates (e.g. relative-time text) without touching structure.
// Returns true when the child structure changed (nodes added or removed).
export function patchList(container, rows, ns = '') {
  const state = container.__patchState && container.__patchState.ns === ns
    ? container.__patchState
    : { ns, nodes: new Map(), keys: new Set() };
  let changed = false;
  const nextKeys = new Set(rows.map((r) => r.key));
  for (const [key, node] of state.nodes) {
    if (!nextKeys.has(key)) {
      if (node.parentNode === container) { container.removeChild(node); changed = true; }
      state.nodes.delete(key);
    }
  }
  const nextNodes = new Map();
  let cursor = null;
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i];
    let node = state.nodes.get(row.key);
    if (!node) { node = row.create(); changed = true; }
    if (row.refresh) row.refresh(node);
    const inPlace = node.parentNode === container && node.nextSibling === cursor;
    if (!inPlace) { container.insertBefore(node, cursor); changed = true; }
    cursor = node;
    nextNodes.set(row.key, node);
  }
  container.__patchState = { ns, nodes: nextNodes, keys: nextKeys };
  return changed;
}

export function $(sel, root = document) { return root.querySelector(sel); }

export function setVars(el, vars) { for (const [k, v] of Object.entries(vars)) el.style.setProperty(k, v); }

export function on(target, ev, fn, opts) { target.addEventListener(ev, fn, opts); return () => target.removeEventListener(ev, fn, opts); }

// Keep scroll position of a container across a re-render.
export function preserveScroll(el, fn) {
  const top = el ? el.scrollTop : 0;
  fn();
  if (el) el.scrollTop = top;
}

export function debounce(fn, ms) {
  let t = null;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

// Simple focus trap helper for sheets/dialogs.
export function focusFirst(root) {
  const f = root.querySelector('[autofocus], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]');
  if (f) f.focus();
}
