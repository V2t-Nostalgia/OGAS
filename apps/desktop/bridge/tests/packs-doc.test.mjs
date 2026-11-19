// The worked examples in docs/PACKS.md must pass the real validators.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { validateManifest, validateTheme, validateCinematic } from '../js/logic/packs.js';

const doc = fs.readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'docs', 'PACKS.md'), 'utf8');
const blocks = [...doc.matchAll(/```json\r?\n([\s\S]*?)```/g)].map((m) => JSON.parse(m[1]));

test('PACKS.md examples are valid packs', () => {
  const manifests = blocks.filter((b) => b.format);
  const themes = blocks.filter((b) => b.schema === 'ogas.theme/1');
  const cinematics = blocks.filter((b) => b.schema === 'ogas.cinematic/1');
  assert.ok(manifests.length && themes.length && cinematics.length, 'doc has manifest, theme and cinematic examples');
  for (const m of manifests) assert.deepEqual(validateManifest(m).errors, []);
  for (const t of themes) {
    const r = validateTheme(t);
    assert.deepEqual([r.errors, r.warnings], [[], []]);
  }
  for (const c of cinematics) {
    const r = validateCinematic(c);
    assert.deepEqual([r.errors, r.warnings], [[], []]);
    assert.ok(r.cinematic.decorMs <= 5000);
  }
});
