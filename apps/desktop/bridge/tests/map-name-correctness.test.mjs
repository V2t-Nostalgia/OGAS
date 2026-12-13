import test from 'node:test';
import assert from 'node:assert/strict';
import { aggregateFleets, buildAdjacency, fleetTrack, fleetTracks, splitForces } from '../js/logic/galaxy.js';
import { summarizeTick } from '../js/logic/execution.js';

test('fleet tracks draw only saved, known hyperlane legs and mark a separate direction', () => {
  const graph = buildAdjacency([[1, 2], [2, 3]]);
  assert.deepEqual(fleetTrack({ in_transit: true, system_id: 1, target_system_id: 3,
    route_legs: [[1, 2], [2, 3], [3, 8]] }, graph), { legs: [[1, 2], [2, 3]], direction: null });
  assert.deepEqual(fleetTrack({ in_transit: true, system_id: 1, target_system_id: 3 }, graph),
    { legs: [], direction: [1, 3] });
  assert.deepEqual(fleetTrack({ in_transit: true, system_id: null, target_system_id: 3 }, graph),
    { legs: [], direction: null });
  assert.equal(aggregateFleets([{ fleet_id: 1, system_id: null, owner_country_id: 0 }], 0).size, 0);
});

test('shared legs are drawn once and selection isolates the chosen system without inventing a route', () => {
  const lanes = buildAdjacency([[585, 691], [691, 491]]);
  const convoy = { in_transit: true, system_id: 585, target_system_id: 614, route_legs: [[585, 691]] };
  const unknownRoute = { in_transit: true, system_id: 491, target_system_id: 614 };
  const rows = [...Array(8).fill(convoy), unknownRoute, unknownRoute];
  const leg = { from: 585, to: 691, hostile: false };
  const direction = { from: 491, to: 614, hostile: false, directionOnly: true };
  assert.deepEqual(fleetTracks(rows, lanes, null, 'local'), [leg, direction]);
  assert.deepEqual(fleetTracks(rows, lanes, 585, 'region'), [leg]);
  assert.deepEqual(fleetTracks(rows, lanes, 491, 'local'), [direction]);
  assert.deepEqual(fleetTracks(rows, lanes, null, 'panorama'), []);
});

test('Enberg separates orbital stations from ships and never attributes an unknown owner to country zero', () => {
  const classes = ['starbase', 'constructor', 'research_station', 'starbase'];
  const rows = classes.map((type, fleet_id) => ({ system_id: 36, owner_country_id: 0,
    fleet_id, ship_class: 'shipclass_' + type }));
  const { fleets, stations } = splitForces(rows);
  assert.deepEqual(fleets, [rows[1]]);
  assert.deepEqual(stations, [rows[0], rows[2], rows[3]]);
  assert.equal(aggregateFleets(stations, 0).size, 0);
  const contact = { system_id: 36, owner_country_id: null, hostile: true };
  const system = aggregateFleets([...rows, contact], 0).get(36);
  assert.deepEqual(system.own, fleets);
  assert.deepEqual(system.hostile, [contact]);
});

test('the rate limit outcome uses localized text and retains the technical detail', () => {
  const raw = 'Department Planner: ModelPoolExhaustedError: Economy=Rate Limited';
  const [failed] = summarizeTick({ errors: [raw] });
  assert.equal(failed.tier, 'failed');
  assert.deepEqual(failed.items, [{ detailKey: 'outcome.model_rate_limited', technicalDetail: raw }]);
});

test('panorama marks grouped fleets and powerful single fleets, excluding civilian stations', () => {
  const fleet = (system_id, power) => ({ system_id, power, owner_country_id: 0, kind: 'military' });
  const groups = aggregateFleets([fleet(0, 2), fleet(1, 1), fleet(1, 1), fleet(2, 90),
    { ...fleet(3, 999), ship_class: 'shipclass_starbase' }], 0);
  assert.equal(groups.get(0).major, false);
  assert.equal(groups.get(1).militaryCount, 2);
  assert.equal(groups.get(1).major, true);
  assert.equal(groups.get(2).major, true);
  assert.equal(groups.has(3), false);
});
