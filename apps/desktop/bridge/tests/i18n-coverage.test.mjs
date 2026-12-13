// English catalog coverage: every statically referenced message key exists in en.js.
// Dynamic keys (template literals such as t(`nav.${id}`)) are covered by the
// enumerations listed in DYNAMIC below.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import en from '../js/locales/en.js';
import * as L from '../js/logic/launch.js';
import { CHANNEL_VERSION_KEYS } from '../js/logic/channel.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'js');

function files(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = path.join(dir, d.name);
    if (d.isDirectory()) return d.name === 'locales' ? [] : files(p);
    return p.endsWith('.js') ? [p] : [];
  });
}

const has = (k) => Object.prototype.hasOwnProperty.call(en, k) || Object.prototype.hasOwnProperty.call(en, `${k}.other`);

// Enumerated values behind template-literal keys that must all be translated.
const DYNAMIC = {
  'single.': [
    'review', 'chooseEmpire', 'keyHint', 'copyOnly', 'scriptHint', 'dateHint', 'nameHint', 'designHint',
    'failed', 'details', 'closeGame', 'unsupported', 'noSession', 'duplicateSave', 'changed',
    'unplayable', 'title', 'policy', 'allow', 'working', 'unknown', 'done', 'setup', 'preset', 'custom',
    'unverified', 'empire', 'script', 'key', 'design', 'create', 'edit', 'delete', 'changes', 'reload',
    'pending_game_validation', 'deleted', 'off', 'random', 'requires', 'sizeHint', 'menuHint', 'loaded',
    'startHint', 'new', 'latest', 'empty', 'loss', 'saves', 'load', 'menu', 'clockHint', 'status',
    'pause', 'resume', 'speed', 'dateField', 'seconds', 'run_until', 'saveName', 'save', 'files', 'time',
    'date', 'timeout', 'event', 'paused', 'resumed', 'external_pause', 'observation_lost', 'unchanged',
    'queued', 'launched', 'completed', 'rate0', 'rate1', 'rate2', 'rate3', 'rate4', 'gameKey',
    'validate', 'missing', 'playable', 'invalid', 'exclude',
  ],
  'observed.': [
    'snapshot', 'see_detail', 'government', 'agenda',
    'tradition_adoptions', 'edict_state', 'sector', 'leader',
    'anomaly', 'special_project', 'fleet_navigation', 'visible_bypass',
    'orbit_target', 'default_fleet_automation', 'army', 'ship_design',
    'ship_component', 'planet_army_settings', 'family_observation_status', 'species_rights',
    'megastructure',
    'heading', 'menu', 'topbar', 'governance', 'species_megastructures', 'military.logistics', 'contact',
    'no_quote', 'closed', 'enabled', 'disabled', 'impossible', 'counts', 'attached', 'unattached',
    'alert', 'unknown', 'saved', 'partial', 'empty', 'mission', 'timeout', 'source', 'engine',
    'unavailable',
  ],
  'dev.managed_': ['chat', 'plans', 'state'],
  'execution.archive.': ['displayed', 'storage', 'enable', 'disable'],
  '': [...CHANNEL_VERSION_KEYS, ...CHANNEL_VERSION_KEYS.map((k) => `${k}.alpha`)],
  'nav.': ['overview', 'command', 'military', 'diplomacy', 'modules', 'settings'],
  'posture.': ['peace', 'war', 'unknown'],
  'role.': ['supreme_leader', 'economy', 'diplomacy', 'military'],
  'dept.state.': ['unconfigured', 'idle', 'working', 'error', 'disabled', 'waiting_pause', 'write_locked'],
  'tier.': ['response', 'proposal', 'planned', 'submitted', 'accepted', 'verified', 'recorded', 'uncertain', 'failed', 'rejected', 'cancelled', 'deferred', 'ungrounded', 'unknown', 'arrived', 'controlled'],
  'grounding.kind.': ['technology', 'building', 'district', 'zone', 'colony', 'planet', 'fleet', 'system'],
  'grounding.claim.': ['full_employment', 'neighboring_country', 'agreement_presence'],
  'area.': ['physics', 'society', 'engineering'],
  'link.': ['boot', 'live', 'observing', 'lost', 'verifying', 'mismatch'],
  'veil.': ['lost', 'verifying', 'mismatch'],
  'evcat.': ['department', 'execution', 'diplomacy', 'military', 'crisis', 'system', 'connection'],
  'chat.gate.': ['no_identity', 'link_down', 'not_delegated',  'model_not_configured', 'role_retired', 'pause_game', 'window_unavailable'],
  'execution.grant.': ['adapter_required', 'edition_action_unavailable', 'read_only', 'campaign_identity_required', 'multiplayer_locked', 'single_player_required', 'governance_required', 'player_required'],
  'execution.action.': ['start_research', 'build_building', 'move_fleet', 'diplomacy_action'],
  'execution.receipt.': ['pending_save', 'confirmed_by_save', 'effect_refuted_by_save', 'rejected_before_post'],
  'execution.query.': ['move_fleet', 'build_building'],
  'chat.delivery.': ['queued', 'running', 'completed', 'failed', 'cancelled', 'poll_lost'],
  'chat.intro.': ['supreme_leader', 'economy', 'diplomacy', 'military'],
  'research.slot.': ['selected', 'empty', 'unknown'],
  'dip.commitment.': ['active', 'fulfilled', 'broken', 'cancelled'],
  'outcome.': ['submitted', 'accepted', 'verified', 'uncertain', 'deferred', 'failed'],
  'ovl.tab.': ['comms', 'notices', 'tasks'],
  'login.phase.': ['starting', 'ready', 'error', 'restarting', 'stopping', 'stopped'],
  'launch.reason.': L.REASON_CODES,
  'launch.next.': L.REASON_CODES,
  'launch.err.': L.ERROR_CODES,
  'launch.check.': [...L.PREFLIGHT_CHECKS, ...L.PREFLIGHT_CHECKS.map((c) => `${c}.failed`), ...L.PREFLIGHT_CHECKS.map((c) => `${c}.fix`), 'game_not_running.ours', 'game_not_running.ours_note'],
  'launch.guard.': ['main_menu', 'allowed', 'locked', 'not_installed'],
  'launch.status.': L.OUTCOME_STATUSES,
  'launch.feature.': [...L.RESTRICTED_FEATURES, ...L.AVAILABLE_FEATURES],
  'launch.upgrade.': L.UPGRADE_PATHS,
  'launch.source.': ['default', 'operator_flag', 'launch', 'read_only_choice'],
  'launch.why.': ['operator_requested', 'running_from_ogas', 'launch_in_progress', 'preflight_pending', 'already_read_only', 'playset_required', 'playset_unresolved'],
  'launch.progress.': ['queued', 'running'],
  'launch.action.': ['launch', 'plain', 'read_only'],
  'launch.consistency.': L.CONSISTENCY_STATUSES,
  'launch.mod.status.': L.MOD_STATUSES,
  'launch.mod.source.': ['steam', 'local'],
  'playset.origin.': L.ORIGINS,
  'launch.path.': ['game_executable', 'native_runtime_dir', 'steam_root', 'mod_user_data_dir'],
  'launch.path.source.': ['setting', 'detected', 'missing'],
};

test('every static message key used by the bridge exists in en.js', () => {
  const missing = new Map();
  const re = [
    /\b(?:t|plural)\(\s*'([a-z0-9_.]+)'/g,                 // t('key'), ctx.plural('key', n)
    /'((?:mil|dip|chat|delivery)\.err\.[a-z0-9_]+)'/g,       // error codes returned by logic modules
    /labelKey:\s*'([a-z0-9_.]+)'/g,                          // labelKey: 'delivery.sent'
  ];
  for (const f of files(ROOT)) {
    const src = fs.readFileSync(f, 'utf8');
    for (const r of re) for (const m of src.matchAll(r)) if (!has(m[1])) missing.set(m[1], path.relative(ROOT, f));
  }
  for (const [prefix, values] of Object.entries(DYNAMIC)) for (const v of values) if (!has(prefix + v)) missing.set(prefix + v, '(dynamic)');
  assert.deepEqual([...missing.entries()].sort(), [], 'missing English messages');
});

test('English plural messages provide an "other" form and placeholders are well formed', () => {
  for (const [k, v] of Object.entries(en)) {
    assert.equal(typeof v, 'string', k);
    if (/\.(zero|one|two|few|many)$/.test(k)) assert.ok(en[k.replace(/\.\w+$/, '.other')], `${k} needs a .other form`);
    assert.ok(!/\{[^}a-z0-9_]/i.test(v), `${k} has a malformed placeholder`);
  }
});
