// Timer-based pollers, independent from animation frames. DOM-free (uses setTimeout).
// Hidden windows slow polling modestly (factor 1.5) — backend work never pauses.

export function createPollGroup({ setTimeoutFn = setTimeout, clearTimeoutFn = clearTimeout, hiddenFactor = 1.5 } = {}) {
  const pollers = new Set();
  let hidden = false;

  function add(name, fn, intervalMs, { immediate = true, enabled = true } = {}) {
    const p = { name, fn, intervalMs, enabled, timer: null, running: false, lastRun: 0, lastError: null };
    const schedule = (delay) => {
      clearTimeoutFn(p.timer);
      if (!p.enabled) return;
      p.timer = setTimeoutFn(run, delay);
    };
    async function run() {
      if (!p.enabled || p.running) return;
      p.running = true;
      try { await p.fn(); p.lastError = null; } catch (e) { p.lastError = e; }
      p.running = false;
      p.lastRun = Date.now();
      schedule(hidden ? p.intervalMs * hiddenFactor : p.intervalMs);
    }
    p.run = run;
    p.schedule = schedule;
    pollers.add(p);
    if (enabled) schedule(immediate ? 0 : intervalMs);
    return {
      now() { schedule(0); },
      setInterval(ms) { p.intervalMs = ms; },
      enable() { if (!p.enabled) { p.enabled = true; schedule(0); } },
      disable() { p.enabled = false; clearTimeoutFn(p.timer); },
      get enabled() { return p.enabled; },
      stop() { p.enabled = false; clearTimeoutFn(p.timer); pollers.delete(p); },
    };
  }

  return {
    add,
    setHidden(v) { hidden = !!v; },
    get hidden() { return hidden; },
    stopAll() { for (const p of pollers) { p.enabled = false; clearTimeoutFn(p.timer); } pollers.clear(); },
  };
}
