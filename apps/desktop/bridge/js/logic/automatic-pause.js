import { fmtNumber } from '../core/format.js';

const STATUS = {
  requesting: 'pause.requesting', deciding: 'pause.deciding', resuming: 'pause.resuming',
  resumed: 'pause.resumed', not_resumed: 'pause.not_resumed', interrupted: 'pause.interrupted',
  interrupted_running: 'pause.interrupted_running',
  pause_rejected: 'pause.rejected', pause_unconfirmed: 'pause.unconfirmed',
  submitting: 'pause.submitting', player_paused: 'pause.player_paused', external_pause: 'pause.external',
  planning: 'pause.planning', waiting_for_pause: 'pause.waiting_for_pause', planning_deadline: 'pause.planning_deadline',
  saving: 'pause.saving', save_state_unknown: 'pause.save_state_unknown',
  monthly_save_wait: 'pause.monthly_save_wait',
};
const ACTIVE = ['requesting', 'deciding', 'submitting', 'resuming', 'interrupted'];
const BINDING_REQUIRED = 'session_control_requires_bound_session';
const REASON = {
  pause_changed_since_ogas_paused: 'pause.reason.player',
  not_paused: 'pause.reason.player',
  pause_not_made_by_ogas: 'pause.reason.other',
  already_paused_not_by_ogas: 'pause.reason.other',
  pause_locked: 'pause.reason.locked',
  pause_session_changed: 'pause.reason.session',
  pause_control_campaign_changed: 'pause.reason.session',
  session_control_requires_bound_session: 'pause.reason.bind',
  pause_control_not_permitted: 'pause.reason.permission',
  pause_permission_transport_unconfirmed: 'pause.reason.unconfirmed',
  pause_state_unconfirmed_after_post: 'pause.reason.unconfirmed',
  resume_transport_unconfirmed: 'pause.reason.unconfirmed',
  pause_transport_unconfirmed: 'pause.reason.unconfirmed',
};
const DECISION = {
  deadline: 'pause.end.deadline', department_error: 'pause.end.department_error',
  backend_error: 'pause.end.backend_error', shutdown: 'pause.end.shutdown',
  disabled: 'pause.end.disabled',
  no_actions: 'pause.end.no_actions', completed: 'pause.end.completed',
};

export function visiblePauseWindow(pause, paused) {
  const window = pause?.window?.phase === 'external_pause' ? null : pause?.window;
  if (pause?.enabled && !pause.permission_issue && pause.save_guard?.waiting) {
    const guard = pause.save_guard;
    return { phase: guard.source === 'month_boundary' ? 'monthly_save_wait'
      : guard.save_in_progress === true ? 'saving' : 'save_state_unknown' };
  }
  if (pause?.enabled && !pause.permission_issue && paused !== false && pause.external_pause) {
    return { ...pause.external_pause, phase: 'external_pause' };
  }
  if (ACTIVE.includes(window?.phase)) return window;
  if (!pause?.enabled) return null;
  if (pause.permission_issue) {
    // The settings page already shows the first-pause instruction.
    return pause.permission_issue === BINDING_REQUIRED ? null : { phase: 'pause_rejected', reason: pause.permission_issue };
  }
  if (pause.capability?.reason === 'adapter_without_pause_control') return null;
  if (pause.waiting_for_pause > 0 && paused !== true) {
    return { phase: 'waiting_for_pause', waiting: pause.waiting_for_pause, planning: pause.planning };
  }
  if (pause.planning) return { phase: 'planning', paused };
  if (window?.phase === 'resumed' && paused === true) return null;
  if (paused === false && window?.phase === 'player_paused') {
    return { phase: 'not_resumed', reason: 'game_already_running' };
  }
  return window;
}

export function externalPauseCount(t, window) {
  return Number.isInteger(window.waiting) ? t('pause.external.waiting', { n: fmtNumber(window.waiting) }) : '';
}

export function automaticPauseLabel(t, window, playerEvents) {
  if (window?.phase === 'external_pause' && window.cause?.kind === 'event_popup') {
    const key = window.cause.event_key;
    const name = key && playerEvents?.items?.find(event => event.event_key === key)?.title;
    return name && name !== key ? t('pause.external.popup_named', { name }) : t('pause.external.popup');
  }
  if (window?.phase === 'submitting' && window.player_pause) return t('pause.submitting_player');
  if (window?.phase === 'planning' && window.paused === true) return t('pause.planning_paused');
  if (window?.reason === 'game_running_after_resume_request') return t('pause.running_unattributed');
  if (window?.reason === 'game_already_running' && window.phase === 'not_resumed') return t('pause.already_running');
  const key = STATUS[window?.phase];
  if (!key) return null;
  const roles = (window.roles || []).map(role => t(`role.${role}`)).join(' / ');
  const code = window.reason?.split(':')[0];
  if (window.phase === 'resumed' && window.decision === 'deadline') return t('pause.deadline_resumed');
  if (window.phase === 'not_resumed' && REASON[code] === 'pause.reason.player') return t('pause.player_control');
  const reason = code?.startsWith('multiplayer_') ? 'execution.grant.multiplayer_locked' : REASON[code];
  return t(key, { roles, reason: t(reason || 'pause.reason.unavailable') });
}

export function pauseWindowWithCounts(window, latest) {
  if (!window?.window_id || window.window_id !== latest?.window_id) return window;
  return { ...window, player_pause: latest.player_pause ?? window.player_pause,
    submitted: latest.submitted ?? window.submitted,
    submitted_during_player_pause: latest.submitted_during_player_pause ?? window.submitted_during_player_pause };
}

export function automaticPauseDetail(t, window) {
  if (window.phase === 'external_pause') {
    return [window.cause?.kind === 'event_popup' ? t('pause.external.popup_help') : t('pause.external.help'),
      externalPauseCount(t, window)]
      .filter(Boolean).join(' · ');
  }
  if (window.phase === 'waiting_for_pause') {
    return [window.waiting ? t('pause.external.waiting', { n: fmtNumber(window.waiting) }) : null,
      window.planning ? t('pause.planning') : null]
      .filter(Boolean).join(' · ');
  }
  const roles = (window.roles || []).map(role => t(`role.${role}`)).join(' / ');
  const playerOwnsPause = window.phase === 'player_paused' ||
    (window.phase === 'not_resumed' && ['pause.reason.player', 'pause.reason.other'].includes(REASON[window.reason?.split(':')[0]]));
  const decision = window.decision === 'no_actions' && window.submitted > 0 ? null : DECISION[window.decision];
  return [
    playerOwnsPause ? t('pause.player_control.help') : null,
    roles ? t('pause.event.roles', { roles }) : null,
    window.duration_seconds == null ? null : t('pause.event.duration', { n: fmtNumber(window.duration_seconds) }),
    window.submitted == null ? null : t('pause.event.submitted', { n: fmtNumber(window.submitted) }),
    window.player_pause && Number.isInteger(window.submitted_during_player_pause)
      ? t('pause.event.submitted_player', { n: fmtNumber(window.submitted_during_player_pause) }) : null,
    window.discarded ? t('pause.event.discarded', { n: fmtNumber(window.discarded) }) : null,
    decision ? t(decision) : null,
    window.phase === 'resumed' && window.submitted > 0 ? t('pause.save_receipts') : null,
  ].filter(Boolean).join(' · ');
}
