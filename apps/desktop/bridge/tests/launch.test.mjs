// Launch, session mode and playset view models (js/logic/launch.js) against the
// T-033 backend shapes documented in docs/integration/FRONTEND_BACKEND_HANDOFF.md.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  planningMode, isReadOnlyPlanning, modeBlocks, outcomeView, preflightRows, launchAvailability,
  guardView, modeSourceKey, editionSelectionView, editionStatusLabel, editionActionLabels, editionUnpricedNotice, observeLaunch, shouldRecheckLaunch,
  currentPlayset, entryBadges, sourceKey, moveOperation, toggleOperation, addOperation, removeOperation,
  modsPayload, addableMods, errorCode, validName, REASON_CODES, OUTCOME_STATUSES, DEGRADE_REASONS, PREFLIGHT_CHECKS,
} from '../js/logic/launch.js';
import { createI18n } from '../js/core/i18n.js';
import { observedSaveLabel } from '../js/logic/overview.js';
import { planCards, isCurrentPlan } from '../js/logic/plans.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';

const READ_ONLY = { session: { read_only_planning: true, planning_mode: {
  mode: 'read_only_planning', source: 'launch', reason_code: 'unsupported_game_version', upgrade_path: 'relaunch_via_ogas',
  restricted_features: ['game_actions'], available_features: ['chat'], plain_launch_available: true } } };
const NATIVE = { session: { read_only_planning: false, planning_mode: { mode: 'native', source: 'default', reason_code: null } } };
const OPERATOR = { session: { read_only_planning: true, planning_mode: { mode: 'read_only_planning', source: 'operator_flag', reason_code: 'operator_requested' } } };
const PLAYSET = { playset_id: 'p1', name: 'Main', revision: 4, summary: { launchable: true, enabled_count: 2, blocking_count: 0 },
  entries: [{ mod_id: 'steam:1', enabled: true }, { mod_id: 'local:a.mod', enabled: false }, { mod_id: 'steam:2', enabled: true }] };
const ok = (id) => ({ id, ok: true, detail: null });
const preflight = (failing = null, extra = {}) => {
  const ids = ['game_not_running', 'steam_running', 'game_found', 'runtime_present', 'game_version_supported', 'game_outlives_ogas'];
  const at = ids.indexOf(failing);
  return { ok: !failing, reason_code: failing ? { game_not_running: 'game_already_running', steam_running: 'steam_not_running', runtime_present: 'runtime_missing', game_version_supported: 'unsupported_game_version', game_outlives_ogas: 'ogas_job_blocks_launch' }[failing] : null,
    checks: ids.slice(0, at < 0 ? ids.length : at + 1).map((id) => (id === failing ? { id, ok: false, detail: null } : ok(id))), plain_launch_available: false, ...extra };
};

test('an owned launch is live until a fresh process check confirms exit, including before binding', () => {
  const outcome = { launch_id: 'attempt', status: 'launched', process: { pid: 12, process_creation_time: 'a' } };
  const starting = { state: 'unverified', source: 'runtime', reason: 'game_not_in_campaign' };
  const bound = { state: 'bound', source: 'runtime' };
  const active = { checks: [{ id: 'game_not_running', ok: false, detail: [{ pid: 12 }] }] };
  const dead = preflight();
  const state = observeLaunch(null, outcome, starting, active);
  assert.equal(state.awaitingBinding, true);
  assert.equal(shouldRecheckLaunch(outcome, { process_id: 12, process_start_ticks: 'a' }, state), false);
  assert.equal(shouldRecheckLaunch(outcome, null, state), true);
  assert.equal(observeLaunch(state, outcome, starting, null).exitObservedAt, undefined);
  const early = observeLaunch(state, outcome, starting, dead, 'detection');
  assert.deepEqual([early.exitObservedAt, early.bound, early.awaitingBinding], ['detection', false, true]);
  assert.equal(shouldRecheckLaunch(outcome, null, early), false);
  assert.equal(launchAvailability({ preflight: dead, playset: PLAYSET, sessionLaunch: outcome }).primary, 'launch');
  const played = observeLaunch(state, outcome, bound);
  assert.equal(observeLaunch(played, outcome, starting, dead, 'later').bound, true);
  const replacement = { ...outcome, launch_id: 'new', process: { pid: 12, process_creation_time: 'b' } };
  assert.equal(observeLaunch(early, replacement, starting, active).exitObservedAt, undefined);
  const other = { checks: [{ id: 'game_not_running', ok: false, detail: [{ pid: 13 }] }] };
  assert.equal(observeLaunch(state, outcome, starting, other, 'gone').exitObservedAt, 'gone');
  assert.equal(launchAvailability({ preflight: { ...other, reason_code: 'game_already_running' }, playset: PLAYSET }).primary, 'read_only');
});

test('launch preflight presents adapter identity and status, or the unmatched executable and inventory', () => {
  const selected = { game_version: '4.5.4', steam_build: '26557690', profile_id: 'fixture', status: 'adaptation_baseline' };
  const result = { status: 'matched', selected, installed: [selected], invalid: [],
    game_size: 100, game_sha256: 'ab'.repeat(32) };
  assert.deepEqual(editionSelectionView({ edition_selection: result }), {
    selected, size: 100, sha256: result.game_sha256, status: 'matched',
    installed: '4.5.4 (26557690)', seatVerification: [], invalid: '',
  });
  const unmatched = editionSelectionView({ edition_selection: {
    ...result, status: 'no_match', selected: null, invalid: [{ profile_id: 'bad' }],
  } });
  assert.equal(unmatched.selected, null);
  assert.equal(unmatched.invalid, 'bad');
  assert.equal(unmatched.installed, '4.5.4 (26557690)');
  assert.equal(editionSelectionView(preflight()), null);
});

test('seat evidence remains separate by installed game build', () => {
  const older = { game_version: '4.5.4', steam_build: '26557690', seat_guard_verification: 'offline' };
  const later = { game_version: '4.6.0', steam_build: '26639410', seat_guard_verification: 'live' };
  const legacy = { game_version: '4.5.2', steam_build: 'old' };
  const view = editionSelectionView({ edition_selection: { installed: [older, later, legacy], invalid: [] } });
  assert.deepEqual(view.seatVerification, [older, later]);
});

test('test editions identify advance price gaps in both languages', () => {
  const t = catalog => (key, { actions = '' } = {}) => catalog[key]?.replace('{actions}', actions) || key;
  const regular = { status: 'edition' };
  const testing = { ...regular, testing_unpriced_actions: ['activate_tradition', 'enact_planet_decision'] };
  assert.equal(editionStatusLabel(t(zh), regular), '正式 Edition');
  assert.equal(editionStatusLabel(t(en), { ...regular, testing_unpriced_actions: [] }), 'Test build');
  assert.equal(editionUnpricedNotice(t(zh), testing), '采纳传统 · 执行行星决议：执行前无报价，以引擎校验与月档回执为准。');
  assert.match(editionUnpricedNotice(t(en), testing), /Adopt a tradition · Enact a planetary decision have no advance quote/);
  assert.equal(editionUnpricedNotice(t(zh), regular), '');
});

test('preflight and the missing-price warning use action catalog labels before binding', () => {
  const { t, setLocale } = createI18n({ catalogs: { en, 'zh-CN': zh }, locale: 'zh-CN' });
  const edition = {
    actions: ['build_district', 'start_research'],
    action_labels: { build_district: { en: 'Build a district', 'zh-CN': '建造区划' } },
    testing_unpriced_actions: ['build_district'],
  };
  assert.equal(editionActionLabels(t, edition, 'zh-CN'), '建造区划 · 启动研究');
  assert.match(editionUnpricedNotice(t, edition, 'zh-CN'), /^建造区划：执行前无报价/);
  setLocale('en');
  assert.match(editionActionLabels(t, edition, 'en'), /^Build a district · Start research/);
});

test('planning mode comes from status.session and blocks live and game actions only', () => {
  assert.equal(planningMode(READ_ONLY).reason_code, 'unsupported_game_version');
  assert.equal(isReadOnlyPlanning(READ_ONLY), true);
  assert.equal(isReadOnlyPlanning(NATIVE), false);
  assert.equal(planningMode(null), null);
  // A T-013 backend without planning_mode still reports the operator flag.
  assert.equal(planningMode({ session: { read_only_planning: true } }).source, 'operator_flag');
  for (const kind of ['game', 'live']) assert.equal(modeBlocks(READ_ONLY, kind), true, kind);
  for (const kind of ['platform', 'read']) assert.equal(modeBlocks(READ_ONLY, kind), false, kind);
  assert.equal(modeBlocks(NATIVE, 'live'), false);
});

test('every launch outcome status maps to a lamp, a tier and whether a game runs', () => {
  const expected = { launched: ['ok', 'verified', true], launched_plain: ['caution', 'recorded', true], launched_degraded: ['caution', 'recorded', true],
    not_launched: ['alert', 'failed', false], blocked: ['off', 'rejected', false], uncertain: ['uncertain', 'uncertain', false] };
  for (const status of OUTCOME_STATUSES) {
    const v = outcomeView({ status, reason_code: 'loader_failed', game_processes: [{ pid: 7 }], process: { pid: 9 } });
    assert.deepEqual([v.lamp, v.tier, v.gameRunning], expected[status], status);
  }
  const odd = outcomeView({ status: 'exploded', reason_code: 'new_backend_code' });
  assert.equal(odd.status, 'uncertain');
  assert.equal(odd.reasonCode, null);
  assert.equal(odd.rawReason, 'new_backend_code');
  assert.deepEqual(outcomeView({ status: 'uncertain', game_processes: [{ pid: 11 }] }).strayPids, [11]);
  assert.equal(outcomeView(null), null);
});

test('preflight rows stop at the first failing check and mark the rest unchecked', () => {
  const rows = preflightRows(preflight('steam_running'));
  assert.deepEqual(rows.map((r) => r.state), ['ok', 'failed', 'skipped', 'skipped', 'skipped', 'skipped']);
  assert.deepEqual(preflightRows(preflight()).map((r) => r.state), ['ok', 'ok', 'ok', 'ok', 'ok', 'ok']);
  assert.deepEqual(preflightRows(null).map((r) => r.state), ['pending', 'pending', 'pending', 'pending', 'pending', 'pending']);
});

test('launch availability: OGAS launch, plain launch only for unsupported builds, read-only otherwise', () => {
  assert.deepEqual(launchAvailability({ status: NATIVE, preflight: preflight(), playset: PLAYSET }), { primary: 'launch', secondary: [], reason: null });
  assert.deepEqual(launchAvailability({ status: NATIVE, preflight: preflight('game_not_running'), playset: PLAYSET }),
    { primary: 'read_only', secondary: [], reason: 'game_already_running' });
  assert.deepEqual(launchAvailability({ status: NATIVE, preflight: preflight('game_version_supported', { plain_launch_available: true }), playset: PLAYSET }),
    { primary: 'plain', secondary: ['read_only'], reason: 'unsupported_game_version' });
  assert.deepEqual(launchAvailability({ status: READ_ONLY, preflight: preflight('game_version_supported', { plain_launch_available: true }), playset: PLAYSET }),
    { primary: 'plain', secondary: [], reason: 'unsupported_game_version' });
  // Never a plain launch with an unresolved playset, never any launch under the operator flag.
  assert.equal(launchAvailability({ status: NATIVE, preflight: preflight('game_version_supported', { plain_launch_available: true }), playset: { ...PLAYSET, summary: { launchable: false } } }).primary, 'read_only');
  assert.equal(launchAvailability({ status: OPERATOR, preflight: preflight(), playset: PLAYSET }).primary, null);
  assert.equal(launchAvailability({ status: READ_ONLY, preflight: preflight('steam_running'), playset: PLAYSET }).reason, 'already_read_only');
  assert.equal(launchAvailability({ status: NATIVE, preflight: preflight(), playset: null }).reason, 'playset_required');
  assert.equal(launchAvailability({ status: NATIVE, preflight: preflight(), playset: { ...PLAYSET, summary: { launchable: false } } }).reason, 'playset_unresolved');
  assert.equal(launchAvailability({ status: NATIVE, preflight: null, playset: PLAYSET }).reason, 'preflight_pending');
  assert.equal(launchAvailability({ status: NATIVE, preflight: preflight(), playset: PLAYSET, launching: true }).reason, 'launch_in_progress');
  assert.equal(launchAvailability({ status: NATIVE, preflight: { ...preflight(), ok: false, reason_code: 'game_not_found' }, playset: PLAYSET }).primary, null);
  // The OGAS-launched game itself never prompts a read-only fallback over the native session.
  const running = (pids) => { const p = preflight('game_not_running'); p.checks[0].detail = pids.map((pid) => ({ pid })); return p; };
  for (const status of ['launched', 'launched_plain', 'launched_degraded']) {
    assert.deepEqual(launchAvailability({ status: NATIVE, preflight: running([42]), playset: PLAYSET, sessionLaunch: { status, process: { pid: 42 } } }), { primary: null, secondary: [], reason: 'running_from_ogas' }, status);
  }
  // Another Stellaris (closed and restarted outside OGAS, or a second copy) is not ours.
  assert.equal(launchAvailability({ status: NATIVE, preflight: running([77]), playset: PLAYSET, sessionLaunch: { status: 'launched', process: { pid: 42 } } }).primary, 'read_only');
  assert.equal(launchAvailability({ status: NATIVE, preflight: running([42, 77]), playset: PLAYSET, sessionLaunch: { status: 'launched', process: { pid: 42 } } }).primary, 'read_only');
  assert.equal(launchAvailability({ status: NATIVE, preflight: running([42]), playset: PLAYSET, sessionLaunch: { status: 'not_launched' } }).primary, 'read_only');
});

test('playset edits become backend operations with the current revision', () => {
  assert.deepEqual(moveOperation(PLAYSET.entries, 'steam:2', -1), { op: 'move', mod_id: 'steam:2', index: 1 });
  assert.deepEqual(moveOperation(PLAYSET.entries, 'steam:1', 1), { op: 'move', mod_id: 'steam:1', index: 1 });
  assert.equal(moveOperation(PLAYSET.entries, 'steam:1', -1), null);
  assert.equal(moveOperation(PLAYSET.entries, 'steam:2', 1), null);
  assert.deepEqual(toggleOperation(PLAYSET.entries[0]), { op: 'disable', mod_id: 'steam:1' });
  assert.deepEqual(toggleOperation(PLAYSET.entries[1]), { op: 'enable', mod_id: 'local:a.mod' });
  assert.deepEqual(addOperation('steam:3'), { op: 'add', mod_id: 'steam:3' });
  assert.deepEqual(addOperation('steam:3', 0), { op: 'add', mod_id: 'steam:3', index: 0 });
  assert.deepEqual(removeOperation('steam:1'), { op: 'remove', mod_id: 'steam:1' });
  assert.deepEqual(modsPayload(PLAYSET, removeOperation('steam:1')), { expected_revision: 4, operations: [{ op: 'remove', mod_id: 'steam:1' }] });
  assert.equal(currentPlayset({ current_playset_id: 'p1', playsets: [PLAYSET] }), PLAYSET);
  assert.equal(currentPlayset({ current_playset_id: null, playsets: [PLAYSET] }), null);
});

test('mod badges distinguish Workshop and local mods and flag every unusable state', () => {
  assert.equal(sourceKey('steam'), 'launch.mod.source.steam');
  assert.equal(sourceKey('local'), 'launch.mod.source.local');
  assert.deepEqual(entryBadges({ status: 'ok', version_status: 'match' }), []);
  assert.deepEqual(entryBadges({ status: 'missing', version_status: 'unknown' }).map((b) => b.key), ['launch.mod.status.missing']);
  assert.deepEqual(entryBadges({ status: 'descriptor_invalid', version_status: 'mismatch' }).map((b) => b.cls), ['alert', 'warn']);
  assert.deepEqual(entryBadges({ status: 'ok', descriptor_kind: 'pending_generation' }).map((b) => b.key), ['launch.mod.pending_descriptor']);
  assert.equal(entryBadges({ status: 'surprising' })[0].key, 'launch.mod.status.missing');
  for (const b of [...entryBadges({ status: 'content_missing', version_status: 'mismatch', descriptor_kind: 'pending_generation' })]) assert.ok(en[b.key], b.key);
});

test('addable mods exclude playset members and filter by name or id', () => {
  const catalog = { mods: [{ mod_id: 'steam:1', name: 'Alpha' }, { mod_id: 'steam:9', name: 'Better UI' }, { mod_id: 'local:x.mod', name: 'Ships' }] };
  assert.deepEqual(addableMods(catalog, PLAYSET).map((m) => m.mod_id), ['steam:9', 'local:x.mod']);
  assert.deepEqual(addableMods(catalog, PLAYSET, 'ui').map((m) => m.mod_id), ['steam:9']);
  assert.deepEqual(addableMods(catalog, PLAYSET, 'local:').map((m) => m.mod_id), ['local:x.mod']);
  assert.deepEqual(addableMods(null, PLAYSET), []);
});

test('refusal codes and playset names follow the backend contract', () => {
  assert.equal(errorCode({ payload: { code: 'playset_revision_conflict' } }), 'playset_revision_conflict');
  assert.equal(errorCode({ payload: { error: 'x' } }), null);
  assert.equal(errorCode(null), null);
  assert.equal(validName('  Main  '), 'Main');
  for (const bad of ['', '   ', 'x'.repeat(101), 'a\nb', null]) assert.equal(validName(bad), null, String(bad));
  assert.equal(validName('x'.repeat(100)).length, 100);
});

test('every reason code has a reason and a next step in English and Chinese', () => {
  for (const code of REASON_CODES) {
    for (const catalog of [en, zh]) {
      assert.ok(catalog[`launch.reason.${code}`], code);
      assert.ok(catalog[`launch.next.${code}`], code);
    }
  }
});

test('read-only advisory plans stay current and their tasks read as suggested', () => {
  const cards = planCards({ plans: [
    { plan_id: 'a', role: 'economy', status: 'advisory', plan: { tasks: [{ node_id: 'n1', state: 'suggested' }] } },
    { plan_id: 'b', role: 'economy', status: 'superseded', plan: { tasks: [{ node_id: 'n2', state: 'verified' }] } },
  ] });
  assert.equal(cards[0].plan_id, 'a');
  assert.equal(isCurrentPlan(cards[0].status), true);
  assert.equal(isCurrentPlan('superseded'), false);
  assert.deepEqual([cards[0].tasks[0].suggested, cards[0].tasks[0].tier], [true, 'proposal']);
  assert.deepEqual([cards[1].tasks[0].suggested, cards[1].tasks[0].tier], [false, 'verified']);
});

test('a job that would end the game with OGAS offers read-only planning, never a launch', () => {
  const preflight = { ok: false, reason_code: 'ogas_job_blocks_launch', checks: [{ id: 'game_outlives_ogas', ok: false, detail: { kill_on_job_close: true } }] };
  const playset = { id: 'p1', summary: { launchable: true } };
  assert.deepEqual(launchAvailability({ status: null, preflight, playset }), { primary: 'read_only', secondary: [], reason: 'ogas_job_blocks_launch' });
  assert.ok(DEGRADE_REASONS.includes('loader_not_started'));
});

test('the alpha channel is named next to the version; the stable channel is not', async () => {
  const { channelVersionKey } = await import('../js/logic/channel.js');
  assert.equal(channelVersionKey('login.version', { channel: 'alpha', version: '0.6.0-alpha.2' }), 'login.version.alpha');
  assert.equal(channelVersionKey('login.version', { channel: 'stable', version: '0.6.0' }), 'login.version');
  assert.equal(channelVersionKey('login.version', null), 'login.version');
  assert.match(en['login.version.alpha'], /Alpha/);
  assert.match(zh['login.version.alpha'], /测试通道/);
});

test('preflight shows factual failed wording for all checks and neutral ours state for OGAS-launched game', () => {
  for (const id of PREFLIGHT_CHECKS) {
    assert.ok(en[`launch.check.${id}.failed`], `${id} en failed`);
    assert.ok(zh[`launch.check.${id}.failed`], `${id} zh failed`);
    assert.notEqual(en[`launch.check.${id}.failed`], en[`launch.check.${id}`], `${id} en failed differs from ok`);
    assert.notEqual(zh[`launch.check.${id}.failed`], zh[`launch.check.${id}`], `${id} zh failed differs from ok`);
  }
  const running = preflight('game_not_running');
  running.checks[0].detail = [{ pid: 48504 }];
  const oursRows = preflightRows(running, { status: 'launched', process: { pid: 48504 } });
  assert.equal(oursRows[0].state, 'ours');
  assert.equal(oursRows[0].pid, 48504);
  assert.deepEqual(oursRows.slice(1).map((r) => r.state), ['skipped', 'skipped', 'skipped', 'skipped', 'skipped']);
  // Another Stellaris process stays failed (red).
  const otherRows = preflightRows(running, { status: 'launched', process: { pid: 99999 } });
  assert.equal(otherRows[0].state, 'failed');
  // running_from_ogas wording does not falsely claim "in this session" / "本次会话" after restart+rebind.
  assert.doesNotMatch(en['launch.why.running_from_ogas'], /this session/i);
  assert.doesNotMatch(zh['launch.why.running_from_ogas'], /本次会话/);
});

test('mode source distinguishes continue-in-read-only (not_launched) from actual launch results', () => {
  const mode = { mode: 'read_only_planning', source: 'launch', launch_id: 'l1' };
  assert.equal(modeSourceKey(mode, { last_launch: { launch_id: 'l1', status: 'not_launched' } }), 'launch.source.read_only_choice');
  assert.equal(modeSourceKey(mode, { last_launch: { launch_id: 'l1', status: 'launched_degraded' } }), 'launch.source.launch');
  assert.equal(modeSourceKey({ source: 'operator_flag' }), 'launch.source.operator_flag');
  assert.equal(modeSourceKey({ source: 'default' }), 'launch.source.default');
});

test('read-only planning hides launch while preflight fails and offers Launch Stellaris once preflight passes', () => {
  assert.deepEqual(launchAvailability({ status: READ_ONLY, preflight: preflight('game_not_running'), playset: PLAYSET }),
    { primary: null, secondary: [], reason: 'already_read_only' });
  assert.deepEqual(launchAvailability({ status: READ_ONLY, preflight: preflight(), playset: PLAYSET }),
    { primary: 'launch', secondary: [], reason: null });
});

test('guardView classifies live main menu, single-player allowed and permanently locked multiplayer states', () => {
  assert.equal(guardView(null, null), null);
  const menu = guardView({ multiplayer_guard: { installed: true, sticky_locked: false, write_allowed: false, reason: 'single_player_confirmation_required' } }, null);
  assert.deepEqual([menu.state, menu.lamp, menu.key], ['main_menu', 'caution', 'launch.guard.main_menu']);
  const sp = guardView({ multiplayer_guard: { installed: true, sticky_locked: false, write_allowed: true, reason: 'single_player_confirmed' } }, null);
  assert.deepEqual([sp.state, sp.lamp, sp.key], ['allowed', 'ok', 'launch.guard.allowed']);
  const mp = guardView({ multiplayer_guard: { installed: true, sticky_locked: true, write_allowed: false, reason: 'multiplayer_host_attempt' } }, null);
  assert.deepEqual([mp.state, mp.lamp, mp.key], ['locked', 'alert', 'launch.guard.locked']);
  const fromStatus = guardView({}, { session: { multiplayer_guard: { installed: true, sticky_locked: false, write_allowed: true, reason: 'single_player_confirmed' } } });
  assert.equal(fromStatus.state, 'allowed');
});

test('crown save label follows currently observed save rather than freezing on initial login save', () => {
  assert.equal(observedSaveLabel(null, null, 'TESTSAVE.SAV'), 'TESTSAVE.SAV');
  assert.equal(
    observedSaveLabel({ observation: { save_name: 'sav_for_fable.sav', source: 'C:\\saves\\campaign\\sav_for_fable.sav' } }, null, 'TESTSAVE.SAV'),
    'sav_for_fable.sav',
  );
  assert.equal(
    observedSaveLabel({ observation: { source: 'C:\\saves\\campaign\\autosave_2201.sav' } }, null, 'TESTSAVE.SAV'),
    'autosave_2201.sav',
  );
  assert.equal(
    observedSaveLabel(null, { session: { save_name: 'autosave_2202.sav' } }, 'TESTSAVE.SAV'),
    'autosave_2202.sav',
  );
});

// -- T-058 / T-070: the game plays another campaign or is unverified -------------------
const MISMATCH = { session: { write_allowed: false, authorized_country_ids: [],
  reason: 'campaign_mismatch: the game last saved campaign _1474567734 (Human Federation, 2200.01.10, alpha.sav); this session is bound to campaign 3_377233607',
  campaign_binding: { state: 'campaign_mismatch', source: 'save', reason: 'campaign_dir_mismatch',
    bound: { campaign: '3_377233607', campaign_dir: 'C:/saves/3_377233607', galaxy_uuid: 'd9d35d98-6e2d-4782-afe1-8273f1448c82' },
    actual: { campaign: '_1474567734', campaign_dir: 'C:/saves/_1474567734', save_name: 'alpha.sav', save_path: 'C:/saves/_1474567734/alpha.sav',
      empire_name: 'Human Federation', game_date: '2200.01.10', written_at: '2026-11-21T08:35:51+00:00', galaxy_uuid: '11111111-2222-4333-8444-555555555555' } } } };

const RUNTIME_MISMATCH = { session: { write_allowed: false, authorized_country_ids: [],
  reason: 'campaign_mismatch: the game is currently in campaign _1474567734 (Human Federation, 2200.01.01); this session is bound to campaign 3_377233607',
  campaign_binding: { state: 'campaign_mismatch', source: 'runtime', reason: 'campaign_dir_mismatch',
    bound: { campaign: '3_377233607', campaign_dir: 'C:/saves/3_377233607', galaxy_uuid: 'd9d35d98-6e2d-4782-afe1-8273f1448c82' },
    actual: { campaign: '_1474567734', campaign_dir: 'C:/saves/_1474567734', save_name: null, save_path: null,
      empire_name: 'Human Federation', game_date: '2200.01.01', written_at: null, galaxy_uuid: '11111111-2222-4333-8444-555555555555' } } } };

const UUID_MISMATCH = { session: { write_allowed: false, authorized_country_ids: [],
  reason: 'campaign_mismatch: galaxy_uuid_mismatch',
  campaign_binding: { state: 'campaign_mismatch', source: 'runtime', reason: 'galaxy_uuid_mismatch',
    bound: { campaign: '3_377233607', campaign_dir: 'C:/saves/3_377233607', galaxy_uuid: 'd9d35d98-6e2d-4782-afe1-8273f1448c82' },
    actual: { campaign: '3_377233607', campaign_dir: 'C:/saves/3_377233607', save_name: null, save_path: null,
      empire_name: 'United Nations of Earth', game_date: '2200.01.01', written_at: null, galaxy_uuid: '99999999-aaaa-4bbb-8ccc-dddddddddddd' } } } };

const UNVERIFIED = { session: { write_allowed: false, authorized_country_ids: [],
  reason: 'campaign_unverified: game_not_in_campaign',
  campaign_binding: { state: 'unverified', source: 'runtime', reason: 'game_not_in_campaign',
    bound: { campaign: '3_377233607', campaign_dir: 'C:/saves/3_377233607', galaxy_uuid: 'd9d35d98-6e2d-4782-afe1-8273f1448c82' },
    actual: null } } };

test('a campaign mismatch closes game and live entries, unverified closes game writes, and bound permits them', async () => {
  const { campaignBinding, campaignMismatch, campaignUnverified, campaignBlocks } = await import('../js/logic/launch.js');
  const { classifyLink, canPerform } = await import('../js/logic/linkstate.js');
  assert.equal(campaignMismatch(MISMATCH).actual.campaign, '_1474567734');
  assert.equal(campaignMismatch(RUNTIME_MISMATCH).source, 'runtime');
  assert.equal(campaignMismatch(UUID_MISMATCH).reason, 'galaxy_uuid_mismatch');
  for (const sample of [MISMATCH, RUNTIME_MISMATCH, UUID_MISMATCH]) {
    for (const kind of ['game', 'live']) assert.equal(campaignBlocks(sample, kind), true, kind);
    for (const kind of ['platform', 'read']) assert.equal(campaignBlocks(sample, kind), false, kind);
  }
  // Affirmative gate (T-070): unverified closes 'game' writes while keeping 'platform', 'read', 'live' open.
  assert.equal(campaignUnverified(UNVERIFIED).reason, 'game_not_in_campaign');
  assert.equal(campaignMismatch(UNVERIFIED), null);
  assert.equal(campaignBlocks(UNVERIFIED, 'game'), true);
  for (const kind of ['live', 'platform', 'read']) assert.equal(campaignBlocks(UNVERIFIED, kind), false, kind);
  const bound = { session: { campaign_binding: { ...RUNTIME_MISMATCH.session.campaign_binding, state: 'bound', reason: null } } };
  assert.equal(campaignMismatch(bound), null);
  assert.equal(campaignUnverified(bound), null);
  assert.equal(campaignBlocks(bound, 'game'), false);
  assert.equal(campaignBinding({ session: { campaign_binding: { state: 'something_new' } } }), null);
  // The backend's gate also withholds write_allowed, so the link itself is "observing".
  for (const sample of [MISMATCH, RUNTIME_MISMATCH, UNVERIFIED]) {
    const link = classifyLink({ backendPhase: 'ready', status: sample, identity: { verified: true, session_id: 's', country_id: 0 },
      expected: { session_id: 's', country_id: 0 } });
    assert.equal(link.state, 'observing');
    assert.equal(link.writeAllowed, false);
    assert.equal(canPerform(link.state, 'game'), false);
    assert.equal(canPerform(link.state, 'platform'), true);
  }
});

test('the campaign mismatch chip and block state the facts in English and Chinese without save-only lag wording', async () => {
  const { campaignChip } = await import('../js/views/launch.js');
  const t = (catalog) => (key, vars = {}) => String(catalog[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''));
  for (const [catalog, word] of [[en, 'Another campaign'], [zh, '另一局']]) {
    const chip = campaignChip(t(catalog), RUNTIME_MISMATCH);
    assert.ok(chip.label.includes(word));
    assert.equal(chip.meta, '_1474567734 · Human Federation');
    assert.equal(chip.lamp, 'alert');
    assert.equal(campaignChip(t(catalog), UNVERIFIED), null);
    assert.equal(campaignChip(t(catalog), { session: {} }), null);
    for (const key of [
      'gate.campaign_mismatch', 'gate.campaign_uuid_mismatch', 'gate.campaign_unverified',
      'launch.campaign.title', 'launch.campaign.mismatch', 'launch.campaign.uuid_mismatch',
      'launch.campaign.facts', 'launch.campaign.facts_runtime', 'launch.campaign.facts_uuid',
      'launch.campaign.writes_off', 'launch.campaign.way_back', 'launch.campaign.way_back_runtime',
      'launch.campaign.way_switch', 'launch.campaign.lag',
      'launch.campaign.chip', 'launch.campaign.chip_meta', 'launch.consistency.from',
    ]) assert.ok(catalog[key], key);
  }
  const facts = t(zh)('launch.campaign.facts_runtime', { empire: '人类联邦', date: '2200.01.01', campaign: '_1474567734', bound: '3_377233607' });
  assert.ok(facts.includes('_1474567734') && facts.includes('3_377233607') && facts.includes('人类联邦'));
  const uuidFacts = t(en)('launch.campaign.facts_uuid', { empire: 'UNE', date: '2200.01.01', campaign: 'p0', actual_uuid: 'aaa', bound: 'p0', bound_uuid: 'bbb' });
  assert.ok(uuidFacts.includes('aaa') && uuidFacts.includes('bbb'));
  // T-070: copy must reflect direct runtime query, NOT "only from the saves" lag.
  assert.match(en['launch.campaign.lag'], /runtime/i);
  assert.doesNotMatch(en['launch.campaign.lag'], /only from the saves/i);
  assert.match(zh['launch.campaign.lag'], /运行库/);
  assert.doesNotMatch(zh['launch.campaign.lag'], /只能从游戏写出的存档/);
  assert.match(zh['launch.consistency.unverified'], /任一对局目录/);
});
