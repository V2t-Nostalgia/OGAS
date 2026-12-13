import { test } from 'node:test';
import assert from 'node:assert/strict';
import { automaticPauseLabel, automaticPauseDetail, pauseWindowWithCounts, visiblePauseWindow } from '../js/logic/automatic-pause.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

const translate = catalog => (key, params = {}) => {
  assert.ok(catalog[key], key);
  return catalog[key].replace(/\{(\w+)\}/g, (_, name) => String(params[name]));
};

test('pause states and player priority display in English and Chinese', () => {
  const window = { roles: ['economy', 'military'], phase: 'deciding' };
  assert.equal(automaticPauseLabel(translate(zh), window), 'OGAS 已暂停游戏：经济与内政 / 军事决策中');
  assert.match(automaticPauseLabel(translate(en), window), /OGAS paused the game/);
  window.phase = 'not_resumed';
  window.reason = 'pause_changed_since_ogas_paused';
  assert.equal(automaticPauseLabel(translate(zh), window), '暂停控制权已交还给你');
  assert.equal(automaticPauseLabel(translate(en), undefined), null);
});

test('event details distinguish zero submissions, deadline and interruption', () => {
  const window = { roles: ['economy'], phase: 'resumed', decision: 'deadline', duration_seconds: 60, submitted: 0 };
  assert.equal(automaticPauseLabel(translate(zh), window), '暂停核对与提交超时，OGAS 已恢复游戏');
  assert.equal(automaticPauseLabel(translate(zh), { ...window, reason: 'game_running_after_resume_request' }), '游戏已运行，恢复来源未确认。');
  assert.match(automaticPauseDetail(translate(zh), window), /部门：经济与内政 · 60 秒 · 提交：0 条 · 核对与提交已达时间上限/);
  assert.match(automaticPauseLabel(translate(en), { phase: 'interrupted' }), /previous OGAS pause is unresolved/);
});

test('a player pause uses a localized instruction and shows ready actions', () => {
  const pause = { phase: 'external_pause', waiting: 2 };
  assert.match(automaticPauseLabel(translate(en), pause), /Stellaris/);
  assert.match(automaticPauseDetail(translate(en), pause), /Ready actions waiting: 2/);
  assert.match(automaticPauseLabel(translate(zh), pause), /Stellaris 在 OGAS 之外暂停/);
  assert.match(automaticPauseDetail(translate(zh), pause), /请返回 Stellaris.*等待提交的已就绪动作：2 项/);
});

test('pause refusals show localized causes', () => {
  for (const [reason, message] of [
    ['pause_control_not_permitted', /no pause permission/],
    ['pause_not_made_by_ogas', /belongs to the player or the game/],
    ['pause_changed_since_ogas_paused', /Pause control returned to you/],
    ['session_control_requires_bound_session', /pause the game once to bind the verified session/],
    ['multiplayer_host_attempt', /[Mm]ultiplayer/],
  ]) {
    const window = { phase: 'not_resumed', reason };
    assert.match(automaticPauseLabel(translate(en), window), message);
    assert.ok(!automaticPauseLabel(translate(zh), window).includes(reason));
  }
});

test('after opt-out the crown keeps live or unresolved windows and leaves settled windows in the event history', () => {
  const window = { phase: 'resumed', window_id: 'first' };
  assert.equal(visiblePauseWindow({ enabled: false, window }), null);
  assert.equal(visiblePauseWindow({ enabled: true, window }), window);
  for (const phase of ['deciding', 'submitting', 'resuming', 'interrupted']) {
    const changed = { phase, window_id: 'second' };
    assert.equal(visiblePauseWindow({ enabled: false, window: changed }), changed);
  }
});

test('current review and ready orders replace a prior settled window', () => {
  const t = translate(zh);
  const settings = { enabled: true, planning: true, window: { phase: 'resumed', window_id: 'prior' } };
  assert.equal(automaticPauseLabel(t, visiblePauseWindow(settings)), '部门正在审议，游戏继续运行');
  const ready = visiblePauseWindow({ ...settings, waiting_for_pause: 2 });
  assert.equal(automaticPauseLabel(t, ready), '计划已就绪，等待下一次暂停');
  assert.match(automaticPauseDetail(t, ready), /2 项.*部门正在审议/);
  assert.equal(automaticPauseLabel(t, visiblePauseWindow({ ...settings, waiting_for_pause: 2 }, true)), '部门正在审议');
  assert.equal(visiblePauseWindow({ ...settings, permission_issue: 'session_control_requires_bound_session' }), null);
  const submitting = { phase: 'submitting', player_pause: true };
  assert.equal(automaticPauseLabel(t, visiblePauseWindow({ ...settings, window: submitting })), '正在你的暂停期间核对并提交');
  assert.equal(automaticPauseLabel(t, { phase: 'not_resumed', reason: 'game_already_running' }), '游戏已在运行');
  assert.equal(automaticPauseLabel(t, visiblePauseWindow({ enabled: true, window: { phase: 'player_paused' } }, false)), '游戏已在运行');
  assert.match(automaticPauseLabel(t, { phase: 'planning_deadline' }), /部门审议已达时间上限/);
});

test('later counts replace the same player-owned window without adding the subset twice', () => {
  const t = translate(en);
  const initial = { window_id: 'held', phase: 'player_paused', player_pause: true,
    submitted: 0, submitted_during_player_pause: 0, decision: 'no_actions' };
  assert.match(automaticPauseDetail(t, initial), /Submissions: 0 · Submitted during your pause: 0/);
  const updated = pauseWindowWithCounts(initial, { window_id: 'held', submitted: 2, submitted_during_player_pause: 1 });
  const detail = automaticPauseDetail(t, updated);
  assert.match(detail, /Submissions: 2 · Submitted during your pause: 1/);
  assert.match(detail, /leave the game paused.*authorized orders.*revoke write permissions or turn off autonomous governance/);
  assert.doesNotMatch(detail, /submitted no actions/);
  assert.equal(pauseWindowWithCounts(initial, { window_id: 'other', submitted: 5 }), initial);
});

test('popup text uses the matching localized name and does not show an internal event key', () => {
  const t = translate(zh);
  const window = { phase: 'external_pause', waiting: 2, cause: { kind: 'event_popup', event_key: 'country.50' } };
  const playerEvents = { items: [{ event_key: 'country.50', title: '宜居星球调查' }] };
  assert.equal(automaticPauseLabel(t, window, playerEvents), '游戏因事件弹窗暂停，等你回到游戏里处理（宜居星球调查）');
  assert.equal(automaticPauseLabel(t, window, { items: [{ event_key: 'country.51', title: '其他事件' }] }),
    '游戏因事件弹窗暂停，等你回到游戏里处理');
  assert.equal(automaticPauseLabel(t, { ...window, cause: { kind: 'unknown' } }), automaticPauseLabel(t, { phase: 'external_pause' }));
});

test('live external pause supersedes a completed window and clears when the game runs', () => {
  const t = translate(en);
  const window = { phase: 'resumed', submitted: 1 };
  const external_pause = { waiting: 0, cause: { kind: 'event_popup', event_key: 'country.50' } };
  const pause = { enabled: true, window, external_pause };
  const active = visiblePauseWindow(pause, true);
  assert.equal(active.phase, 'external_pause');
  assert.match(automaticPauseDetail(t, active), /Ready actions waiting: 0/);
  assert.equal(visiblePauseWindow({ ...pause, external_pause: null, planning: true }, false).phase, 'planning');
  assert.equal(visiblePauseWindow(pause, false), window);
  assert.equal(visiblePauseWindow({ ...pause, external_pause: null }, true), null);
  assert.equal(visiblePauseWindow({ enabled: true, window: active }, false), null);
  assert.equal(visiblePauseWindow({ ...pause, enabled: false }, true), null);
});
test('the save guard supersedes external pauses and settled windows until the scoped read is idle', () => {
  const pause = { enabled: true, external_pause: { waiting: 1 }, window: { phase: 'resumed' } };
  for (const [source, saving, phase, enText, zhText] of [
    ['runtime', true, 'saving', /Stellaris is saving/, /正在存档/],
    ['runtime', null, 'save_state_unknown', /confirm whether/, /等待确认/],
    ['month_boundary', null, 'monthly_save_wait', /start-of-month/, /月初停顿/],
  ]) {
    const visible = visiblePauseWindow({ ...pause, save_guard: { source, save_in_progress: saving, waiting: true } }, true);
    assert.equal(visible.phase, phase);
    assert.match(automaticPauseLabel(translate(en), visible), enText);
    assert.match(automaticPauseLabel(translate(zh), visible), zhText);
  }
  assert.equal(visiblePauseWindow({
    ...pause, save_guard: { source: 'runtime', save_in_progress: false, waiting: false },
  }, true).phase, 'external_pause');
});
