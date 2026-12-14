// Start console: real backend start-up, then three ways in — continue a campaign,
// start a new game, or design an empire. Resolves with the confirmed identity.
//
// The player never has to know about "identity", "inspect" or "launch" as separate
// steps: picking a save and pressing the primary button identifies the empire,
// starts Stellaris through OGAS, loads that save and opens the bridge, and every
// wait shows which of those steps is running.

import { h, mount } from '../core/dom.js';
import { waitForJob } from '../core/api.js';
import { channelVersionKey } from '../logic/channel.js';
import { currentPlayset, editionSelectionView, reasonCode, runningIsOurs } from '../logic/launch.js';
import { fmtBytes } from '../core/format.js';
import { button, confirmButton, lamp, notice, searchBox, stepList } from './start-ui.js';
import { createNewGame } from './new-game.js';
import { createEmpireStudio } from './empire-editor.js';

const LONG = 180000;
const IDENTITY_TIMEOUT = 10000;
const ENVIRONMENT_POLL = 6000;
const NEW_GAME_WAIT = 480000;
const SHOWN_PER_CAMPAIGN = 3;

export function fileName(p) { return p ? String(p).split(/[\\/]/).pop() : '—'; }

// "save games/<campaign>/<file>.sav" when the save lives in the game's own user folder.
export function gameSavePath(save, userDir) {
  if (!save?.path || !userDir) return null;
  const norm = (value) => String(value).replace(/\\/g, '/').replace(/\/+$/, '');
  const path = norm(save.path);
  const prefix = `${norm(userDir)}/save games/`;
  return path.toLowerCase().startsWith(prefix.toLowerCase()) ? path.slice(norm(userDir).length + 1) : null;
}

export function groupSaves(saves) {
  const groups = new Map();
  for (const save of saves || []) {
    const key = save.campaign_dir || save.campaign || '';
    if (!groups.has(key)) groups.set(key, { key, campaign: save.campaign || fileName(key), saves: [] });
    groups.get(key).saves.push(save);
  }
  const newest = (group) => group.saves.reduce((best, s) => (String(s.modified_at || '') > best ? String(s.modified_at || '') : best), '');
  for (const group of groups.values()) group.saves.sort((a, b) => String(b.modified_at || '').localeCompare(String(a.modified_at || '')));
  return [...groups.values()].sort((a, b) => newest(b).localeCompare(newest(a)));
}

export function runLogin(ctx, { resumeVerified = false } = {}) {
  const { t, api, desktop, sound } = ctx;
  return new Promise((resolve) => {
    const root = h('div', { class: 'term lower start', role: 'application', 'aria-label': t('login.aria') });
    const strip = h('div', { class: 'start-status', role: 'status' });
    const head = h('header', { class: 'start-head' },
      h('div', { class: 'start-brand' }, h('span', { class: 'start-logo glow' }, t('login.logotype')),
        h('span', { class: 'start-sub' }, t('login.system'))), strip);
    const rail = h('nav', { class: 'start-rail', 'aria-label': t('start.nav') });
    const pane = h('main', { class: 'start-pane', 'aria-live': 'polite' });
    const body = h('div', { class: 'start-body' }, rail, pane);
    const foot = h('div', { class: 'term-foot' });
    root.append(head, body, foot);
    document.body.appendChild(root);
    root.addEventListener('pointerdown', () => sound.unlock());

    let disposed = false;
    let phase = 'backend'; // backend | checking | identity_error | home | progress
    let tab = 'continue';
    let backendPhase = null;
    let backendInfo = {};
    let appInfo = {};
    let unsubBackend = null;
    let logTimer = null;
    let environmentTimer = null;
    let logLines = [];
    let errorMsg = null;
    let identityAttempt = 0;
    let existing = null;
    let saves = null;
    let savesError = null;
    let directory = null;
    let selected = null;
    let query = '';
    const expanded = new Set();
    let launch = null;
    let preflight = null;
    let progress = null;
    let newGame = null;
    let studio = null;

    function finish(identity, extra) {
      disposed = true;
      if (unsubBackend) unsubBackend();
      clearInterval(logTimer);
      clearInterval(environmentTimer);
      resolve({ identity, root, ...extra });
    }

    // ------------------------------------------------------------------ environment
    const userDir = () => launch?.paths?.mod_user_data_dir?.value || null;
    const ours = () => launch?.session_launch?.status === 'launched' && runningIsOurs(preflight, launch.session_launch);
    function gameState() {
      if (!preflight) return 'checking';
      const running = (preflight.checks || []).some((c) => c.id === 'game_not_running' && c.ok === false);
      if (!running) return 'idle';
      return ours() ? 'ours' : 'foreign';
    }
    function blocker() {
      if (!preflight) return t('start.env.checking');
      if (gameState() === 'foreign') return t('start.env.foreign');
      const code = reasonCode(preflight.reason_code);
      if (preflight.ok || code === 'game_already_running') return null;
      return code ? t(`launch.reason.${code}`) : t('launch.edition.no_match');
    }

    async function refreshEnvironment({ full = false } = {}) {
      const [l, p] = await Promise.all([api.get('launch'), full || !preflight ? api.get('launch/preflight', { timeoutMs: LONG }) : null]);
      if (disposed) return;
      if (l.ok) launch = l.data;
      if (p?.ok) preflight = p.data;
      renderStrip();
      if (phase === 'home' && tab === 'continue') renderActions();
    }

    function renderStrip() {
      const items = [];
      if (phase === 'backend' || phase === 'checking') {
        items.push(lamp(backendPhase === 'error' ? 'warn' : backendPhase === 'ready' ? 'ok' : 'wait',
          `${t('login.backend')} · ${t(`login.phase.${backendPhase || 'unknown'}`, { default: String(backendPhase || '—') })}`));
      } else {
        items.push(lamp('ok', t('start.env.backend_ready')));
        const edition = editionSelectionView(preflight)?.selected;
        if (!preflight) items.push(lamp('wait', t('start.env.checking')));
        else if (edition) items.push(lamp('ok', t('start.env.adapted', { version: edition.game_version })));
        else items.push(lamp('warn', blocker() || t('launch.edition.no_match')));
        const state = gameState();
        if (state === 'ours') items.push(lamp('ok', t('start.env.running')));
        else if (state === 'foreign') items.push(lamp('warn', t('start.env.foreign_short'), t('start.env.foreign')));
        else if (state === 'idle') items.push(lamp('off', t('start.env.not_running')));
      }
      mount(strip, items);
    }

    function renderFoot() {
      const current = (ctx.locales || []).find((l) => l.id === ctx.i18n.locale);
      const many = (ctx.locales || []).length > 1;
      const name = t('login.language', { name: current ? current.name : ctx.i18n.locale });
      mount(foot,
        h('span', null, t(channelVersionKey('login.version', appInfo), { version: appInfo.version || backendInfo.version || '' })),
        many ? h('button', { type: 'button', on: { click: () => ctx.cycleLocale() } }, name) : h('span', null, name));
    }

    // ------------------------------------------------------------------ rail
    function renderRail() {
      if (phase !== 'home') { mount(rail); rail.hidden = true; return; }
      rail.hidden = false;
      const campaigns = groupSaves(saves?.saves).length;
      const items = [
        ['continue', t('start.tab.continue'), saves ? t('start.tab.continue_count', { n: campaigns }) : ''],
        ['new', t('start.tab.new'), t('start.tab.new_hint')],
        ['empires', t('start.tab.empires'), t('start.tab.empires_hint')],
      ];
      mount(rail, items.map(([id, label, hint]) => h('button', {
        type: 'button', class: 'start-tab', 'aria-current': tab === id ? 'page' : null, dataset: { tab: id },
        on: { click: () => { if (tab !== id) { tab = id; sound.play('tick'); render(); } } },
      }, h('span', { class: 'start-tab-name' }, label), h('span', { class: 'start-tab-hint' }, hint))));
    }

    // ------------------------------------------------------------------ panes
    // A pane that owns its own state stays mounted, so typing and scrolling survive a refresh.
    function show(node) { if (pane.firstChild !== node || pane.childNodes.length !== 1) mount(pane, node); }

    function render() {
      if (disposed) return;
      renderStrip();
      renderFoot();
      renderRail();
      if (phase === 'backend') return mount(pane, backendPane());
      if (phase === 'checking') return mount(pane, h('p', { class: 'start-wait' }, t('login.checking_identity'), h('span', { class: 'term-cursor' })));
      if (phase === 'identity_error') return mount(pane, h('h2', null, t('login.identity_error')),
        h('p', { class: 'sc-dim' }, t('login.identity_recovery')), errorMsg ? notice(errorMsg, 'error') : null,
        h('div', { class: 'sc-row' }, button(t('login.retry_identity'), { kind: 'primary', on: checkIdentity }),
          button(t('login.restart'), { on: restartBackend })));
      if (phase === 'progress') return mount(pane, progressPane());
      if (tab === 'new') {
        if (!newGame) newGame = createNewGame(ctx, { onStart: startNewGame, onEditEmpire: openEmpire, blocker });
        newGame.refresh();
        return show(newGame.el);
      }
      if (tab === 'empires') {
        if (!studio) studio = createEmpireStudio(ctx, { onSaved: () => newGame?.invalidate() });
        studio.refresh();
        return show(studio.el);
      }
      return mount(pane, continuePane());
    }

    function backendPane() {
      return [
        h('h2', null, t('start.backend.title')),
        h('p', { class: 'start-wait' }, backendPhase === 'error' ? t('login.backend_error') : t('login.waiting'),
          backendPhase === 'error' ? null : h('span', { class: 'term-cursor' })),
        backendInfo.message && backendPhase === 'error' ? notice(backendInfo.message, 'error') : null,
        backendInfo.restartAttempt ? h('p', { class: 'sc-dim' }, t('login.restart_attempt', { n: backendInfo.restartAttempt })) : null,
        !desktop ? notice(t('login.no_bridge'), 'error') : null,
        backendPhase === 'error' ? button(t('login.restart'), { kind: 'primary', on: restartBackend }) : null,
        h('div', { class: 'term-log', 'aria-label': t('login.log') }, logLines.slice(-8).map((l) => h('div', null, l))),
      ];
    }

    const actions = h('div', { class: 'start-actions' });
    function currentSave() { return (saves?.saves || []).find((s) => s.path === selected) || null; }

    function continuePane() {
      const out = [h('h2', null, t('start.continue.title'))];
      if (existing?.verified) {
        out.push(h('section', { class: 'start-resume' },
          h('div', null, h('div', { class: 'start-resume-name' }, existing.name || t('game.unnamed_empire')),
            h('div', { class: 'sc-dim' }, t('start.continue.resume_hint', { file: fileName(existing.save_path) }))),
          button(t('start.continue.resume'), { kind: 'primary', name: 'resume', on: () => { sound.play('relay'); finish(existing, { resumed: true }); } })));
      }
      if (savesError) {
        out.push(notice(`${t('login.saves_failed')}: ${savesError.message}`, 'error', button(t('login.rescan'), { on: () => loadSaves() })));
      } else if (!saves) {
        out.push(h('p', { class: 'start-wait' }, t('login.scanning'), h('span', { class: 'term-cursor' })));
      } else if (!(saves.saves || []).length) {
        out.push(h('div', { class: 'start-empty' }, h('p', null, t('start.continue.empty')),
          h('p', { class: 'sc-dim' }, t('start.continue.empty_hint')),
          button(t('start.tab.new'), { kind: 'primary', on: () => { tab = 'new'; render(); } })));
      } else {
        const groups = groupSaves(saves.saves.filter((s) => !query
          || [s.empire_name, s.campaign, s.file, s.game_date].some((v) => String(v || '').toLowerCase().includes(query))));
        if (!currentSave() && groups.length) selected = groups[0].saves[0].path;
        out.push(h('div', { class: 'start-toolbar' },
          searchBox(t('start.continue.search'), (q) => { query = q; renderList(); }),
          h('span', { class: 'sc-dim' }, (saves.roots || []).map((r) => r.path).join(' · '))));
        out.push(list);
        renderList();
      }
      if (errorMsg) out.push(notice(errorMsg, 'error'));
      out.push(actions);
      renderActions();
      return out;
    }

    const list = h('div', { class: 'start-saves', role: 'listbox', 'aria-label': t('start.continue.title') });
    function renderList() {
      const all = saves?.saves || [];
      const groups = groupSaves(all.filter((s) => !query
        || [s.empire_name, s.campaign, s.file, s.game_date].some((v) => String(v || '').toLowerCase().includes(query))));
      if (!groups.length) return mount(list, h('p', { class: 'sc-dim' }, t('start.continue.no_match')));
      mount(list, groups.map((group) => {
        const open = expanded.has(group.key) || query;
        const shown = open ? group.saves : group.saves.slice(0, SHOWN_PER_CAMPAIGN);
        const rest = group.saves.length - shown.length;
        return h('section', { class: 'start-campaign' },
          h('h3', null, group.saves[0].empire_name || t('login.unknown_empire'),
            h('span', { class: 'sc-dim' }, ` · ${group.campaign}`)),
          shown.map((s) => h('button', {
            type: 'button', class: 'start-save', role: 'option', 'aria-selected': String(s.path === selected), title: s.path,
            on: { click: () => { selected = s.path; errorMsg = null; renderList(); renderActions(); },
              dblclick: () => openSave(s, primaryMode(s)) },
          },
          h('span', { class: 'start-save-date' }, s.game_date || '—'),
          h('span', { class: 'start-save-file' }, s.file || fileName(s.path),
            s.synthetic_fixture ? h('span', { class: 'term-tag' }, t('login.synthetic')) : null,
            s.ironman ? h('span', { class: 'term-tag' }, t('login.ironman')) : null,
            s.multiplayer ? h('span', { class: 'term-tag' }, t('start.continue.multiplayer')) : null),
          h('span', { class: 'sc-dim' }, fmtBytes(Number(s.size))))),
          rest > 0 ? h('button', { type: 'button', class: 'start-more', on: { click: () => { expanded.add(group.key); renderList(); } } },
            t('start.continue.older', { n: rest })) : null);
      }));
    }

    // What the primary button will do for this save right now.
    function primaryMode(save) {
      if (gameState() === 'ours') return 'bridge';
      return gameSavePath(save, userDir()) && !blocker() ? 'load' : 'bridge';
    }

    // Always within reach, also while the list is empty: point OGAS at a save, or look again.
    function fileActions() {
      return h('div', { class: 'sc-row start-files' },
        desktop?.dialogs?.chooseSave ? button(t('login.choose_file'), { kind: 'quiet', on: chooseFile }) : null,
        desktop?.dialogs?.chooseDirectory ? button(t('login.choose_dir'), { kind: 'quiet', on: chooseDir }) : null,
        button(t('login.rescan'), { kind: 'quiet', name: 'rescan', on: () => loadSaves() }),
        launchOnlyButton());
    }

    function renderActions() {
      const save = currentSave();
      if (!save) return mount(actions, fileActions());
      const loadable = gameSavePath(save, userDir());
      const state = gameState();
      const why = state === 'ours' ? t('start.continue.running_hint')
        : !loadable ? t('start.continue.outside_hint') : blocker();
      const mode = primaryMode(save);
      mount(actions,
        h('div', { class: 'start-chosen' },
          h('div', null, `${save.empire_name || t('login.unknown_empire')} · ${save.game_date || '—'}`),
          h('div', { class: 'sc-dim' }, why || t('start.continue.load_hint'))),
        h('div', { class: 'sc-row' },
          mode === 'bridge' && state !== 'ours' ? null : button(t('start.continue.bridge_only'), { name: 'bridge-only', on: () => openSave(save, 'bridge') }),
          state === 'ours' && loadable ? confirmButton(t('start.continue.load_running'), t('start.continue.load_running_confirm'),
            () => openSave(save, 'load'), { name: 'load-running' }) : null,
          button(t(mode === 'load' ? 'start.continue.launch' : 'start.continue.enter'),
            { kind: 'primary', name: 'open-save', on: () => openSave(save, mode) })),
        fileActions());
    }

    // Starting the game without choosing a save: for loading by hand, or for looking around first.
    function launchOnlyButton() {
      return gameState() === 'idle' && !blocker()
        ? button(t('start.continue.launch_only'), { kind: 'quiet', name: 'launch-only', on: launchOnly }) : null;
    }

    async function launchOnly() {
      sound.play('relay');
      progress = { mode: 'launch', title: t('start.progress.launch_title'),
        steps: [{ state: 'active', label: t('start.progress.launch_only'), detail: t('start.progress.launch_hint') }] };
      phase = 'progress';
      render();
      const listed = await api.get('playsets');
      let playset = listed.ok ? currentPlayset(listed.data) : null;
      if (listed.ok && !playset) {
        const created = await api.post('playsets', { name: t('launch.login.vanilla'), mods: [], make_current: true });
        playset = created.ok ? created.data : null;
      }
      if (!playset) return fail(0, `${t('start.progress.new_failed')}: ${listed.error?.message || t('login.job.failed')}`);
      const started = await api.post('launch', { playset_id: playset.playset_id });
      const done = started.ok ? await waitForJob(api, started.data.job, { intervalMs: 1000 }) : started;
      if (disposed) return;
      const result = done.job?.result;
      if (result?.status !== 'launched') {
        const code = reasonCode(result?.reason_code);
        return fail(0, `${t('start.progress.new_failed')}: ${code ? t(`launch.reason.${code}`) : done.error?.message || result?.status || t('login.job.failed')}`);
      }
      progress = null;
      phase = 'home';
      await refreshEnvironment({ full: true });
      loadSaves();
    }

    // ------------------------------------------------------------------ progress
    function progressPane() {
      const p = progress;
      return [
        h('h2', null, p.title),
        p.subtitle ? h('p', { class: 'sc-dim' }, p.subtitle) : null,
        stepList(p.steps),
        p.candidates ? h('section', { class: 'start-candidates' }, h('h3', null, t('login.select_empire')),
          h('p', { class: 'sc-dim' }, t('login.empire_note')),
          p.candidates.map((c) => button(`${c.name || t('game.unnamed_empire')}  #${c.country_id}`,
            { name: `empire-${c.country_id}`, on: () => p.pick(c) }))) : null,
        p.note ? notice(p.note, 'info') : null,
        p.error ? notice(p.error, 'error') : null,
        h('div', { class: 'sc-row' },
          p.error || p.candidates ? button(t('login.back'), { name: 'progress-back', on: () => { progress = null; phase = 'home'; render(); } }) : null,
          p.retry && p.error ? button(t('login.switch_retry'), { kind: 'primary', on: p.retry }) : null,
          p.identity && !p.error && !p.done ? button(t('start.progress.enter_now'), { name: 'enter-now',
            on: () => finish(p.identity, { save: p.save, inspect: p.inspect }) }) : null),
      ];
    }

    function setStep(index, state, detail) {
      progress.steps = progress.steps.map((s, i) => (i === index ? { ...s, state, detail: detail === undefined ? s.detail : detail }
        : i < index && s.state !== 'failed' ? { ...s, state: 'done' } : s));
      if (phase === 'progress') render();
    }
    function fail(index, message, retry) {
      progress.error = message;
      progress.retry = retry || null;
      setStep(index, 'failed');
    }

    // Identify the save's empire. Returns { identity, inspect } or null after showing the failure.
    async function identify(save, stepIndex) {
      setStep(stepIndex, 'active', t('login.inspect_note'));
      const res = await api.post('identity/inspect', { save_path: save.path, follow_latest: true }, { timeoutMs: LONG });
      const failure = (error) => {
        const message = error?.message || t('login.job.failed');
        const timedOut = /session_switch_timeout|wait for active empire work to finish/i.test(message);
        fail(stepIndex, timedOut ? t('login.switch_timeout') : message === 'session_switch_superseded'
          ? t('login.switch_superseded') : `${t('login.inspect_failed')}: ${message}`, timedOut ? () => openSave(save, progress.mode) : null);
        return null;
      };
      if (!res.ok) return failure(res.error);
      let result = res.data && !res.data.job ? res.data : null;
      if (res.data?.job) {
        const waiting = res.data.job.switch_wait;
        if (waiting) setStep(stepIndex, 'active', t('login.switch_wait', { count: waiting.active_jobs, seconds: waiting.remaining_seconds }));
        const done = await waitForJob(api, res.data.job, { intervalMs: 1000, onUpdate: (j) => {
          setStep(stepIndex, 'active', j.switch_wait
            ? t('login.switch_wait', { count: j.switch_wait.active_jobs, seconds: j.switch_wait.remaining_seconds })
            : t(`login.job.${j.state || 'queued'}`, { default: String(j.state || '') }));
        } });
        if (!done.ok) return failure(done.error);
        result = done.job.result;
      }
      const candidates = (result && result.player_candidates) || [];
      if (!candidates.length) { fail(stepIndex, t('login.no_candidates')); return null; }
      let country = candidates[0];
      if (candidates.length > 1) {
        country = await new Promise((pick) => { progress.candidates = candidates; progress.pick = pick; render(); });
        progress.candidates = null;
      }
      setStep(stepIndex, 'active', t('login.confirming'));
      const confirmed = await api.post('identity/confirm', { country_id: country.country_id }, { timeoutMs: LONG });
      const identity = confirmed.ok ? confirmed.data?.identity : null;
      if (!identity) { fail(stepIndex, `${t('login.confirm_failed')}${confirmed.error ? `: ${confirmed.error.message}` : ''}`); return null; }
      setStep(stepIndex, 'done', `${identity.name || t('game.unnamed_empire')} #${identity.country_id}`);
      return { identity, inspect: result || {} };
    }

    async function singlePlayer(body, onUpdate) {
      const response = await api.post('launch/single-player',
        { ...body, locale: ctx.i18n.locale.startsWith('zh') ? 'zh-CN' : 'en', id: crypto.randomUUID().replaceAll('-', ''),
          authorize: body.action, confirm: true }, { timeoutMs: 70000 });
      if (!response.ok) return { ok: false, message: response.error.message };
      if (!response.data?.job) return { ok: true, data: response.data };
      const done = await waitForJob(api, response.data.job, { intervalMs: 1000, onUpdate });
      if (!done.ok) return { ok: false, message: done.error?.message || t('login.job.failed') };
      const data = done.job.result || {};
      if (data.status !== 'launched') {
        const code = reasonCode(data.reason_code);
        return { ok: false, message: code ? t(`launch.reason.${code}`) : data.detail || data.reason_code || data.status || t('login.job.failed') };
      }
      return { ok: true, data };
    }

    async function openSave(save, mode) {
      if (phase === 'progress' && !progress?.error) return;
      sound.play('relay');
      const load = mode === 'load';
      const running = gameState() === 'ours';
      progress = {
        mode, save, title: t(load ? 'start.progress.continue_title' : 'start.progress.bridge_title'),
        subtitle: `${save.empire_name || ''} · ${save.game_date || ''} · ${save.file || fileName(save.path)}`,
        steps: [
          { state: 'todo', label: t('start.progress.identify') },
          ...(load ? [{ state: 'todo', label: t(running ? 'start.progress.load' : 'start.progress.launch_load') }] : []),
          { state: 'todo', label: t('start.progress.enter') },
        ],
      };
      errorMsg = null;
      phase = 'progress';
      render();
      const found = await identify(save, 0);
      if (!found || disposed) return;
      Object.assign(progress, found);
      if (load) {
        setStep(1, 'active', running ? null : t('start.progress.launch_hint'));
        const result = await singlePlayer({ action: 'load', path: gameSavePath(save, userDir()) },
          (job) => setStep(1, 'active', t(`login.job.${job.state || 'queued'}`, { default: t('start.progress.launch_hint') })));
        if (disposed) return;
        if (!result.ok) return fail(1, `${t('start.progress.load_failed')}: ${result.message}`);
        const outcome = result.data.outcome;
        if (outcome && outcome !== 'confirmed') {
          return fail(1, `${t('start.progress.load_unconfirmed')} (${[outcome, result.data.detail].filter(Boolean).join(' · ')})`);
        }
      }
      setStep(progress.steps.length - 1, 'active');
      progress.done = true;
      finish(found.identity, { save, inspect: found.inspect });
    }

    // New game: launch with the chosen setup, wait for the first day, make the first
    // save through the game itself, then identify that save like any other.
    async function startNewGame(setup) {
      sound.play('relay');
      progress = {
        mode: 'new', title: t('start.progress.new_title'), subtitle: setup.empire_label || setup.empire,
        steps: [
          { state: 'active', label: t('start.progress.new_launch'), detail: t('start.progress.launch_hint') },
          { state: 'todo', label: t('start.progress.new_wait') },
          { state: 'todo', label: t('start.progress.new_save') },
          { state: 'todo', label: t('start.progress.identify') },
          { state: 'todo', label: t('start.progress.enter') },
        ],
      };
      phase = 'progress';
      render();
      const started = await singlePlayer({ action: 'new', empire: setup.empire, empire_label: setup.empire_label,
        values: setup.values, randomize: setup.randomize, config_id: setup.config_id },
      (job) => setStep(0, 'active', t(`login.job.${job.state || 'queued'}`, { default: t('start.progress.launch_hint') })));
      if (disposed) return;
      if (!started.ok) return fail(0, `${t('start.progress.new_failed')}: ${started.message}`);
      refreshEnvironment();
      setStep(1, 'active', t('start.progress.new_wait_hint'));
      const deadline = Date.now() + NEW_GAME_WAIT;
      let ready = false;
      while (!ready && !disposed) {
        const status = await singlePlayer({ action: 'status' });
        if (status.ok && status.data && status.data.paused === true) ready = true;
        else if (status.ok && status.data && status.data.paused === false) setStep(1, 'active', t('start.progress.new_unpause_hint'));
        else if (/pause once/i.test(status.message || '')) setStep(1, 'active', t('start.progress.new_unpause_hint'));
        if (!ready) {
          if (Date.now() > deadline) return fail(1, t('start.progress.new_timeout'));
          await new Promise((r) => setTimeout(r, 3000));
        }
      }
      if (disposed) return;
      setStep(2, 'active');
      const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
      const saved = await singlePlayer({ action: 'save', name: `ogas_start_${stamp}` });
      if (!saved.ok || saved.data.outcome !== 'confirmed' || !saved.data.result?.path) {
        return fail(2, `${t('start.progress.new_save_failed')}: ${saved.message || saved.data?.detail || saved.data?.outcome || ''}`);
      }
      const wanted = String(saved.data.result.path).replace(/\\/g, '/').toLowerCase();
      let save = null;
      for (let attempt = 0; attempt < 10 && !save && !disposed; attempt++) {
        const listed = await api.get('saves', { timeoutMs: LONG });
        save = listed.ok ? (listed.data.saves || []).find((s) => String(s.path).replace(/\\/g, '/').toLowerCase().endsWith(wanted)) : null;
        if (listed.ok) saves = listed.data;
        if (!save) await new Promise((r) => setTimeout(r, 1500));
      }
      if (!save) return fail(2, t('start.progress.new_save_missing', { path: saved.data.result.path }));
      setStep(2, 'done', fileName(save.path));
      const found = await identify(save, 3);
      if (!found || disposed) return;
      setStep(4, 'active');
      progress.done = true;
      finish(found.identity, { save, inspect: found.inspect });
    }

    function openEmpire(key) {
      tab = 'empires';
      render();
      studio.open(key);
    }

    // ------------------------------------------------------------------ data
    async function pollLogs() {
      if (!desktop?.backend?.logs) return;
      try {
        const lines = await desktop.backend.logs();
        if (Array.isArray(lines)) { logLines = lines.slice(-40); if (phase === 'backend') renderBackend(); }
      } catch { /* logs are optional */ }
    }

    async function restartBackend() {
      errorMsg = null;
      try { await desktop.backend.restart(); } catch (e) { errorMsg = String(e.message || e); }
      render();
    }

    let backendShown = null;
    const backendSignature = () => JSON.stringify([backendPhase, backendInfo.message, backendInfo.restartAttempt, logLines.slice(-8)]);
    function renderBackend() {
      const signature = backendSignature();
      if (signature === backendShown) return;
      backendShown = signature;
      render();
    }

    function onBackend(st) {
      if (!st || disposed) return;
      backendInfo = st;
      const prev = backendPhase;
      backendPhase = st.phase;
      if ((phase === 'checking' || phase === 'identity_error') && st.phase !== 'ready') {
        identityAttempt++;
        phase = 'backend';
      }
      if (phase === 'backend' || prev !== backendPhase) {
        if (st.phase === 'ready' && phase === 'backend') { sound.play('relay'); checkIdentity(); } else if (phase === 'backend') renderBackend();
      }
    }

    async function checkIdentity() {
      const attempt = ++identityAttempt;
      errorMsg = null;
      phase = 'checking';
      render();
      clearInterval(logTimer);
      let res = await api.get('identity', { timeoutMs: IDENTITY_TIMEOUT });
      if (disposed || attempt !== identityAttempt) return;
      if (!res.ok && res.error.kind === 'transport') {
        res = await api.get('identity', { timeoutMs: IDENTITY_TIMEOUT });
        if (disposed || attempt !== identityAttempt) return;
      }
      if (!res.ok) {
        errorMsg = res.error.message;
        phase = 'identity_error';
        render();
        return;
      }
      existing = res.data?.identity || null;
      if (existing?.verified && resumeVerified) { sound.play('relay'); finish(existing, { resumed: true }); return; }
      phase = 'home';
      loadSaves();
      refreshEnvironment({ full: true });
      clearInterval(environmentTimer);
      environmentTimer = setInterval(() => {
        if (phase === 'home') refreshEnvironment({ full: gameState() !== 'idle' || launch?.session_launch?.status === 'launched' });
      }, ENVIRONMENT_POLL);
      render();
    }

    async function loadSaves() {
      saves = null;
      savesError = null;
      if (phase === 'home' && tab === 'continue') render();
      const q = directory ? `?directory=${encodeURIComponent(directory)}` : '';
      const res = await api.get(`saves${q}`, { timeoutMs: LONG });
      if (disposed) return;
      if (res.ok) saves = res.data || { saves: [], roots: [] };
      else savesError = res.error;
      if (phase === 'home') render();
    }

    async function chooseDir() {
      try {
        const d = await desktop.dialogs.chooseDirectory(t('login.choose_dir'));
        if (d) { directory = d; loadSaves(); }
      } catch (e) { errorMsg = String(e.message || e); render(); }
    }
    async function chooseFile() {
      try {
        const p = await desktop.dialogs.chooseSave(t('login.choose_file'));
        if (p) openSave({ path: p, file: fileName(p) }, 'bridge');
      } catch (e) { errorMsg = String(e.message || e); render(); }
    }

    ctx.onLocaleChange = () => { newGame = null; studio = null; render(); };

    // start
    if (desktop?.backend) {
      unsubBackend = desktop.backend.onStateChanged ? desktop.backend.onStateChanged(onBackend) : null;
      desktop.backend.state().then(onBackend).catch((e) => { backendInfo = { message: String(e.message || e) }; render(); });
      if (desktop.app?.info) desktop.app.info().then((result) => { if (result.ok) { appInfo = result.data; render(); } });
      logTimer = setInterval(pollLogs, 1200);
      pollLogs();
    }
    render();
  });
}
