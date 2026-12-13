// Minimal DOM shim for Node unit tests of view modules. Not a browser: it covers
// exactly the element/selector surface the bridge's own helpers use (createElement,
// class selectors, childList mutation). Install once per test file, before
// importing modules that build DOM.

class ClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set((this.el.getAttribute('class') || '').split(/\s+/).filter(Boolean)); }
  _write(set) { this.el.setAttribute('class', [...set].join(' ')); }
  add(...cls) { const s = this._set(); for (const c of cls) s.add(c); this._write(s); }
  remove(...cls) { const s = this._set(); for (const c of cls) s.delete(c); this._write(s); }
  contains(c) { return this._set().has(c); }
  toggle(c, force) {
    const s = this._set();
    const want = force === undefined ? !s.has(c) : !!force;
    if (want) s.add(c); else s.delete(c);
    this._write(s);
    return want;
  }
}

// Structural-mutation accounting shared by every shim instance in the process.
// Element insertions/removals (including implicit moves) count as structural
// changes; replacing pure text content counts separately as text writes.
// Render-stability tests reset() after the initial render and assert zero
// structural mutations while unchanged data is replayed.
export const domStats = {
  addEl: 0,
  removeEl: 0,
  textWrites: 0,
  reset() { this.addEl = 0; this.removeEl = 0; this.textWrites = 0; },
  structural() { return this.addEl + this.removeEl; },
};

export class NodeShim {
  constructor() {
    this.childNodes = [];
    this.parentNode = null;
  }
  appendChild(node) {
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.push(node);
    this._count(node, 'add');
    return node;
  }
  insertBefore(node, ref) {
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    const i = ref ? this.childNodes.indexOf(ref) : -1;
    if (i < 0) this.childNodes.push(node);
    else this.childNodes.splice(i, 0, node);
    this._count(node, 'add');
    return node;
  }
  removeChild(node) {
    const i = this.childNodes.indexOf(node);
    if (i >= 0) { this.childNodes.splice(i, 1); node.parentNode = null; }
    if (i >= 0) this._count(node, 'remove');
    return node;
  }
  _count(node, op) {
    if (node instanceof ElementShim) {
      if (op === 'add') domStats.addEl++; else domStats.removeEl++;
    } else domStats.textWrites++;
  }
  replaceChildren(...nodes) {
    for (const child of [...this.childNodes]) this.removeChild(child);
    for (const node of nodes) this.appendChild(node);
  }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const i = this.parentNode.childNodes.indexOf(this);
    return i >= 0 ? this.parentNode.childNodes[i + 1] || null : null;
  }
  get nextElementSibling() {
    const siblings = this.parentNode?.children ?? [];
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }
  remove() { this.parentNode?.removeChild(this); }
  get children() { return this.childNodes.filter((c) => c instanceof ElementShim); }
  get firstElementChild() { return this.children[0] || null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { this.replaceChildren(new TextNodeShim(String(v))); }
}

export class TextNodeShim extends NodeShim {
  constructor(text) {
    super();
    this.text = text;
  }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
}

function matchSimple(el, simple) {
  if (!simple) return false;
  if (/^\[[\w-]+\]$/.test(simple)) return el.hasAttribute(simple.slice(1, -1));
  const parts = simple.split('.');
  const tag = parts[0];
  if (tag && tag !== '*' && el.tagName.toLowerCase() !== tag.toLowerCase()) return false;
  for (const cls of parts.slice(1).filter(Boolean)) if (!el.classList.contains(cls)) return false;
  return true;
}

function matchSelector(el, selector) {
  for (const alt of selector.split(',')) {
    const chain = alt.trim().split(/\s+/).filter(Boolean);
    if (!chain.length) continue;
    if (!matchSimple(el, chain[chain.length - 1])) continue;
    let node = el.parentNode;
    let idx = chain.length - 2;
    let ok = true;
    while (idx >= 0) {
      while (node && !(node instanceof ElementShim && matchSimple(node, chain[idx]))) node = node && node.parentNode;
      if (!node) { ok = false; break; }
      node = node.parentNode;
      idx--;
    }
    if (ok) return true;
  }
  return false;
}

function walk(root, out = []) {
  for (const child of root.childNodes) {
    if (child instanceof ElementShim) { out.push(child); walk(child, out); }
  }
  return out;
}

export class ElementShim extends NodeShim {
  constructor(tag) {
    super();
    this.tagName = tag;
    this.attrs = new Map();
    this.classList = new ClassList(this);
    this.style = { setProperty: (k, v) => { this.style[k] = v; } };
    this.dataset = {};
    this.listeners = new Map();
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.tabIndex = -1;
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener(ev, fn) {
    if (!this.listeners.has(ev)) this.listeners.set(ev, []);
    this.listeners.get(ev).push(fn);
  }
  removeEventListener(ev, fn) {
    const arr = this.listeners.get(ev) || [];
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }
  dispatch(ev, event = {}) {
    for (const fn of this.listeners.get(ev) || []) fn({ target: this, preventDefault() {}, ...event });
  }
  querySelector(sel) { return walk(this).find((el) => matchSelector(el, sel)) || null; }
  querySelectorAll(sel) { return walk(this).filter((el) => matchSelector(el, sel)); }
  matches(sel) { return matchSelector(this, sel); }
  focus() {}
  blur() {}
  setPointerCapture() {}
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', v); }
}

export class DocumentShim {
  constructor() {
    this.documentElement = new ElementShim('html');
    this.body = new ElementShim('body');
  }
  createElement(tag) { return new ElementShim(tag); }
  createElementNS(ns, tag) { const el = new ElementShim(tag); el.ns = ns; return el; }
  createTextNode(text) { return new TextNodeShim(text); }
  querySelector() { return null; }
  addEventListener() {}
}

export function installDom() {
  const document = new DocumentShim();
  globalThis.document = document;
  globalThis.Node = NodeShim;
  globalThis.Element = ElementShim;
  globalThis.SVGElement = class SVGElement extends ElementShim {};
  // Canvas 2D: a self-returning callable proxy that tolerates any method chain
  // the map renderer uses; measuring text returns a fixed width.
  const ctx2d = new Proxy(function () {}, {
    get(target, prop) {
      if (prop === 'measureText') return () => ({ width: 8 });
      if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return () => ({ addColorStop() {} });
      if (prop === 'getImageData') return () => ({ data: new Uint8ClampedArray(4) });
      if (prop === 'canvas') return null;
      return ctx2d;
    },
    apply() { return ctx2d; },
    set() { return true; },
  });
  ElementShim.prototype.getContext = function () { return ctx2d; };
  ElementShim.prototype.getBoundingClientRect = function () {
    return { x: 0, y: 0, top: 0, left: 0, bottom: 0, right: 0, width: 400, height: 300 };
  };
  if (typeof globalThis.ResizeObserver === 'undefined') {
    globalThis.ResizeObserver = class ResizeObserver {
      constructor() {}
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
  if (typeof globalThis.requestAnimationFrame === 'undefined') {
    // No-op: tests assert structural stability, not painted frames.
    globalThis.requestAnimationFrame = () => 1;
    globalThis.cancelAnimationFrame = () => {};
  }
  if (typeof globalThis.getComputedStyle === 'undefined') {
    globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
  }
  return document;
}
