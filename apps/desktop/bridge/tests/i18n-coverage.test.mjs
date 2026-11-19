// English catalog coverage: every statically referenced message key exists in en.js.
// Dynamic keys (template literals such as t(`nav.${id}`)) are covered by the
// enumerations listed in DYNAMIC below.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import en from '../js/locales/en.js';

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
  'nav.': ['overview', 'command', 'military', 'diplomacy', 'modules', 'settings'],
  'posture.': ['peace', 'war', 'unknown'],
  'role.': ['supreme_leader', 'economy', 'diplomacy', 'military'],
  'dept.state.': ['unconfigured', 'idle', 'working', 'error', 'disabled'],
  'tier.': ['response', 'proposal', 'planned', 'submitted', 'accepted', 'verified', 'recorded', 'uncertain', 'failed', 'rejected', 'cancelled', 'deferred', 'unknown', 'arrived', 'controlled'],
  'link.': ['boot', 'live', 'observing', 'lost', 'verifying', 'mismatch'],
  'veil.': ['lost', 'verifying', 'mismatch'],
  'evcat.': ['department', 'execution', 'diplomacy', 'military', 'crisis', 'system', 'connection'],
  'chat.gate.': ['no_identity', 'link_down', 'not_delegated', 'model_not_configured', 'role_retired'],
  'chat.intro.': ['supreme_leader', 'economy', 'diplomacy', 'military'],
  'research.slot.': ['selected', 'empty', 'unknown'],
  'dip.commitment.': ['active', 'fulfilled', 'broken', 'cancelled'],
  'outcome.': ['submitted', 'accepted', 'verified', 'uncertain', 'deferred', 'failed'],
  'ovl.tab.': ['comms', 'notices', 'tasks'],
  'login.phase.': ['starting', 'ready', 'error', 'restarting', 'stopping', 'stopped'],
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
