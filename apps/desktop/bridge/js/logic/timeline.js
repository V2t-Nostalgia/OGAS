// Startup cinematic timeline interpreter. DOM-free and clock-free:
// the runner calls advance(dtMs, inputs) and executes the returned commands.
//
// The `progress` step binds to real GET bridge/startup snapshots and never
// completes on time alone. Skipping ends the timeline immediately.

export const STEP_GLYPH = Object.freeze({ pending: '·', running: '›', ok: 'OK', warning: '!!', unavailable: '--', error: 'XX' });

export function substitute(text, vars) {
  return String(text).replace(/\{(\w+)\}/g, (m, k) => {
    if (!vars || !Object.prototype.hasOwnProperty.call(vars, k)) return m;
    const v = vars[k];
    return v === null || v === undefined || v === '' ? '—' : String(v);
  });
}

export function formatStartupStep(step, format, width = 34) {
  const label = String(step.label || step.id || '?');
  const state = String(step.state || 'pending');
  const glyph = STEP_GLYPH[state] || state.toUpperCase();
  if (format) return substitute(format, { label, state: state.toUpperCase(), glyph, detail: step.detail || '', dots: '.'.repeat(Math.max(2, width - label.length)) });
  const dots = '.'.repeat(Math.max(2, width - label.length));
  return `${label} ${dots} [${glyph.padStart(2)}]${step.detail ? `  ${step.detail}` : ''}`;
}

export function startupSettled(snapshot) {
  const steps = (snapshot && snapshot.steps) || [];
  return steps.length > 0 && steps.every((s) => !['pending', 'running'].includes(s.state));
}

export function startupFraction(snapshot) {
  const steps = (snapshot && snapshot.steps) || [];
  if (!steps.length) return 0;
  return steps.filter((s) => !['pending', 'running'].includes(s.state)).length / steps.length;
}

export function createTimelinePlayer(cinematic, { vars = {}, tickIntervalMs = 38, messages = {} } = {}) {
  const telemetryText = messages.telemetryUnavailable || 'STARTUP TELEMETRY UNAVAILABLE: {e}';
  const steps = cinematic.steps;
  let index = -1;
  let elapsed = 0;
  let entered = false;
  let done = false;
  let lineSeq = 0;
  let typed = 0;
  let lastTickAt = -Infinity;
  let clock = 0;
  let logTail = 0;
  const printed = new Map(); // startup step id → state
  let telemetryNoted = false;
  let result = { skipped: false, telemetry: 'pending', ready: false };

  function next() { index++; elapsed = 0; entered = false; typed = 0; }
  next();

  function enter(step, out) {
    entered = true;
    switch (step.type) {
      case 'silence': out.push({ op: 'silence', ms: step.ms }); break;
      case 'tone': out.push({ op: 'tone', wave: step.wave, hz: step.hz, ms: step.ms, gain: step.gain, sweepTo: step.sweep_to }); break;
      case 'sound': out.push({ op: 'sound', src: step.src, gain: step.gain }); break;
      case 'cursor': out.push({ op: 'cursor', on: true, blinkMs: step.blink_ms }); break;
      case 'print': out.push({ op: 'line', id: `l${++lineSeq}`, text: '', style: step.style }); break;
      case 'image': out.push({ op: 'image', src: step.src, ms: step.ms, alt: step.alt }); break;
      case 'clear': out.push({ op: 'clear' }); break;
      case 'log': logTail = step.lines; out.push({ op: 'logtail', lines: step.lines }); break;
      case 'progress': out.push({ op: 'progress-begin' }); break;
      case 'transition': out.push({ op: 'cursor', on: false }); out.push({ op: 'transition', style: step.style, ms: step.ms }); break;
      default: break;
    }
  }

  // returns true when the step is complete
  function run(step, dt, inputs, out) {
    elapsed += dt;
    switch (step.type) {
      case 'silence': case 'cursor': case 'image': return elapsed >= step.ms;
      case 'tone': return !step.wait || elapsed >= step.ms;
      case 'sound': return elapsed >= step.ms;
      case 'clear': case 'log': return true;
      case 'print': {
        const template = step.text_key && messages.translate ? messages.translate(step.text_key, { default: step.text }) : step.text;
        const text = substitute(template, vars);
        const n = Math.min(text.length, Math.floor((elapsed * step.cps) / 1000));
        if (n > typed) {
          typed = n;
          out.push({ op: 'type', id: `l${lineSeq}`, text: text.slice(0, n) });
          if (step.sound === 'tick' && clock - lastTickAt >= tickIntervalMs) { out.push({ op: 'tick' }); lastTickAt = clock; }
        }
        return typed >= text.length;
      }
      case 'progress': return runProgress(step, inputs, out);
      case 'transition': return elapsed >= step.ms;
      default: return true;
    }
  }

  function runProgress(step, inputs, out) {
    const snap = inputs && inputs.startup;
    if (inputs && inputs.startupError && !telemetryNoted) {
      telemetryNoted = true;
      result.telemetry = 'unavailable';
      out.push({ op: 'line', id: 'telemetry', text: substitute(telemetryText, { e: inputs.startupError }), style: 'alert' });
      out.push({ op: 'status-tone', state: 'error' });
      // Readiness cannot be confirmed: end the progress step without claiming readiness.
      return true;
    }
    if (!snap) return false;
    result.telemetry = 'live';
    for (const s of snap.steps || []) {
      const id = String(s.id);
      const prev = printed.get(id);
      if (prev === undefined) {
        printed.set(id, s.state);
        out.push({ op: 'line', id: `st-${id}`, text: formatStartupStep(s, step.format), style: `state-${s.state}` });
        if (step.sound) out.push({ op: 'status-tone', state: s.state });
      } else if (prev !== s.state) {
        printed.set(id, s.state);
        out.push({ op: 'update', id: `st-${id}`, text: formatStartupStep(s, step.format), style: `state-${s.state}` });
        if (step.sound) out.push({ op: 'status-tone', state: s.state });
      }
    }
    out.push({ op: 'progress', fraction: startupFraction(snap), ready: !!snap.ready });
    if (snap.ready) { result.ready = true; return step.until === 'ready' ? true : startupSettled(snap); }
    return step.until === 'settled' && startupSettled(snap);
  }

  return {
    get done() { return done; },
    get index() { return index; },
    get result() { return { ...result }; },
    get currentType() { return steps[index] ? steps[index].type : null; },
    advance(dt, inputs = {}) {
      const out = [];
      if (done) return out;
      clock += dt;
      if (inputs.skip) {
        done = true;
        result.skipped = true;
        out.push({ op: 'skip' }, { op: 'done', result: { ...result } });
        return out;
      }
      if (logTail && inputs.logs && inputs.logs.length) for (const l of inputs.logs.slice(-logTail)) out.push({ op: 'log', text: String(l) });
      // Run as many zero-duration steps as possible in one advance.
      let guard = 0;
      let remaining = dt;
      while (index < steps.length && guard++ < 128) {
        const step = steps[index];
        if (!entered) { enter(step, out); }
        const complete = run(step, remaining, inputs, out);
        remaining = 0;
        if (!complete) break;
        next();
      }
      if (index >= steps.length && !done) { done = true; out.push({ op: 'done', result: { ...result } }); }
      return out;
    },
  };
}
