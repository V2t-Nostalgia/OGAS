import test from 'node:test';
import assert from 'node:assert/strict';
import { mapDetailLevel, territoryFields, labelBox, labelPriority } from '../js/logic/territory.js';

const star = (id, mx, my, owner) => ({id, mx, my, owner});
function render(systems, lanes) {
  const owners = new Map(systems.map(p => [p.id, p.owner]));
  return territoryFields(systems, lanes, id => owners.get(id), 12);
}
function covers({fields, step}, x, y, owner) {
  return fields.get(owner)?.cells.some(([a, b]) => x >= a && y >= b && x < a + step && y < b + step);
}

test('only observed same-owner hyperlanes join territory, preserving enclaves and intervening fog', () => {
  const stars = [star(1, 0, 0, 'A'), star(2, 20, 0, 'A'), star(3, 0, 20, 'A'), star(4, 20, 20, 'A'),
    star(5, 40, 20, 'A'), star(6, 20, 40, 'B'), star(7, 4, 40, null)];
  const result = render(stars, [[1, 2], [2, 4], [4, 3], [3, 1], [4, 6], [3, 7], [5, 99]]);
  assert.ok(covers(result, 10, 0, 'A'), 'a real same-owner lane is connected');
  assert.ok(covers(result, 40, 20, 'A'), 'the disconnected outpost is drawn');
  assert.ok(covers(result, 20, 40, 'B'));
  assert.ok(!covers(result, 10, 10, 'A'), 'the centre of the cycle is not filled');
  assert.ok(!covers(result, 30, 20, 'A'), 'nearby same-owner stars without a lane stay disconnected');
  assert.ok(!covers(result, 20, 30, 'A') && !covers(result, 20, 30, 'B'));
  assert.ok(!covers(result, 4, 40, 'A'));
});

test('an unowned or rival position clips same-owner corridors', () => {
  const stars = [star(1, 0, 0, 'A'), star(2, 24, 0, 'A'), star(3, 12, 0, 'B')];
  const fields = render(stars, [[1, 2]]);
  assert.ok(!covers(fields, 12, 0, 'A'));
  assert.ok(covers(fields, 12, 0, 'B'));
});

test('opposite row ends keep separate borders across negative coordinates', () => {
  const a = star(1, -20, 0, 'A'), b = star(2, 20, -1, 'A');
  const field = stars => render(stars, []).fields.get('A');
  const both = field([a, b]);
  assert.deepEqual(both.edges, [...field([a]).edges, ...field([b]).edges]);
});

test('screen spacing chooses three detail levels', () => {
  assert.equal(mapDetailLevel(14.9), 'panorama');
  assert.equal(mapDetailLevel(15), 'region');
  assert.equal(mapDetailLevel(34), 'local');
});

test('Fit remains a panorama on a wide table and the first zoom step opens the region', () => {
  assert.equal(mapDetailLevel(30, 1), 'panorama');
  assert.equal(mapDetailLevel(64, 1), 'panorama');
  assert.equal(mapDetailLevel(43, 1.4), 'region');
  assert.equal(mapDetailLevel(55, 1.8), 'local');
  assert.equal(mapDetailLevel(12, 1.8), 'panorama');
});

test('strategic points take space before ordinary labels and avoid fleet counts', () => {
  const ranks = [{ selected: true }, { highlighted: true }, { owned: true, colonies: 1 },
    { threat: true }, { major: true }, { starbase: true }, {}, { chartedOnly: true }].map(labelPriority);
  assert.ok(ranks.every((value, i) => !i || ranks[i - 1] > value));
  const point = { x: 60, y: 40 }, bounds = { w: 160, h: 100 };
  const occupied = [{ x: 62, y: 26, w: 25, h: 16 }];
  const box = labelBox(point, 36, 8, bounds, occupied);
  assert.ok(box.x + box.w < point.x);
  const full = [{ x: 0, y: 0, ...bounds }];
  assert.equal(labelBox(point, 36, 8, bounds, full), null);
  assert.ok(labelBox(point, 36, 8, bounds, full, true));
});
