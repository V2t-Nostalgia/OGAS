import { h, mount } from '../core/dom.js';
import { revocationText, roomLockText } from '../logic/execution.js';
import { guardView } from '../logic/launch.js';
import { waitForJob } from '../core/api.js';

export function optionsFor(row, size) {
  const spec = row.by_size?.[size] ?? row;
  if (spec.values) return spec.values;
  const count = Math.round((spec.max - spec.min) / spec.step);
  return [...Array.from({ length: count + 1 }, (_, i) => Number((spec.min + spec.step * i).toFixed(6))),
    ...(spec.extra || [])];
}

export function menuModalNotice(t, result) {
  const keys = {
    start_screen: 'startScreen', mainmenu_overlay: 'menuOverlay', save_load_overlay: 'saveLoad',
    saving_window: 'saving', endscreen: 'endScreen', ingame_mp_lobby: 'lobby',
    input_blocker: 'inputBlocker', gui_modal_counter: 'other',
  };
  const key = keys[result.modal_kind];
  const name = key ? t(`single.modal.${key}`) : result.modal_window || t('single.modal.other');
  return t('single.menuModalBlocked', { name });
}

export function advanceNotice(t, data) {
  const state = data.result || {};
  const code = state.stop_status || data.detail;
  const reasons = [];
  if (state.target_overshot || data.detail === 'run_until_target_overshot' || code === 'run_until_target_overshot')
    reasons.push('overshot');
  if (code === 'run_until_multiplayer_locked') reasons.push('advanceMultiplayer');
  if (code === 'run_until_pause_locked' || code === 'clock_not_available') reasons.push('pauseLocked');
  if (code === 'run_until_authorization_expired' || state.authorization_expired) reasons.push('expired');
  if (code === 'run_until_pause_not_delivered') reasons.push('notDelivered');
  if (code === 'run_until_pause_observation_unavailable') reasons.push('noClock');
  if (code === 'clock_session_changed_no_retry') reasons.push('changedClock');
  if (data.emergency_pause) {
    reasons.push(data.emergency_pause === 'paused' ? 'advanceStopped'
      : state.terminal_pause_posted ? 'pausePosted' : 'advanceUnsafe');
  }
  if (!reasons.length) return '';
  return [...reasons.map(key => t(`single.${key}`)), state.game_date].filter(Boolean).join(' ');
}

export function createSinglePlayer({ api, t, i18n, store, data: views, returnToLogin: returnToStart }) {
  const lang = i18n.locale.startsWith('zh') ? 'zh-CN' : 'en';
  const msg = (k) => t(`single.${k}`);
  const local = (v, fallback) => v?.[lang] || v?.en || fallback;
  const actionBar = (...items) => h('div', { class: 'sp-actions' }, items);
  const field = (label, input) => h('label', { class: 'sp-field' }, h('span', null, label), input);
  const option = (value, label, selected, disabled) => h('option', { value, selected, disabled }, label);
  const status = h('output', { role: 'status', 'aria-live': 'polite' });
  const session = h('div');
  const clock = h('div');
  const controls = h('fieldset', { class: 'sp-controls' });
  let busy = false;

  function failure(error) {
    const detail = error?.message || msg('unknown');
    const guard = guardView(store?.get('launch')?.data, store?.get('status')?.data);
    let lock;
    if (guard?.state === 'locked') {
      lock = guard.revoked ? revocationText(t, guard.reason || 'multiplayer_locked')
        : roomLockText(t, guard.room, false) || t(guard.key || 'execution.grant.multiplayer_locked');
    } else if (/multiplayer_locked|multiplayer_autonomy_revoked/.test(detail)) {
      lock = revocationText(t, 'multiplayer_locked');
    }
    const reasons = [
      [/close the game/i, 'closeGame'], [/single.player|no running campaign|read.only planning|pause once/i, 'noSession'],
      [/save name already exists/i, 'duplicateSave'], [/design file changed|changed outside/i, 'changed'],
      [/only an OGAS copy/i, 'copyOnly'], [/unsupported|unknown (command|action|operation)/i, 'unsupported'],
      [/timeout|timed out|already recorded|unknown|uncertain/i, 'unknown'],
    ];
    const reason = reasons.find(([match]) => match.test(detail))?.[1];
    mount(status, h('span', null, lock || msg(reason || 'failed')),
      h('details', null, h('summary', null, msg('details')), h('pre', null, detail)));
  }

  // One button per operation. Pressing it is the player's decision; an operation that
  // discards unsaved progress asks once more in place before it runs.
  function control(action, build = () => ({}), render, watch = [], validate = () => '', { confirm = false } = {}) {
    const hint = h('small');
    let armed = null;
    const disarm = () => {
      clearTimeout(armed);
      armed = null;
      button.textContent = msg(action);
      button.classList.remove('sp-armed');
    };
    const refresh = () => {
      const warning = validate();
      button.disabled = !!warning;
      if (hint.textContent !== warning) hint.textContent = warning;
      disarm();
    };
    const button = h('button', { type: 'button', on: { click: async () => {
      if (busy || validate()) return refresh();
      if (confirm && !armed) {
        button.textContent = msg('confirm_' + action);
        button.classList.add('sp-armed');
        armed = setTimeout(disarm, 4500);
        return;
      }
      disarm();
      const draft = build();
      busy = controls.disabled = true;
      status.textContent = msg('working');
      try {
        const body = { ...draft, action, locale: lang, id: crypto.randomUUID().replaceAll('-', ''), authorize: action, confirm: true };
        const response = await api.post('launch/single-player', body, { timeoutMs: 70000 });
        if (!response.ok) throw new Error(response.error.message);
        let data = response.data;
        if (data.job) {
          const done = await waitForJob(api, data.job, { intervalMs: 1000 });
          if (!done.ok) throw new Error(done.error?.message || msg('unknown'));
          data = done.job.result;
          if (data.status !== 'launched') throw new Error(data.detail || data.reason_code || data.status);
        }
        if (action === 'menu') {
          if (data.result?.state === 'not_executed') {
            status.textContent = data.result.modal_state === 'blocked'
              ? menuModalNotice(t, data.result) : msg('menuNotExecuted');
            return;
          }
          if (data.result?.state === 'pending') {
            status.textContent = msg('menuUnconfirmed');
            return;
          }
          if (data.detail === 'session_menu_blocked') {
            status.textContent = msg('menuBlocked');
            return;
          }
          if (data.detail === 'session_menu_unconfirmed' || data.result?.state === 'queued') {
            status.textContent = msg('menuUnconfirmed');
            return;
          }
          if (data.outcome === 'confirmed') {
            mount(session);
            views?.refresh('status');
            views?.refreshManaged();
          }
        }
        if (action === 'run_until') {
          const notice = advanceNotice(t, data);
          if (notice) { status.textContent = notice; return; }
        }
        if (data.outcome && data.outcome !== 'confirmed') throw new Error([data.outcome, data.detail, data.request_id].filter(Boolean).join(' · '));
        if (action === 'load' && data.outcome === 'confirmed') {
          for (const key of ['status', 'selection', 'overview', 'modules']) views?.refresh(key);
          views?.refreshManaged();
        }
        const result = data.result || data;
        render?.(result);
        const validation = action === 'validate' ? (!result.found ? 'missing' :
          result.allowed && result.valid ? 'playable' : 'invalid') : null;
        const state = validation || result.stopped_because || result.state || result.status;
        status.textContent = [msg(action), state ? msg(state) : msg('done'), result.path,
          result.game_date ?? result.campaign?.date, result.speed != null ? msg('speed') + ' ' + result.speed : '',
          result.paused != null ? msg(result.paused ? 'paused' : 'resumed') : ''].filter(Boolean).join(' · ');
      } catch (err) { failure(err); }
      finally { busy = controls.disabled = false; }
    } } }, msg(action));
    for (const input of watch) {
      input.addEventListener('input', refresh);
      input.addEventListener('change', refresh);
    }
    refresh();
    return h('div', { class: 'sp-control', dataset: { action } }, button, hint);
  }

  function drawSaves({ saves, running, main_menu }) {
    const list = h('select', null, saves.map((path, i) => option(path, path.slice(11), i === 0, false)));
    const inCampaign = running && !main_menu;
    mount(session, saves.length ? field(msg('latest'), list) : h('p', null, msg('empty')),
      h('p', { class: 'sp-warning' }, main_menu ? msg('menuHint') : running ? msg('loss') : msg('startHint')),
      actionBar(saves.length ? control('load', () => ({ path: list.value }), null, [list], undefined, { confirm: inCampaign }) : null,
        inCampaign ? control('menu', undefined, undefined, undefined, undefined, { confirm: true }) : null));
  }
  const name = h('input', { type: 'text', maxLength: 64 });
  const speed = h('select', null, [0,1,2,3,4].map(v => option(v, msg('rate' + v), v === 2, false)));
  const date = h('input', { type: 'text', placeholder: '2200.02.01' });
  const limit = h('input', { type: 'number', min: 1, max: 40, value: 30 });
  const gameKey = h('input', { type: 'text', placeholder: 'ogas_example' });
  mount(clock, h('p', null, msg('clockHint')), actionBar(control('status'), control('pause'), control('resume')),
    actionBar(field(msg('speed'), speed), control('speed', () => ({ speed: Number(speed.value) }), null, [speed])),
    actionBar(field(msg('dateField'), date), field(msg('seconds'), limit),
      control('run_until', () => ({ date: date.value, seconds: Number(limit.value) }), null, [date, limit], () =>
        /^\d{4}\.(0[1-9]|1[0-2])\.(0[1-9]|[12]\d|30)$/.test(date.value) &&
        Number.isInteger(Number(limit.value)) && Number(limit.value) >= 1 && Number(limit.value) <= 40 ? '' : msg('dateHint'))),
    actionBar(field(msg('gameKey'), gameKey), control('validate', () => ({ key: gameKey.value }), null, [gameKey],
      () => /^[\w. -]{1,120}$/.test(gameKey.value || '') && gameKey.value.trim() ? '' : msg('designHint'))),
    actionBar(field(msg('saveName'), name), control('save', () => ({ name: name.value }), null, [name],
      () => /^[\p{L}\p{N}_ -]{1,64}$/u.test(name.value || '') && name.value.trim() === name.value ? '' : msg('nameHint'))));
  const filesBox = h('div', null, h('p', null, msg('listHint')), control('saves', undefined, drawSaves), session);
  mount(controls, h('h4', null, msg('files')), filesBox, h('h4', null, msg('time')), clock);
  return h('section', { class: 'sp-panel' }, h('h3', null, msg('sessionTitle')),
    h('p', null, msg('sessionPolicy')),
    returnToStart ? h('p', null, h('button', { type: 'button', class: 'sp-link', on: { click: returnToStart } }, msg('toStart'))) : null,
    status, controls);
}
