import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createGalaxyCache, fitTransform, worldToScreen, screenToWorld, zoomAt, toMap, diffDynamic, aggregateFleets } from '../js/logic/galaxy.js';

const geom = {
  bounds: { min_x: -100, max_x: 100, min_y: -50, max_y: 50 },
  systems: [{ id: 1, name: 'Sol', x: 100, y: 0 }, { id: 2, name: 'Alpha', x: -100, y: 50 }, { id: 3, name: 'Beta', x: 0, y: -50 }],
  hyperlanes: [[1, 2], [2, 3], [3, 99]],
};
const dyn = (o = {}) => ({
  systems: [{ id: 1, owner_country_id: 3, owned_by_player: true, colonies: 1, starbase: true, surveyed: true }, { id: 2, owner_country_id: null, owned_by_player: false, colonies: 0, starbase: false, surveyed: false }],
  countries: [{ country_id: 3, name: 'Us', relation: 'self' }],
  fleets: [{ fleet_id: 10, owner_country_id: 3, system_id: 1, power: 100, ships: 3, kind: 'military', in_transit: false, hostile: false }],
  ...o,
});

test('x axis is mirrored (Stellaris orientation)', () => {
  assert.deepEqual(toMap(100, 5), { x: -100, y: 5 });
});

test('fit transform keeps all systems inside the viewport, round-trips', () => {
  const t = fitTransform(geom.bounds, 800, 400, 20);
  for (const s of geom.systems) {
    const m = toMap(s.x, s.y);
    const p = worldToScreen(t, m.x, m.y);
    assert.ok(p.x >= 19.99 && p.x <= 780.01 && p.y >= 19.99 && p.y <= 380.01, JSON.stringify(p));
    const w = screenToWorld(t, p.x, p.y);
    assert.ok(Math.abs(w.x - m.x) < 1e-9 && Math.abs(w.y - m.y) < 1e-9);
  }
  // Sol (x=100) is on the left after mirroring
  const sol = worldToScreen(t, -100, 0);
  assert.ok(sol.x < 400);
});

test('zoomAt keeps the cursor point fixed and clamps', () => {
  const t = fitTransform(geom.bounds, 800, 400);
  const before = screenToWorld(t, 300, 200);
  const z = zoomAt(t, 2, 300, 200);
  const after = screenToWorld(z, 300, 200);
  assert.ok(Math.abs(before.x - after.x) < 1e-9);
  assert.equal(zoomAt(t, 1e9, 0, 0, { min: 0.1, max: 5 }).scale, 5);
});

test('cache: geometry cached by key; lanes to unknown systems dropped; since round trip', () => {
  const c = createGalaxyCache();
  const r1 = c.ingest({ geometry_key: 'g1', geometry: geom, dynamic: dyn(), snapshot_id: 's1', game_date: '2231.01.01' });
  assert.equal(r1.geometryChanged, true);
  assert.equal(c.since, 'g1');
  assert.equal(c.geometry.hyperlanes.length, 2, 'lane to undiscovered system 99 must not be drawn');
  assert.equal(c.system(1).mx, -100);
  const rev = c.revision;
  const r2 = c.ingest({ geometry_key: 'g1', geometry: null, dynamic: dyn() });
  assert.equal(r2.geometryChanged, false);
  assert.equal(c.revision, rev);
  assert.equal(r2.changes.systems.size, 0);
  assert.equal(r2.changes.fleets.size, 0);
  const r3 = c.ingest({ geometry_key: 'g2', geometry: null, dynamic: dyn() });
  assert.equal(r3.needsFull, true, 'mismatched key without geometry demands a full refetch');
  assert.equal(c.nearest(-99, 1, 5).id, 1);
  assert.equal(c.nearest(0, 0, 1), null);
});

test('dynamic diff reports only the limited changes between observations', () => {
  const a = dyn();
  const b = dyn({ fleets: [{ ...a.fleets[0], system_id: 2 }] });
  const d = diffDynamic(a, b);
  assert.deepEqual([...d.fleets], ['10']);
  assert.deepEqual([...d.systems].sort(), [1, 2]);
  const c2 = dyn();
  c2.systems[1] = { ...c2.systems[1], owner_country_id: 3 };
  assert.deepEqual([...diffDynamic(a, c2).systems], [2]);
  assert.equal(diffDynamic(null, a).full, true);
});

test('fleet aggregation by system and side', () => {
  const agg = aggregateFleets([
    { fleet_id: 1, owner_country_id: 3, system_id: 5, power: 10 },
    { fleet_id: 2, owner_country_id: 8, system_id: 5, power: 30, hostile: true },
    { fleet_id: 3, owner_country_id: 9, system_id: 6, power: 5 },
  ], 3);
  assert.equal(agg.get(5).ownPower, 10);
  assert.equal(agg.get(5).hostilePower, 30);
  assert.equal(agg.get(6).other.length, 1);
});

test('military map fallback uses the same projection', () => {
  const c = createGalaxyCache();
  assert.equal(c.ingestMilitaryMap({ systems: [{ id: 1, system_id: 1, name: 'A', x: 10, y: 0, owned: true }], edges: [], country_id: 3 }), true);
  assert.equal(c.system(1).mx, -10);
  assert.equal(c.dyn(1).owned_by_player, true);
});
