// Startup cinematic runner: executes js/logic/timeline.js commands in the
// terminal element, fed by REAL GET bridge/startup snapshots and backend logs.

import { h } from '../core/dom.js';
import { createTimelinePlayer } from '../logic/timeline.js';
import { resolvePackUrl } from '../logic/packs.js';

export function runCinematic(ctx, { root, pack, cinematic, vars, onTransition }) {
  const { api, desktop, sound, t } = ctx;
  return new Promise((resolve) => {
    const st = cinematic.style;
    root.className = `term${st.uppercase ? '' : ' lower'}`;
    Object.assign(root.style, {});
    root.style.setProperty('--t-bg', st.background);
    root.style.setProperty('--t-fg', st.foreground);
    root.style.setProperty('--t-dim', st.dim);
    root.style.setProperty('--t-alert', st.alert);
    root.style.setProperty('--t-glow', String(st.glow));
    root.style.setProperty('--t-scan', String(st.scanlines));
    if (st.font === 'sans') root.style.fontFamily = 'var(--font-ui)';

    const screen = h('div', { class: 'term-screen glow', 'aria-live': 'polite', 'aria-label': t('startup.aria') });
    const skipBtn = h('button', { type: 'button', on: { click: () => { skip = true; } } }, t('startup.skip'));
    const status = h('span', null, '');
    const foot = h('div', { class: 'term-foot' }, status, skipBtn);
    const sweep = h('div', { class: 'light-sweep' });
    root.replaceChildren(screen, foot, sweep);

    const player = createTimelinePlayer(cinematic, { vars, messages: { telemetryUnavailable: t('startup.telemetry_unavailable'), translate: t } });
    const lines = new Map();
    let cursorEl = null;
    let logEl = null;
    let logMax = 0;
    let progressEl = null;
    let skip = false;
    let finished = false;
    let startup = null;
    let startupError = null;
    let pendingLogs = [];
    let lastLogs = [];
    let last = performance.now();
    let pollActive = true;

    function onKey(e) { if (e.key === 'Escape') { skip = true; e.preventDefault(); } }
    document.addEventListener('keydown', onKey);

    async function pollStartup() {
      while (pollActive) {
        const res = await api.get('bridge/startup', { timeoutMs: 180000 });
        if (!pollActive) break;
        if (res.ok) { startup = res.data; startupError = null; if (startup && startup.ready) { /* keep polling until done */ } }
        else if (res.error.kind === 'unavailable' || res.error.kind === 'no_bridge') { startupError = res.error.message; break; }
        else { status.textContent = `${t('startup.poll_error')}: ${res.error.message}`; }
        await new Promise((r) => setTimeout(r, 450));
      }
    }
    async function pollLogs() {
      while (pollActive && desktop && desktop.backend && desktop.backend.logs) {
        try {
          const ls = await desktop.backend.logs();
          if (Array.isArray(ls)) {
            const lastLine = lastLogs[lastLogs.length - 1];
            const idx = lastLine === undefined ? -1 : ls.lastIndexOf(lastLine);
            const fresh = idx >= 0 ? ls.slice(idx + 1) : (lastLogs.length ? ls.slice(-3) : ls.slice(-3));
            if (fresh.length) pendingLogs.push(...fresh);
            lastLogs = ls;
          }
        } catch { /* optional */ }
        await new Promise((r) => setTimeout(r, 700));
      }
    }
    pollStartup();
    pollLogs();

    function placeCursor(after) {
      if (!cursorEl) return;
      (after || screen).appendChild(cursorEl);
    }

    function exec(cmd) {
      switch (cmd.op) {
        case 'silence': break;
        case 'tone': sound.tone(cmd); break;
        case 'sound': sound.playPackFile(pack.base_url, cmd.src, cmd.gain); break;
        case 'tick': sound.play('tick'); break;
        case 'status-tone': sound.play(`state-${cmd.state}`); break;
        case 'cursor':
          if (cmd.on) {
            if (!cursorEl) cursorEl = h('span', { class: 'term-cursor' });
            cursorEl.style.setProperty('--blink', `${cmd.blinkMs || 480}ms`);
            placeCursor([...lines.values()].pop());
          } else if (cursorEl) { cursorEl.remove(); cursorEl = null; }
          break;
        case 'line': {
          const el = h('div', { class: `term-line ${cmd.style || ''}` }, cmd.text || '');
          lines.set(cmd.id, el);
          const anchor = [progressEl, logEl].find((x) => x && x.parentNode === screen) || null;
          screen.insertBefore(el, anchor);
          placeCursor(el);
          screen.scrollTop = screen.scrollHeight;
          break;
        }
        case 'type': case 'update': {
          const el = lines.get(cmd.id);
          if (el) {
            el.firstChild && el.firstChild.nodeType === 3 ? (el.firstChild.nodeValue = cmd.text) : el.prepend(document.createTextNode(cmd.text));
            if (cmd.style) el.className = `term-line ${cmd.style}`;
          }
          break;
        }
        case 'image': {
          const src = resolvePackUrl(pack.base_url, cmd.src);
          if (src) screen.appendChild(h('img', { class: 'term-img', src, alt: cmd.alt || '' }));
          break;
        }
        case 'clear': screen.replaceChildren(); lines.clear(); logEl = null; progressEl = null; break;
        case 'logtail':
          logMax = cmd.lines;
          logEl = h('div', { class: 'term-log', 'aria-hidden': 'true' });
          screen.appendChild(logEl);
          break;
        case 'log':
          if (logEl) {
            logEl.appendChild(h('div', null, cmd.text));
            while (logEl.childNodes.length > logMax) logEl.firstChild.remove();
          }
          break;
        case 'progress-begin':
          progressEl = h('div', { class: 'term-progress', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100 }, h('i', { style: { width: '0%' } }));
          screen.insertBefore(progressEl, logEl && logEl.parentNode === screen ? logEl : null);
          break;
        case 'progress':
          if (progressEl) { progressEl.firstChild.style.width = `${Math.round(cmd.fraction * 100)}%`; progressEl.setAttribute('aria-valuenow', String(Math.round(cmd.fraction * 100))); }
          status.textContent = cmd.ready ? t('startup.ready') : t('startup.initializing', { pct: Math.round(cmd.fraction * 100) });
          break;
        case 'transition':
          root.style.setProperty('--awaken-ms', `${cmd.ms}ms`);
          skipBtn.hidden = true;
          if (cmd.style === 'awaken') root.classList.add('awaken');
          else if (cmd.style === 'fade') root.classList.add('fade');
          if (onTransition) onTransition(cmd.style, cmd.ms);
          break;
        case 'skip':
          if (onTransition) onTransition('cut', 0);
          break;
        case 'done': end(cmd.result); break;
        default: break;
      }
    }

    function end(result) {
      if (finished) return;
      finished = true;
      pollActive = false;
      document.removeEventListener('keydown', onKey);
      root.remove();
      resolve({ ...result, startup });
    }

    function frame() {
      if (finished) return;
      const now = performance.now();
      const dt = Math.min(250, now - last);
      last = now;
      const inputs = { startup, startupError, logs: pendingLogs.length ? pendingLogs.splice(0) : null, skip };
      for (const cmd of player.advance(dt, inputs)) exec(cmd);
      if (!finished) {
        if (document.hidden) setTimeout(frame, 120); else requestAnimationFrame(frame);
      }
    }
    requestAnimationFrame(frame);
  });
}
