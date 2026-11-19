// Web Audio sound engine. Everything is synthesized; theme packs may supply
// files for named cues. The context starts on the first user gesture and is
// suspended whenever the window is hidden.

import { resolvePackUrl } from '../logic/packs.js';

export function createSoundEngine() {
  let ctx = null;
  let master = null, uiBus = null, ambBus = null;
  let vol = { master: 0.6, ui: 0.7, ambience: 0.3, muted: false };
  let theme = null;
  let pack = null;
  const buffers = new Map();
  let amb = null; // ambience nodes
  let hidden = false;
  let era = 'terminal'; // 'terminal' until the bridge awakens
  let lastPlay = new Map();

  function ensure() {
    if (ctx) return ctx;
    const AC = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC({ latencyHint: 'interactive' });
    master = ctx.createGain();
    uiBus = ctx.createGain();
    ambBus = ctx.createGain();
    uiBus.connect(master); ambBus.connect(master); master.connect(ctx.destination);
    applyVolumes();
    return ctx;
  }

  function applyVolumes() {
    if (!ctx) return;
    const t = ctx.currentTime;
    master.gain.setTargetAtTime(vol.muted ? 0 : vol.master, t, 0.05);
    uiBus.gain.setTargetAtTime(vol.ui, t, 0.05);
    ambBus.gain.setTargetAtTime(hidden ? 0 : vol.ambience, t, 0.4);
  }

  function unlock() {
    const c = ensure();
    if (c && c.state === 'suspended' && !hidden) c.resume().catch(() => {});
  }

  // --- primitive voices ------------------------------------------------------
  function env(g, t, a, peak, d) {
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(Math.max(0.0002, peak), t + a);
    g.gain.exponentialRampToValueAtTime(0.0001, t + a + d);
  }
  function osc(type, hz, t, dur, peak, { to = null, bus = uiBus, attack = 0.004 } = {}) {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = type;
    o.frequency.setValueAtTime(hz, t);
    if (to) o.frequency.exponentialRampToValueAtTime(to, t + dur);
    env(g, t, attack, peak, dur);
    o.connect(g); g.connect(bus);
    o.start(t); o.stop(t + attack + dur + 0.05);
  }
  function noise(t, dur, peak, { hz = 2000, q = 1, type = 'bandpass', bus = uiBus } = {}) {
    const len = Math.max(1, Math.floor(ctx.sampleRate * dur));
    const b = ctx.createBuffer(1, len, ctx.sampleRate);
    const d = b.getChannelData(0);
    for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const s = ctx.createBufferSource();
    s.buffer = b;
    const f = ctx.createBiquadFilter(); f.type = type; f.frequency.value = hz; f.Q.value = q;
    const g = ctx.createGain(); g.gain.value = peak;
    s.connect(f); f.connect(g); g.connect(bus);
    s.start(t);
  }

  const timbre = () => (theme && theme.sound && theme.sound.ui) || { timbre: 'glass', pitch: 1 };

  // Futuristic bridge cues.
  const CUES = {
    tap(t) { const { pitch, timbre: tb } = timbre(); osc(tb === 'deep' ? 'triangle' : 'sine', 1320 * pitch, t, 0.06, 0.05); osc('sine', 2640 * pitch, t, 0.03, 0.012); },
    hover(t) { const { pitch } = timbre(); osc('sine', 2200 * pitch, t, 0.025, 0.008); },
    open(t) { const { pitch } = timbre(); osc('sine', 520 * pitch, t, 0.18, 0.04, { to: 880 * pitch, attack: 0.02 }); noise(t, 0.14, 0.015, { hz: 3200, q: 0.6 }); },
    close(t) { const { pitch } = timbre(); osc('sine', 880 * pitch, t, 0.14, 0.03, { to: 440 * pitch, attack: 0.01 }); },
    confirm(t) { const { pitch, timbre: tb } = timbre(); const w = tb === 'warm' ? 'triangle' : 'sine'; osc(w, 784 * pitch, t, 0.16, 0.06); osc(w, 1175 * pitch, t + 0.07, 0.24, 0.05); osc('sine', 2350 * pitch, t + 0.07, 0.2, 0.01); },
    deny(t) { const { pitch } = timbre(); osc('triangle', 330 * pitch, t, 0.12, 0.06); osc('triangle', 247 * pitch, t + 0.09, 0.18, 0.05); },
    toast(t) { const { pitch } = timbre(); osc('sine', 660 * pitch, t, 0.3, 0.04, { attack: 0.05 }); osc('sine', 990 * pitch, t + 0.05, 0.3, 0.025, { attack: 0.05 }); },
    retract(t) { const { pitch } = timbre(); noise(t, 0.28, 0.02, { hz: 1800, q: 0.7, type: 'lowpass' }); osc('sine', 700 * pitch, t, 0.24, 0.02, { to: 330 * pitch }); },
    alert(t) { const { pitch } = timbre(); for (let i = 0; i < 2; i++) osc('triangle', 440 * pitch, t + i * 0.18, 0.12, 0.08); },
    dim(t) { osc('sine', 180, t, 1.6, 0.06, { to: 70, attack: 0.08 }); noise(t, 1.2, 0.012, { hz: 400, type: 'lowpass' }); },
    restore(t) { osc('sine', 90, t, 1.4, 0.05, { to: 260, attack: 0.3 }); osc('sine', 520, t + 0.9, 0.5, 0.025, { attack: 0.1 }); },
    awaken(t) { osc('sine', 110, t, 1.6, 0.06, { to: 220, attack: 0.4 }); osc('sine', 330, t + 0.3, 1.3, 0.035, { attack: 0.5 }); osc('sine', 660, t + 0.6, 1.1, 0.02, { attack: 0.5 }); noise(t, 1.4, 0.02, { hz: 5000, q: 0.4 }); },
  };

  // Vintage terminal cues.
  const VINTAGE = {
    tick(t) { noise(t, 0.012, 0.05, { hz: 3800, q: 3 }); },
    relay(t) { noise(t, 0.02, 0.08, { hz: 1400, q: 2 }); osc('square', 140, t, 0.015, 0.02); },
    'state-ok'(t) { osc('square', 1046, t, 0.05, 0.035); },
    'state-warning'(t) { osc('square', 660, t, 0.07, 0.035); },
    'state-unavailable'(t) { osc('square', 392, t, 0.06, 0.03); },
    'state-error'(t) { osc('square', 220, t, 0.12, 0.05); osc('square', 196, t + 0.12, 0.14, 0.05); },
    'state-running'(t) { noise(t, 0.01, 0.04, { hz: 3000, q: 3 }); },
    'state-pending'(t) { noise(t, 0.008, 0.03, { hz: 2500, q: 3 }); },
  };

  function play(name, { gain = 1 } = {}) {
    if (!ensure() || ctx.state !== 'running' || hidden) return;
    const now = ctx.currentTime;
    const last = lastPlay.get(name) || 0;
    if (now - last < (name === 'tick' ? 0.025 : 0.05)) return; // rate-limit identical cues
    lastPlay.set(name, now);
    const file = theme && theme.sound && theme.sound.files && theme.sound.files[name];
    if (file && pack) { playFile(resolvePackUrl(pack.base_url, file), gain); return; }
    const fn = CUES[name] || VINTAGE[name];
    if (fn) fn(now + 0.005);
  }

  async function playFile(url, gain = 1, bus) {
    if (!ensure() || !url) return;
    try {
      let buf = buffers.get(url);
      if (!buf) {
        const res = await fetch(url);
        buf = await ctx.decodeAudioData(await res.arrayBuffer());
        buffers.set(url, buf);
      }
      const s = ctx.createBufferSource();
      const g = ctx.createGain(); g.gain.value = gain;
      s.buffer = buf; s.connect(g); g.connect(bus || uiBus); s.start();
    } catch { /* missing/undecodable file: stay silent rather than fake */ }
  }

  function tone({ wave = 'square', hz = 880, ms = 160, gain = 0.2, sweepTo = null }) {
    if (!ensure() || ctx.state !== 'running') return;
    osc(wave, hz, ctx.currentTime + 0.005, ms / 1000, gain, { to: sweepTo, attack: 0.003 });
  }

  // --- ambience ----------------------------------------------------------------
  function startAmbience() {
    if (!ensure() || amb || era !== 'bridge' || !theme) return;
    const a = theme.sound.ambience;
    const nodes = [];
    const filter = ctx.createBiquadFilter();
    filter.type = 'lowpass';
    filter.frequency.value = 200 + a.brightness * 1400;
    filter.Q.value = 0.4;
    const g = ctx.createGain();
    g.gain.value = 0;
    g.gain.setTargetAtTime(0.06 * a.gain, ctx.currentTime, 2.5);
    filter.connect(g); g.connect(ambBus);
    const ratios = [1, 1.5 + a.spread * 0.01, 2.0, 3.0 * (1 + a.spread * 0.003)];
    ratios.forEach((r, i) => {
      const o = ctx.createOscillator();
      o.type = i === 0 ? 'sine' : 'triangle';
      o.frequency.value = a.root_hz * r;
      o.detune.value = (i % 2 ? 1 : -1) * (3 + a.spread * 6);
      const og = ctx.createGain(); og.gain.value = [1, 0.35, 0.22, 0.08][i] * (i === 0 ? 1 : a.brightness + 0.2);
      const lfo = ctx.createOscillator(); lfo.frequency.value = 0.03 + i * 0.017;
      const lg = ctx.createGain(); lg.gain.value = og.gain.value * 0.5;
      lfo.connect(lg); lg.connect(og.gain);
      o.connect(og); og.connect(filter);
      o.start(); lfo.start();
      nodes.push(o, lfo);
    });
    amb = { nodes, gain: g, filter };
  }
  function stopAmbience() {
    if (!amb || !ctx) return;
    const a = amb; amb = null;
    a.gain.gain.setTargetAtTime(0, ctx.currentTime, 0.6);
    setTimeout(() => a.nodes.forEach((n) => { try { n.stop(); } catch { /* already stopped */ } }), 3000);
  }

  return {
    unlock,
    play,
    tone,
    playPackFile: (base, rel, gain) => playFile(resolvePackUrl(base, rel), gain),
    setVolumes(v) { vol = { ...vol, ...v }; applyVolumes(); },
    setTheme(t, p) { theme = t; pack = p; if (amb) { stopAmbience(); startAmbience(); } },
    setEra(e) { era = e; if (e === 'bridge') startAmbience(); else stopAmbience(); },
    setHidden(h) {
      hidden = !!h;
      if (!ctx) return;
      applyVolumes();
      if (hidden) setTimeout(() => { if (hidden && ctx.state === 'running') ctx.suspend().catch(() => {}); }, 900);
      else if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    },
    // Dim the ambience with the link state (lost bridge is quieter).
    setIllumination(x) { if (amb && ctx) { amb.filter.frequency.setTargetAtTime(120 + x * 1400 * ((theme && theme.sound.ambience.brightness) || 0.5), ctx.currentTime, 1); } },
    get running() { return !!ctx && ctx.state === 'running'; },
  };
}
