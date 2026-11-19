import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { validateManifest, validateTheme, validateCinematic, themeToCssVars, sanitizeColor, safeRelPath, resolvePackUrl, MAX_DECOR_MS } from '../js/logic/packs.js';
import { createTimelinePlayer, substitute, formatStartupStep } from '../js/logic/timeline.js';

const root = fileURLToPath(new URL('..', import.meta.url));
const readJson = (p) => JSON.parse(readFileSync(root + p, 'utf8'));

test('manifest validation', () => {
  const ok = { format: 'ogas-pack/1', kind: 'theme', id: 'my-theme', name: 'Mine', version: '1.0.0', entry: 'theme.json' };
  assert.equal(validateManifest(ok).ok, true);
  assert.ok(validateManifest({ ...ok, id: 'Bad Id' }).errors.includes('manifest.id'));
  assert.ok(validateManifest({ ...ok, entry: '../x.json' }).errors.includes('manifest.entry'));
  assert.ok(validateManifest({ ...ok, entry: 'theme.js' }).errors.includes('manifest.entry'));
  assert.ok(validateManifest(ok, { kind: 'cinematic' }).errors.includes('manifest.kind_mismatch'));
});

test('paths and colors are sanitized', () => {
  assert.equal(safeRelPath('a/b.png'), true);
  assert.equal(safeRelPath('/etc/x.png'), false);
  assert.equal(safeRelPath('https://x/y.png'), false);
  assert.equal(safeRelPath('x.js'), false);
  assert.equal(resolvePackUrl('packs/themes/a/', 'img/b c.png'), 'packs/themes/a/img/b%20c.png');
  assert.equal(sanitizeColor('#abc'), '#abc');
  assert.equal(sanitizeColor('rgba(1, 2, 3, 0.5)'), 'rgba(1, 2, 3, 0.5)');
  assert.equal(sanitizeColor('url(x)'), null);
  assert.equal(sanitizeColor('red; background:url(x)'), null);
});

test('theme validation fills defaults, clamps and warns', () => {
  const r = validateTheme({ schema: 'ogas.theme/1', palette: { ink: '#fff', bogus: '#000', alert: 'url(x)' }, surface: { reflection: 9 } });
  assert.equal(r.ok, true);
  assert.equal(r.theme.palette.ink, '#fff');
  assert.equal(r.theme.surface.reflection, 1);
  assert.ok(r.warnings.includes('theme.palette.alert'));
  assert.ok(r.warnings.includes('theme.palette.unknown:bogus'));
  assert.equal(validateTheme({ schema: 'nope' }).ok, false);
  assert.equal(validateTheme({ schema: 'ogas.theme/1', css: '../x.css' }).ok, false);
});

test('css vars follow the light direction', () => {
  const t = validateTheme({ schema: 'ogas.theme/1', light: { from_deg: 90 } }).theme;
  const v = themeToCssVars(t);
  assert.equal(v['--light-x'], '1.000');
  assert.equal(Number(v['--light-y']), 0);
  assert.equal(v['--shadow-x'], '-16.0px', 'shadow cast away from the light');
});

test('builtin packs are valid through the same validators as community packs', () => {
  for (const id of ['blue-white-star', 'yellow-star', 'black-hole']) {
    const m = readJson(`packs/themes/${id}/manifest.json`);
    assert.equal(validateManifest(m, { kind: 'theme' }).ok, true, id);
    assert.equal(m.id, id);
    const t = validateTheme(readJson(`packs/themes/${id}/${m.entry}`));
    assert.deepEqual(t.errors, [], id);
    assert.deepEqual(t.warnings, [], id);
  }
  const cm = readJson('packs/cinematics/ogas-official/manifest.json');
  assert.equal(validateManifest(cm, { kind: 'cinematic' }).ok, true);
  const c = validateCinematic(readJson(`packs/cinematics/ogas-official/${cm.entry}`));
  assert.deepEqual(c.errors, []);
  assert.deepEqual(c.warnings, []);
  assert.ok(c.cinematic.decorMs <= MAX_DECOR_MS);
});

test('cinematic validation: progress step enforced, transition last, decorative budget', () => {
  const r = validateCinematic({ schema: 'ogas.cinematic/1', steps: [{ type: 'silence', ms: 500 }] });
  assert.equal(r.ok, true);
  assert.deepEqual(r.cinematic.steps.map((s) => s.type), ['silence', 'progress', 'transition']);
  assert.ok(r.warnings.includes('cinematic.progress_added'));
  assert.ok(validateCinematic({ schema: 'ogas.cinematic/1', steps: [{ type: 'transition' }, { type: 'silence' }] }).errors.includes('cinematic.transition_last'));
  const long = Array.from({ length: 4 }, () => ({ type: 'silence', ms: 3000 }));
  assert.ok(validateCinematic({ schema: 'ogas.cinematic/1', steps: long }).errors.includes('cinematic.too_long'));
  assert.ok(validateCinematic({ schema: 'ogas.cinematic/1', steps: [{ type: 'script', src: 'x.js' }] }).errors.length > 0);
});

function play(cin, vars) { return createTimelinePlayer(validateCinematic(cin).cinematic, { vars }); }

test('timeline: silence → beep → cursor → typed text, then waits for REAL readiness', () => {
  const p = play({ schema: 'ogas.cinematic/1', steps: [
    { type: 'silence', ms: 500 }, { type: 'tone', hz: 880, ms: 150 }, { type: 'cursor', ms: 300 },
    { type: 'print', text: 'EMPIRE {empire}', cps: 1000 }, { type: 'progress', until: 'ready' }, { type: 'transition', style: 'awaken', ms: 1000 },
  ] }, { empire: 'Kel' });
  let out = p.advance(0);
  assert.deepEqual(out.map((c) => c.op), ['silence']);
  out = p.advance(500);
  assert.ok(out.some((c) => c.op === 'tone' && c.hz === 880));
  out = p.advance(150);
  assert.ok(out.some((c) => c.op === 'cursor' && c.on));
  out = p.advance(300);
  out = p.advance(1000);
  assert.ok(out.some((c) => c.op === 'type' && c.text === 'EMPIRE Kel'));
  // no amount of time completes the progress step without readiness
  for (let i = 0; i < 50; i++) p.advance(1000, {});
  assert.equal(p.currentType, 'progress');
  out = p.advance(16, { startup: { steps: [{ id: 'backend', label: 'Backend', state: 'ok' }, { id: 'native', label: 'Native', state: 'running' }], ready: false } });
  assert.equal(out.filter((c) => c.op === 'line').length, 2);
  assert.equal(p.currentType, 'progress');
  out = p.advance(16, { startup: { steps: [{ id: 'backend', label: 'Backend', state: 'ok' }, { id: 'native', label: 'Native', state: 'unavailable' }], ready: true } });
  assert.ok(out.some((c) => c.op === 'update' && c.id === 'st-native'));
  assert.ok(out.some((c) => c.op === 'transition' && c.style === 'awaken'));
  out = p.advance(1000);
  assert.ok(out.some((c) => c.op === 'done'));
  assert.equal(p.result.ready, true);
});

test('timeline: unavailable telemetry is printed and readiness is not claimed', () => {
  const p = play({ schema: 'ogas.cinematic/1', steps: [{ type: 'progress' }, { type: 'transition', ms: 0 }] });
  const out = p.advance(16, { startupError: 'Unknown platform operation' });
  assert.ok(out.some((c) => c.op === 'line' && /UNAVAILABLE/.test(c.text)));
  assert.ok(out.some((c) => c.op === 'done'));
  assert.equal(p.result.ready, false);
  assert.equal(p.result.telemetry, 'unavailable');
});

test('timeline: skip ends immediately', () => {
  const p = play({ schema: 'ogas.cinematic/1', steps: [{ type: 'silence', ms: 3000 }] });
  p.advance(10);
  const out = p.advance(10, { skip: true });
  assert.deepEqual(out.map((c) => c.op), ['skip', 'done']);
  assert.equal(p.done, true);
  assert.equal(p.result.skipped, true);
});

test('timeline helpers', () => {
  assert.equal(substitute('{a}-{b}-{c}', { a: 1, b: null }), '1-—-{c}');
  assert.match(formatStartupStep({ id: 'x', label: 'Store', state: 'ok' }), /^Store \.+ \[OK\]$/);
});
