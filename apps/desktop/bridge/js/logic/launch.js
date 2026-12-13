// Game launch, session mode and mod playsets over GET status / launch / playsets
// (handoff 2026-11-21, T-033). DOM-free: view models and payload builders only.

// Reason codes the backend can put on a launch outcome or the session mode.
export const DEGRADE_REASONS = Object.freeze([
  'game_already_running', 'steam_not_running', 'runtime_missing', 'unsupported_game_version',
  'early_load_failed', 'guard_not_installed', 'multiplayer_latched', 'runtime_unreachable',
  'launch_failed', 'loader_failed', 'mod_set_mismatch', 'operator_requested',
  'loader_not_started', 'ogas_job_blocks_launch',
]);
// Requests refused before anything happened; the session mode does not change.
export const BLOCKING_REASONS = Object.freeze([
  'playset_required', 'playset_unresolved', 'materialization_verification_failed',
  'user_dir_missing', 'dlc_load_invalid', 'game_not_found', 'launch_configuration_invalid',
]);
export const REASON_CODES = Object.freeze([...DEGRADE_REASONS, ...BLOCKING_REASONS]);

// Mirrors iag.platform.service.READ_ONLY_RESTRICTED_FEATURES / AVAILABLE_FEATURES.
export const RESTRICTED_FEATURES = Object.freeze([
  'game_connection', 'game_actions', 'autonomous_execution', 'native_queries',
  'native_rule_validation', 'military_operations', 'diplomacy_actions', 'galaxy_meeting',
]);
export const AVAILABLE_FEATURES = Object.freeze(['save_observation', 'chat', 'advisory_plans', 'rules_query', 'playsets']);
export const PREFLIGHT_CHECKS = Object.freeze(['game_not_running', 'steam_running', 'game_found', 'runtime_present', 'game_version_supported', 'game_outlives_ogas']);
export const OUTCOME_STATUSES = Object.freeze(['launched', 'launched_plain', 'launched_degraded', 'not_launched', 'blocked', 'uncertain']);
export const MOD_STATUSES = Object.freeze(['ok', 'missing', 'descriptor_invalid', 'content_missing']);
export const VERSION_STATUSES = Object.freeze(['match', 'mismatch', 'unknown']);
export const CONSISTENCY_STATUSES = Object.freeze(['unverified', 'consistent', 'inconsistent']);
export const UPGRADE_PATHS = Object.freeze(['relaunch_via_ogas', 'restart_backend_without_flag']);
export const ORIGINS = Object.freeze(['ogas', 'copy', 'launcher_import']);
// Refusal codes in 404/409 payloads that the bridge explains in the player's language.
export const ERROR_CODES = Object.freeze([
  'launcher_database_busy', 'launcher_database_missing', 'launcher_database_unreadable', 'launcher_schema_unsupported',
  'playset_not_found', 'playset_revision_conflict', 'launch_in_progress', 'restore_conflict', 'no_backup',
  'backup_corrupt', 'playset_unresolved', 'user_dir_missing', 'dlc_load_invalid',
]);

// The session's planning mode from GET status. A backend without the T-033
// planning_mode object still reports read_only_planning (T-013).
export function planningMode(status) {
  const session = (status && status.session) || {};
  if (session.planning_mode && typeof session.planning_mode === 'object') return session.planning_mode;
  if (session.read_only_planning) {
    return { mode: 'read_only_planning', source: 'operator_flag', reason_code: 'operator_requested', restricted_features: [...RESTRICTED_FEATURES], available_features: [...AVAILABLE_FEATURES], upgrade_path: 'restart_backend_without_flag', plain_launch_available: false };
  }
  return null;
}

export function isReadOnlyPlanning(status) {
  const mode = planningMode(status);
  return !!(mode && mode.mode === 'read_only_planning');
}

// Known reason code (for message lookup) or null.
export function reasonCode(code) { return REASON_CODES.includes(code) ? code : null; }

// Action classes refused by the backend in read-only planning mode:
//  'game' (native writes) and 'live' (reaches the live session: connect, military orders).
export function modeBlocks(status, kind) {
  return (kind === 'game' || kind === 'live') && isReadOnlyPlanning(status);
}

// Which campaign the OGAS-launched game plays, from the native runtime with save fallback (status.session.campaign_binding, T-058 / T-070).
export const CAMPAIGN_STATES = Object.freeze(['bound', 'campaign_mismatch', 'unverified']);
export function campaignBinding(status) {
  const b = status && status.session && status.session.campaign_binding;
  return b && CAMPAIGN_STATES.includes(b.state) ? b : null;
}
export function campaignMismatch(status) {
  const b = campaignBinding(status);
  return b && b.state === 'campaign_mismatch' && b.actual && b.bound ? b : null;
}
export function campaignUnverified(status) {
  const b = campaignBinding(status);
  return b && b.state === 'unverified' ? b : null;
}
// Affirmative write gate (T-070): game writes are allowed ONLY when campaign_binding is
// confirmed 'bound'. Mismatch closes both 'game' and 'live' entries; 'unverified' closes
// 'game' writes while leaving observation, chat, planning and connect available.
export function campaignBlocks(status, kind) {
  if (campaignMismatch(status)) return kind === 'game' || kind === 'live';
  if (campaignUnverified(status)) return kind === 'game';
  return false;
}

// Launch outcome → display: lamp class, tier for the result chip, whether the game runs.
export function outcomeView(outcome) {
  if (!outcome || typeof outcome !== 'object') return null;
  const status = OUTCOME_STATUSES.includes(outcome.status) ? outcome.status : 'uncertain';
  const lampCls = { launched: 'ok', launched_plain: 'caution', launched_degraded: 'caution', not_launched: 'alert', blocked: 'off', uncertain: 'uncertain' }[status];
  const tier = { launched: 'verified', launched_plain: 'recorded', launched_degraded: 'recorded', not_launched: 'failed', blocked: 'rejected', uncertain: 'uncertain' }[status];
  return {
    status,
    lamp: lampCls,
    tier,
    reasonCode: reasonCode(outcome.reason_code),
    rawReason: outcome.reason_code || null,
    detail: typeof outcome.detail === 'string' ? outcome.detail : null,
    gameRunning: ['launched', 'launched_plain', 'launched_degraded'].includes(status),
    plainAvailable: !!outcome.plain_launch_available,
    problems: Array.isArray(outcome.problems) ? outcome.problems : [],
    mismatches: Array.isArray(outcome.mismatches) ? outcome.mismatches : [],
    strayPids: Array.isArray(outcome.game_processes) ? outcome.game_processes.map((p) => p.pid) : [],
    pid: outcome.process && outcome.process.pid ? outcome.process.pid : null,
    finishedAt: outcome.finished_at || null,
    playsetName: outcome.materialization ? outcome.materialization.playset_name : null,
    consistency: outcome.mod_consistency || null,
  };
}

export function observeLaunch(previous, outcome, binding, preflight, now) {
  const launch = outcomeView(outcome);
  if (!launch?.gameRunning || !launch.pid) return null;
  const id = JSON.stringify([outcome.launch_id, launch.pid, outcome.process.process_creation_time]);
  const current = previous?.id === id ? previous : { id, bound: false, awaitingBinding: false };
  if (current.exitObservedAt) return current;
  const check = preflight?.checks?.find(row => row.id === 'game_not_running');
  const running = Array.isArray(check?.detail) && check.detail.some(row => Number(row.pid) === Number(launch.pid));
  const exited = check?.ok === true || (check?.ok === false && Array.isArray(check.detail) && check.detail.length > 0 && !running);
  const bound = current.bound || (binding?.state === 'bound' && binding.source === 'runtime');
  const awaitingBinding = current.awaitingBinding || (launch.status === 'launched' &&
    !!binding?.state && !bound && (running || binding.reason === 'game_not_in_campaign'));
  return exited ? { ...current, bound, awaitingBinding, exitObservedAt: now }
    : { ...current, bound, awaitingBinding };
}

// A missing pipe is a reason to check the process list, never proof of exit.
export function shouldRecheckLaunch(outcome, guard, lifecycle) {
  if (!lifecycle || lifecycle.exitObservedAt) return false;
  return !guardMatchesLaunch(outcome, guard) || guard.sticky_locked === true;
}

export function guardMatchesLaunch(outcome, guard) {
  const process = outcome?.process;
  return !!process?.process_creation_time && guard?.process_id === process.pid
    && guard.process_start_ticks === process.process_creation_time;
}

// Preflight → ordered check rows; the first failing row is the blocking one.
// When game_not_running reports only the game process OGAS itself launched and is
// bound to, mark it as neutral 'ours' rather than an error.
export function editionSelectionView(preflight) {
  const selection = preflight?.edition_selection;
  if (!selection) return null;
  const { selected, game_size, game_sha256, status, installed, invalid } = selection;
  return {
    selected, size: game_size, sha256: game_sha256, status,
    installed: installed.map(({ game_version, steam_build }) => `${game_version} (${steam_build})`).join(', '),
    seatVerification: installed.filter(row => ['live', 'offline'].includes(row.seat_guard_verification)),
    invalid: invalid.map(({ profile_id }) => profile_id).join(', '),
  };
}

export function editionStatusLabel(t, edition) {
  if (Array.isArray(edition.testing_unpriced_actions)) return t('launch.edition.user_test');
  const manual = ['windows_460_single_player_manual', 'windows_460_r13_single_player_manual',
    'windows_460_r25_single_player_manual', 'windows_460_stage_a_single_player_manual'];
  return t(manual.includes(edition.desktop_acceptance)
    ? 'launch.edition.desktop_manual'
    : edition.status === 'edition' ? 'launch.edition.certified' : 'launch.edition.baseline');
}

export function editionActionLabels(t, edition, locale, actions = edition.actions || []) {
  return actions.map(action =>
    edition.action_labels?.[action]?.[locale]
    || t(`execution.action.${action}`, { default: action.replaceAll('_', ' ') })
  ).join(' · ');
}

export function editionUnpricedNotice(t, edition, locale) {
  if (!edition?.testing_unpriced_actions?.length) return '';
  return t('launch.edition.user_test_unpriced', {
    actions: editionActionLabels(t, edition, locale, edition.testing_unpriced_actions),
  });
}

export function preflightRows(preflight, sessionLaunch = null) {
  const checks = (preflight && Array.isArray(preflight.checks)) ? preflight.checks : [];
  const byId = new Map(checks.map((c) => [c.id, c]));
  const ours = runningIsOurs(preflight, sessionLaunch);
  const ourPid = ours ? outcomeView(sessionLaunch)?.pid ?? null : null;
  const rows = [];
  let failed = false;
  for (const id of PREFLIGHT_CHECKS) {
    const c = byId.get(id);
    if (!c) { rows.push({ id, state: failed ? 'skipped' : 'pending', detail: null }); continue; }
    if (id === 'game_not_running' && !c.ok && ours) {
      rows.push({ id, state: 'ours', detail: c.detail ?? null, pid: ourPid });
      failed = true;
      continue;
    }
    rows.push({ id, state: c.ok ? 'ok' : 'failed', detail: c.detail ?? null });
    if (!c.ok) failed = true;
  }
  return rows;
}

// Accurate message key for how the current session mode was selected.
export function modeSourceKey(mode, launch = null) {
  const src = mode && mode.source;
  if (src === 'operator_flag') return 'launch.source.operator_flag';
  if (src === 'launch') {
    const candidates = [launch && launch.session_launch, launch && launch.last_launch].filter(Boolean);
    const match = (mode.launch_id && candidates.find((o) => o.launch_id === mode.launch_id)) || (launch && launch.last_launch) || null;
    if (match && match.status === 'not_launched') return 'launch.source.read_only_choice';
    return 'launch.source.launch';
  }
  return 'launch.source.default';
}

// Live multiplayer guard / write-permission state for the bound OGAS-launched game.
export function guardView(launch, status) {
  const revoked = status?.session?.autonomy_revocation_reason || launch?.autonomy_revocation_reason;
  const latest = status?.session?.multiplayer_guard;
  const room = latest?.room_state && latest.write_allowed !== true ? latest : launch?.multiplayer_guard ?? latest;
  if (room?.room_state && status?.session?.sticky_locked)
    return { state: 'locked', lamp: 'alert', room, reason: revoked, revoked: true };
  if (room?.room_state === 'controlled' && room.room_reason === 'verified' &&
      room.write_allowed === true && !room.sticky_locked && !revoked)
    return { state: 'allowed', lamp: 'ok', room, reason: room.reason, revoked: false };
  if (room?.room_state) return { state: 'locked', lamp: 'alert', room, reason: revoked, revoked: !!revoked };
  if (revoked) return { state: 'locked', lamp: 'alert', key: 'execution.revoked.locked', reason: revoked, revoked: true };
  const live = (launch && launch.multiplayer_guard)
    || (status && status.session && status.session.multiplayer_guard)
    || (status && status.session && status.session.sticky_locked === true
      ? { installed: true, sticky_locked: true, write_allowed: false, reason: status.session.reason || null }
      : null);
  if (!live || typeof live !== 'object') return null;
  const reason = typeof live.reason === 'string' ? live.reason : null;
  if (live.sticky_locked === true) return { state: 'locked', lamp: 'alert', key: 'launch.guard.locked', reason };
  if (live.installed === false) return { state: 'not_installed', lamp: 'alert', key: 'launch.guard.not_installed', reason };
  if (live.installed === true && live.write_allowed === true) return { state: 'allowed', lamp: 'ok', key: 'launch.guard.allowed', reason };
  return { state: 'main_menu', lamp: 'caution', key: 'launch.guard.main_menu', reason };
}

// What the launch console offers right now.
//  primary:   'launch' (OGAS early-load start), 'plain' (start without the OGAS runtime),
//             'read_only' (establish the session in read-only planning; no game is started) or null
//  secondary: extra actions, same vocabulary
//  reason:    code explaining the choice (a reason code, 'preflight_pending', 'launch_in_progress',
//             'already_read_only') or null when an OGAS launch is available.
// POST launch is how the backend selects the mode, so a failed preflight still offers
// 'read_only': the backend re-checks, starts nothing and records the reason.
const PREFLIGHT_DEGRADE = new Set(['game_already_running', 'steam_not_running', 'runtime_missing', 'unsupported_game_version', 'ogas_job_blocks_launch']);
export function launchAvailability({ status, preflight, playset, launching = false, sessionLaunch = null }) {
  const mode = planningMode(status);
  const none = (reason) => ({ primary: null, secondary: [], reason });
  if (mode && mode.source === 'operator_flag') return none('operator_requested');
  if (launching) return none('launch_in_progress');
  if (!preflight) return none('preflight_pending');
  const code = preflight.reason_code || null;
  const readOnly = !!(mode && mode.mode === 'read_only_planning');
  // The running game is the very process OGAS launched in this session: nothing to offer until it closes.
  if (code === 'game_already_running' && runningIsOurs(preflight, sessionLaunch)) return none('running_from_ogas');
  if (code && PREFLIGHT_DEGRADE.has(code)) {
    const launchable = !!(playset && (!playset.summary || playset.summary.launchable !== false));
    if (code === 'unsupported_game_version' && preflight.plain_launch_available && launchable) {
      return { primary: 'plain', secondary: readOnly ? [] : ['read_only'], reason: code };
    }
    return readOnly ? none('already_read_only') : { primary: 'read_only', secondary: [], reason: code };
  }
  if (code) return none(reasonCode(code) || code);
  if (!playset) return none('playset_required');
  if (playset.summary && playset.summary.launchable === false) return none('playset_unresolved');
  return { primary: 'launch', secondary: [], reason: null };
}

export function runningIsOurs(preflight, sessionLaunch) {
  const ours = outcomeView(sessionLaunch);
  if (!ours || !ours.gameRunning || !ours.pid) return false;
  const check = ((preflight && preflight.checks) || []).find((c) => c.id === 'game_not_running');
  const pids = Array.isArray(check && check.detail) ? check.detail.map((p) => Number(p.pid)) : [];
  return pids.length > 0 && pids.every((pid) => pid === Number(ours.pid));
}

// ---------------------------------------------------------------- playsets

export function currentPlayset(list) {
  if (!list || !Array.isArray(list.playsets)) return null;
  return list.playsets.find((p) => p.playset_id === list.current_playset_id) || null;
}

// Display badges for one playset entry: [{key, cls}] (message keys under launch.mod.*).
export function entryBadges(entry) {
  const out = [];
  const status = MOD_STATUSES.includes(entry.status) ? entry.status : 'missing';
  if (status !== 'ok') out.push({ key: `launch.mod.status.${status}`, cls: 'alert' });
  if (entry.version_status === 'mismatch') out.push({ key: 'launch.mod.version.mismatch', cls: 'warn' });
  if (entry.descriptor_kind === 'pending_generation') out.push({ key: 'launch.mod.pending_descriptor', cls: '' });
  return out;
}

export function sourceKey(source) { return source === 'steam' ? 'launch.mod.source.steam' : 'launch.mod.source.local'; }

// Edit operations sent to POST playsets/{id}/mods (backend: iag.stellaris.mods.store.apply_operations).
export function moveOperation(entries, modId, delta) {
  const index = entries.findIndex((e) => e.mod_id === modId);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= entries.length) return null;
  return { op: 'move', mod_id: modId, index: target };
}
export function toggleOperation(entry) { return { op: entry.enabled ? 'disable' : 'enable', mod_id: entry.mod_id }; }
export function addOperation(modId, index = null) { return index === null ? { op: 'add', mod_id: modId } : { op: 'add', mod_id: modId, index }; }
export function removeOperation(modId) { return { op: 'remove', mod_id: modId }; }

export function modsPayload(playset, operations) {
  return { expected_revision: playset.revision, operations: Array.isArray(operations) ? operations : [operations] };
}

// Catalog mods not yet in the playset, filtered by a case-insensitive query on name / id.
export function addableMods(catalog, playset, query = '') {
  const used = new Set(((playset && playset.entries) || []).map((e) => e.mod_id));
  const q = String(query || '').trim().toLowerCase();
  return ((catalog && catalog.mods) || [])
    .filter((m) => !used.has(m.mod_id))
    .filter((m) => !q || String(m.name || '').toLowerCase().includes(q) || String(m.mod_id).toLowerCase().includes(q));
}

// The backend's error code on a refused request (409/404 payloads carry `code`).
export function errorCode(error) {
  return (error && error.payload && typeof error.payload.code === 'string') ? error.payload.code : null;
}

// A playset name the player typed: trimmed, 1–100 printable characters (store.py _name).
export function validName(value) {
  const name = String(value ?? '').trim();
  return name.length >= 1 && name.length <= 100 && ![...name].some((ch) => ch.charCodeAt(0) < 32) ? name : null;
}
