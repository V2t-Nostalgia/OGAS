// Minimal keyed reactive store. DOM-free.
export function createStore(initial = {}) {
  const state = { ...initial };
  const listeners = new Map();

  function emit(key) {
    const set = listeners.get(key);
    if (set) for (const fn of [...set]) fn(state[key], key);
    const all = listeners.get('*');
    if (all) for (const fn of [...all]) fn(state[key], key);
  }

  return {
    get: (key) => state[key],
    // set/patch notify subscribers unless opts.silent — used for bookkeeping
    // updates that must never repaint views (poll timestamps, loading flags
    // on an already-rendered slice).
    set(key, value, opts) { state[key] = value; if (!opts || !opts.silent) emit(key); return value; },
    patch(key, partial, opts) { state[key] = { ...(state[key] || {}), ...partial }; if (!opts || !opts.silent) emit(key); return state[key]; },
    on(key, fn) {
      if (!listeners.has(key)) listeners.set(key, new Set());
      listeners.get(key).add(fn);
      return () => listeners.get(key)?.delete(fn);
    },
    snapshot: () => ({ ...state }),
  };
}

// Structural equality for poll payloads (JSON-shaped data only).
export function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a !== typeof b || a === null || b === null) return false;
  if (typeof a !== 'object') return a === b || (Number.isNaN(a) && Number.isNaN(b));
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (!deepEqual(a[i], b[i])) return false;
    return true;
  }
  const ka = Object.keys(a), kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  for (const k of ka) if (!Object.prototype.hasOwnProperty.call(b, k) || !deepEqual(a[k], b[k])) return false;
  return true;
}
