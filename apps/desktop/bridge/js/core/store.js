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
    set(key, value) { state[key] = value; emit(key); return value; },
    patch(key, partial) { state[key] = { ...(state[key] || {}), ...partial }; emit(key); return state[key]; },
    on(key, fn) {
      if (!listeners.has(key)) listeners.set(key, new Set());
      listeners.get(key).add(fn);
      return () => listeners.get(key)?.delete(fn);
    },
    snapshot: () => ({ ...state }),
  };
}
