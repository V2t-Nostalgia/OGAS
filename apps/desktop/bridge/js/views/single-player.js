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
  const name = key ? t('single.modal.' + key) : result.modal_window || t('single.modal.other');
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
  return [...reasons.map(key => t('single.' + key)), state.game_date].filter(Boolean).join(' ');
}

export function createSinglePlayer({ api, t, i18n, store, data: views }) {
  const lang = i18n.locale.startsWith('zh') ? 'zh-CN' : 'en';
  const msg = (k) => t(`single.${k}`);
  const local = (v, fallback) => v?.[lang] || v?.en || fallback;
  const actionBar = (...items) => h('div', { class: 'sp-actions' }, items);
  const field = (label, input) => h('label', { class: 'sp-field' }, h('span', null, label), input);
  const option = (value, label, selected, disabled) => h('option', { value, selected, disabled }, label);
  const status = h('output', { role: 'status', 'aria-live': 'polite' });
  const setup = h('div');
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

  function control(action, build = () => ({}), render, watch = [], validate = () => '') {
    let approved;
    const approve = h('input', { type: 'checkbox', 'aria-label': msg('allow') + ' ' + msg(action) });
    const hint = h('small');
    const reset = () => {
      if (approve.checked) status.textContent = msg('review');
      approve.checked = false;
      approved = undefined;
      button.disabled = true;
      const warning = validate();
      approve.disabled = !!warning;
      if (hint.textContent !== warning) hint.textContent = warning;
    };
    const button = h('button', { type: 'button', disabled: true, on: { click: async () => {
      if (busy || !approve.checked) return;
      const draft = build();
      if (validate() || JSON.stringify(draft) !== approved) return reset();
      approve.checked = false;
      approved = undefined;
      button.disabled = true;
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
    approve.addEventListener('change', () => {
      if (validate() || !approve.checked) return reset();
      approved = JSON.stringify(build());
      button.disabled = false;
    });
    for (const input of watch) {
      input.addEventListener('input', reset);
      input.addEventListener('change', reset);
    }
    reset();
    return h('div', { class: 'sp-control', dataset: { action } }, h('label', null, approve, msg('allow')), button, hint);
  }

  function drawSetup({ settings, dlcs, empires }) {
    const available = (needs) => !needs?.length || needs.some((name) => dlcs.includes(name));
    const values = {};
    const randomize = {};
    const empire = h('select', null, ...[false, true].map((custom) => h('optgroup',
      { label: msg(custom ? 'custom' : 'preset') }, empires.filter(d => d.custom === custom).map(d =>
        option(d.key, (d.label || d.key) + (d.playable === false ? ' · ' + msg('unplayable') :
          d.playable == null ? ' · ' + msg('unverified') : ''), false, d.playable === false)))));
    const groups = h('div', { class: 'sp-groups' });
    const editor = h('div');
    const key = h('input', { type: 'text', value: 'ogas_', spellcheck: false });
    const script = h('textarea', { rows: 12, spellcheck: false, 'aria-label': msg('script') });
    const designBody = () => ({ key: key.value, script: script.value });
    const refresh = () => { mount(setup, h('p', null, msg('reload'))); };
    function showDesign(data) {
      key.value = data.custom ? data.key : 'ogas_' + data.key.toLowerCase();
      script.value = data.script;
      mount(editor, field(msg('key'), key), script, h('p', null, msg('changes')),
        actionBar(...['create', 'edit', 'delete'].map(k => control(k, designBody, refresh, [key, script], () => {
          if (!/^ogas_[a-z0-9_]{1,48}$/.test(key.value)) return msg('keyHint');
          if (k !== 'create' && (!data.custom || data.key !== key.value)) return msg('copyOnly');
          return k !== 'delete' && !script.value.trim() ? msg('scriptHint') : '';
        }))));
    }
    empire.addEventListener('change', () => mount(editor));
    function draw(preserve = false) {
      const opened = new Set(Array.from(groups.querySelectorAll('details[open]'), el => el.dataset.group));
      const sections = new Map();
      for (const row of settings) {
        const id = row.tab + '/' + row.category;
        if (!sections.has(id)) {
          const grid = h('div', { class: 'sp-grid' });
          const section = h('details', { open: opened.has(id) || (!preserve && !sections.size), dataset: { group: id } },
            h('summary', null, local(row.tab_label, '') + ' / ' + local(row.group_label, row.category)), grid);
          sections.set(id, { section, grid });
        }
        const k = row.key;
        const spec = row.by_size?.[values.galaxy_size] || row;
        const enabled = available(row.dlc_any);
        const selected = values[k] ?? spec.default;
        if (enabled) values[k] = selected;
        const label = (row.selection === 'exclude' ? msg('exclude') + ' ' : '') +
          local(row.label, k) + (row.checked_label ? ' · ' + local(row.checked_label, '') : '');
        let input;
        if (row.type === 'boolean') {
          input = h('input', { type: 'checkbox', checked: selected, disabled: !enabled,
            on: { change: e => { values[k] = e.target.checked; } } });
        } else {
          const multi = row.type === 'set';
          const choices = optionsFor(row, values.galaxy_size);
          input = h('select', { multiple: multi, disabled: !enabled, on: { change: e => {
            values[k] = multi ? Array.from(e.target.selectedOptions, el => el.value) : choices[e.target.selectedIndex];
            if (k === 'galaxy_size') {
              for (const other of settings) if (other.by_size) delete values[other.key];
              draw(true);
            }
          } } }, choices.map(v => {
            const needs = row.dlc_by_value?.[v];
            const text = v === row.off ? msg('off') : local(row.option_labels?.[v], row.year_origin ? v + row.year_origin : String(v));
            return option(v, text + (available(needs) ? '' : ' · ' + needs.join(' / ')),
              multi ? selected.includes(v) : v === selected, !available(needs));
          }));
        }
        const extra = row.storage.randomize_key && enabled ? field(msg('random'),
          h('input', { type: 'checkbox', checked: !!randomize[k],
            on: { change: e => { randomize[k] = e.target.checked; } } })) : null;
        sections.get(id).grid.appendChild(h('div', null, field(label, input), extra,
          enabled ? null : h('small', null, msg('requires') + ' ' + row.dlc_any.join(' / '))));
      }
      mount(groups, ...Array.from(sections.values(), item => item.section));
    }
    function validateSetup() {
      if (!empire.value) return msg('chooseEmpire');
      const labels = Object.fromEntries(settings.map(r => [r.key, local(r.label, r.key)]));
      for (const row of settings) {
        if (row.after && values[row.key] <= values[row.after])
          return labels[row.key] + ' > ' + labels[row.after];
        if (row.max_key && values[row.key] > values[row.max_key])
          return labels[row.key] + ' ≤ ' + labels[row.max_key];
      }
      return '';
    }
    draw();
    mount(setup, field(msg('empire'), empire), control('design', () => ({ key: empire.value }), showDesign,
      [empire], () => empire.value ? '' : msg('chooseEmpire')), editor,
      h('p', null, msg('sizeHint')), groups, h('p', null, msg('startHint')),
      control('new', () => ({ empire: empire.value, values, randomize }), null, [empire, groups], validateSetup));
  }

  function drawSaves({ saves, running, main_menu }) {
    const list = h('select', null, saves.map((path, i) => option(path, path.slice(11), i === 0, false)));
    mount(session, saves.length ? field(msg('latest'), list) : h('p', null, msg('empty')),
      h('p', { class: 'sp-warning' }, main_menu ? msg('menuHint') : running ? msg('loss') : msg('startHint')),
      saves.length ? control('load', () => ({ path: list.value }), null, [list]) : null,
      running && !main_menu ? control('menu') : null);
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
  mount(controls, control('setup', undefined, drawSetup), setup,
    h('details', null, h('summary', null, msg('files')), control('saves', undefined, drawSaves), session),
    h('details', null, h('summary', null, msg('time')), clock));
  return h('section', { class: 'sp-panel' }, h('h3', null, msg('title')),
    h('p', null, msg('policy')), status, controls);
}
