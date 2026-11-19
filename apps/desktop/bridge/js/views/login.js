// Login terminal: real backend start-up → real local saves → inspect (job) →
// the player's actual playable empire → identity/confirm. Resolves with the identity.

import { h, mount } from '../core/dom.js';
import { waitForJob } from '../core/api.js';
import { fmtBytes } from '../core/format.js';

const LONG = 180000;

export function runLogin(ctx) {
  const { t, api, desktop, sound } = ctx;
  return new Promise((resolve) => {
    const root = h('div', { class: 'term', role: 'application', 'aria-label': t('login.aria') });
    const screen = h('div', { class: 'term-screen glow', 'aria-live': 'polite' });
    const foot = h('div', { class: 'term-foot' });
    root.append(screen, foot);
    document.body.appendChild(root);

    let disposed = false;
    let backendPhase = null;
    let backendInfo = {};
    let unsubBackend = null;
    let logTimer = null;
    let logLines = [];
    let view = 'backend';
    let saves = null;
    let savesError = null;
    let directory = null;
    let inspectState = null;
    let inspectResult = null;
    let selectedSave = null;
    let errorMsg = null;
    let existing = null;

    const keyHandlers = new Map();
    function onKey(e) {
      if (e.target && e.target.tagName === 'INPUT') return;
      sound.unlock();
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const opts = [...screen.querySelectorAll('.term-opt:not(:disabled)')];
        if (!opts.length) return;
        const i = opts.indexOf(document.activeElement);
        const n = e.key === 'ArrowDown' ? (i + 1) % opts.length : (i <= 0 ? opts.length - 1 : i - 1);
        opts[n].focus();
        sound.play('tick');
        e.preventDefault();
        return;
      }
      const fn = keyHandlers.get(e.key.toLowerCase());
      if (fn) { e.preventDefault(); fn(); }
    }
    document.addEventListener('keydown', onKey);
    root.addEventListener('pointerdown', () => sound.unlock());

    function finish(identity, extra) {
      disposed = true;
      document.removeEventListener('keydown', onKey);
      if (unsubBackend) unsubBackend();
      clearInterval(logTimer);
      resolve({ identity, root, ...extra });
    }

    function header() {
      return h('div', { class: 'term-head' },
        h('div', { class: 'big' }, t('login.logotype')),
        h('div', null, t('login.system')),
        h('div', { class: 'term-dim' }, t('login.terminal')),
        h('div', { class: 'rule' }));
    }

    function keys(list) {
      keyHandlers.clear();
      const out = h('div', { class: 'term-keys' });
      for (const [k, label, fn] of list) {
        if (!fn) continue;
        keyHandlers.set(k.toLowerCase(), fn);
        out.append(h('button', { type: 'button', on: { click: fn } }, h('b', null, `[${k.toUpperCase()}]`), ` ${label}`));
      }
      return out;
    }

    function line(text, cls) { return h('div', { class: `term-line ${cls || ''}` }, text); }
    function cursor() { return h('span', { class: 'term-cursor' }); }

    function renderFoot() {
      const current = (ctx.locales || []).find((l) => l.id === ctx.i18n.locale);
      const many = (ctx.locales || []).length > 1;
      mount(foot,
        h('span', null, t('login.version', { version: backendInfo.version || '' })),
        many ? h('button', { type: 'button', on: { click: () => ctx.cycleLocale() } }, t('login.language', { name: current ? current.name : ctx.i18n.locale }))
          : h('span', null, t('login.language', { name: current ? current.name : ctx.i18n.locale })));
    }

    function render() {
      if (disposed) return;
      renderFoot();
      const body = [header()];
      if (view === 'backend') {
        body.push(line(`${t('login.backend')} ${'.'.repeat(12)} [${t(`login.phase.${backendPhase || 'unknown'}`, { default: String(backendPhase || '—').toUpperCase() })}]`));
        if (backendInfo.message && backendPhase === 'error') body.push(line(backendInfo.message, 'dim'));
        if (backendInfo.restartAttempt) body.push(line(t('login.restart_attempt', { n: backendInfo.restartAttempt }), 'dim'));
        if (!desktop) body.push(line(t('login.no_bridge'), 'alert'));
        if (backendPhase === 'error') {
          body.push(line(t('login.backend_error'), 'alert'));
          body.push(keys([['r', t('login.restart'), restartBackend]]));
        } else body.push(h('div', { class: 'term-line' }, t('login.waiting'), cursor()));
        body.push(logBlock());
      } else if (view === 'checking') {
        body.push(line(`${t('login.backend')} ${'.'.repeat(12)} [${t('login.phase.ready')}]`));
        body.push(h('div', { class: 'term-line' }, t('login.checking_identity'), cursor()));
      } else if (view === 'resume') {
        body.push(line(`${t('login.backend')} ${'.'.repeat(12)} [${t('login.phase.ready')}]`));
        body.push(h('div', { class: 'term-section' }, t('login.resume_head')));
        body.push(h('ul', { class: 'term-menu' },
          h('li', null, h('button', { class: 'term-opt', type: 'button', autofocus: true, on: { click: () => resumeIdentity() } },
            h('span', null, '01'), h('span', null, `${t('login.resume')}: ${existing.name || '#' + existing.country_id} · ${fileName(existing.save_path)}`))),
          h('li', null, h('button', { class: 'term-opt', type: 'button', on: { click: () => goSaves() } },
            h('span', null, '02'), h('span', null, t('login.other_save'))))));
        body.push(keys([['n', t('login.other_save'), goSaves]]));
      } else if (view === 'saves') {
        body.push(line(`${t('login.backend')} ${'.'.repeat(12)} [${t('login.phase.ready')}]`));
        if (existing && existing.verified === false) body.push(line(`${t('login.identity_unverified')}: ${existing.reason || '—'}`, 'alert'));
        body.push(h('div', { class: 'term-section' }, t('login.select_save')));
        if (savesError) {
          body.push(line(`${t('login.saves_error')}: ${savesError.message}`, 'alert'));
        } else if (!saves) {
          body.push(h('div', { class: 'term-line' }, t('login.scanning'), cursor()));
        } else {
          for (const r of saves.roots || []) body.push(line(`${r.exists ? '+' : '-'} ${r.path}`, 'dim'));
          if (!(saves.saves || []).length) body.push(line(t('login.no_saves'), 'alert'));
          else {
            body.push(h('div', { class: 'term-opt term-dim', style: { cursor: 'default' } }, h('span', null, ''),
              h('span', { class: 'cols' }, h('span', null, t('login.col_date')), h('span', null, t('login.col_empire')), h('span', null, t('login.col_campaign')), h('span', null, t('login.col_size')))));
            body.push(h('ul', { class: 'term-menu' }, (saves.saves || []).slice(0, 40).map((s, i) =>
              h('li', null, h('button', { class: 'term-opt', type: 'button', autofocus: i === 0, title: s.path, on: { click: () => inspect(s) } },
                h('span', null, String(i + 1).padStart(2, '0')),
                h('span', { class: 'cols' },
                  h('span', null, s.game_date || '—'),
                  h('span', null, s.empire_name || t('login.unknown_empire'),
                    s.synthetic_fixture ? h('span', { class: 'term-tag' }, t('login.synthetic')) : null,
                    s.ironman ? h('span', { class: 'term-tag' }, t('login.ironman')) : null),
                  h('span', null, `${s.campaign || '—'} / ${s.file || fileName(s.path)}`),
                  h('span', null, fmtBytes(Number(s.size)))))))));
          }
        }
        if (errorMsg) body.push(line(errorMsg, 'alert'));
        body.push(keys([
          ['d', t('login.choose_dir'), desktop && desktop.dialogs && desktop.dialogs.chooseDirectory ? chooseDir : null],
          ['f', t('login.choose_file'), desktop && desktop.dialogs && desktop.dialogs.chooseSave ? chooseFile : null],
          ['r', t('login.rescan'), () => loadSaves()],
          existing && existing.verified ? ['b', t('login.back'), () => { view = 'resume'; render(); }] : ['x', '', null],
        ]));
      } else if (view === 'inspecting') {
        body.push(line(`${t('login.save')}: ${selectedSave.path}`, 'dim'));
        body.push(h('div', { class: 'term-line' }, `${t('login.inspecting')} [${t(`login.job.${inspectState || 'queued'}`, { default: String(inspectState || 'queued').toUpperCase() })}]`, cursor()));
        body.push(line(t('login.inspect_note'), 'dim'));
        if (errorMsg) { body.push(line(errorMsg, 'alert')); body.push(keys([['b', t('login.back'), goSaves]])); }
      } else if (view === 'empire') {
        const r = inspectResult || {};
        body.push(line(`${t('login.save')}: ${(r.save && (r.save.file || r.save.path)) || selectedSave.path}`, 'dim'));
        body.push(line(`${t('login.game_date')}: ${r.game_date || '—'} · ${t('login.session')}: ${r.session_id || '—'}`, 'dim'));
        if (selectedSave && selectedSave.synthetic_fixture) body.push(line(t('login.synthetic_note'), 'alert'));
        body.push(h('div', { class: 'term-section' }, t('login.select_empire')));
        const cands = r.player_candidates || [];
        if (!cands.length) body.push(line(t('login.no_candidates'), 'alert'));
        body.push(h('ul', { class: 'term-menu' }, cands.map((c, i) =>
          h('li', null, h('button', { class: 'term-opt', type: 'button', autofocus: i === 0, on: { click: () => confirm(c) } },
            h('span', null, String(i + 1).padStart(2, '0')),
            h('span', null, `${c.name || '—'}  #${c.country_id}`))))));
        body.push(line(t('login.empire_note'), 'dim'));
        if (errorMsg) body.push(line(errorMsg, 'alert'));
        body.push(keys([['b', t('login.back'), goSaves]]));
      } else if (view === 'confirming') {
        body.push(h('div', { class: 'term-line' }, t('login.confirming'), cursor()));
      }
      const focused = document.activeElement && screen.contains(document.activeElement) ? document.activeElement.textContent : null;
      mount(screen, body);
      const again = focused && [...screen.querySelectorAll('.term-opt')].find((b) => b.textContent === focused);
      (again || screen.querySelector('[autofocus]'))?.focus();
    }

    function logBlock() {
      return h('div', { class: 'term-log', 'aria-label': t('login.log') }, logLines.slice(-8).map((l) => h('div', null, l)));
    }

    async function pollLogs() {
      if (!desktop || !desktop.backend || !desktop.backend.logs) return;
      try {
        const lines = await desktop.backend.logs();
        if (Array.isArray(lines)) { logLines = lines.slice(-40); if (view === 'backend') render(); }
      } catch { /* logs are optional */ }
    }

    async function restartBackend() {
      errorMsg = null;
      try { await desktop.backend.restart(); } catch (e) { errorMsg = String(e.message || e); }
      render();
    }

    function onBackend(st) {
      if (!st) return;
      backendInfo = st;
      const prev = backendPhase;
      backendPhase = st.phase;
      if (view === 'backend' || prev !== backendPhase) {
        if (st.phase === 'ready' && view === 'backend') { sound.play('relay'); checkIdentity(); }
        else if (view === 'backend') render();
      }
    }

    async function checkIdentity() {
      view = 'checking'; render();
      clearInterval(logTimer);
      const res = await api.get('identity', { timeoutMs: LONG });
      if (res.ok && res.data && res.data.identity) {
        existing = res.data.identity;
        if (existing.verified) { view = 'resume'; render(); return; }
      } else if (!res.ok && res.error.kind !== 'unavailable') {
        errorMsg = `${t('login.identity_error')}: ${res.error.message}`;
      }
      goSaves();
    }

    function resumeIdentity() { sound.play('relay'); finish(existing, { resumed: true }); }

    function goSaves() { view = 'saves'; errorMsg = null; if (!saves) loadSaves(); render(); }

    async function loadSaves() {
      saves = null; savesError = null; render();
      const q = directory ? `?directory=${encodeURIComponent(directory)}` : '';
      const res = await api.get(`saves${q}`, { timeoutMs: LONG });
      if (res.ok) saves = res.data || { saves: [], roots: [] };
      else savesError = res.error;
      render();
    }

    async function chooseDir() {
      try {
        const d = await desktop.dialogs.chooseDirectory(t('login.choose_dir'));
        if (d) { directory = d; loadSaves(); } else { errorMsg = t('login.dialog_cancelled'); render(); }
      } catch (e) { errorMsg = String(e.message || e); render(); }
    }
    async function chooseFile() {
      try {
        const p = await desktop.dialogs.chooseSave(t('login.choose_file'));
        if (p) inspect({ path: p, file: fileName(p) }); else { errorMsg = t('login.dialog_cancelled'); render(); }
      } catch (e) { errorMsg = String(e.message || e); render(); }
    }

    async function inspect(save) {
      sound.play('relay');
      selectedSave = save; errorMsg = null; inspectState = 'queued'; view = 'inspecting'; render();
      const res = await api.post('identity/inspect', { save_path: save.path, follow_latest: true }, { timeoutMs: LONG });
      if (!res.ok) { errorMsg = `${t('login.inspect_failed')}: ${res.error.message}`; render(); return; }
      const job = res.data && res.data.job;
      let result = res.data && !job ? res.data : null;
      if (job) {
        const done = await waitForJob(api, job, { intervalMs: 1000, onUpdate: (j) => { inspectState = j.state; render(); } });
        if (!done.ok) { errorMsg = `${t('login.inspect_failed')}: ${(done.error && done.error.message) || t('login.job.failed')}`; render(); return; }
        result = done.job.result;
      }
      inspectResult = result || {};
      view = 'empire'; render();
    }

    async function confirm(country) {
      sound.play('relay');
      view = 'confirming'; errorMsg = null; render();
      const res = await api.post('identity/confirm', { country_id: country.country_id }, { timeoutMs: LONG });
      if (!res.ok) { view = 'empire'; errorMsg = `${t('login.confirm_failed')}: ${res.error.message}`; render(); return; }
      const identity = (res.data && res.data.identity) || null;
      if (!identity) { view = 'empire'; errorMsg = t('login.confirm_failed'); render(); return; }
      finish(identity, { save: selectedSave, inspect: inspectResult });
    }

    ctx.onLocaleChange = () => render();

    // start
    if (desktop && desktop.backend) {
      unsubBackend = desktop.backend.onStateChanged ? desktop.backend.onStateChanged(onBackend) : null;
      desktop.backend.state().then(onBackend).catch((e) => { backendInfo = { message: String(e.message || e) }; render(); });
      logTimer = setInterval(pollLogs, 1200);
      pollLogs();
    }
    render();
  });
}

export function fileName(p) { return p ? String(p).split(/[\\/]/).pop() : '—'; }
