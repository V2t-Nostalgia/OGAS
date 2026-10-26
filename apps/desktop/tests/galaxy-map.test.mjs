import test from "node:test";
import assert from "node:assert/strict";
import { cubicPoint, galaxyCamera, galaxyLabels, normalizeGalaxy, normalizeIds, smoothRoutePath, smoothRouteSegments, zoomGalaxyCamera } from "../renderer/lib/galaxy-map.js";

test("builds only observed systems and edges", () => {
  const galaxy = normalizeGalaxy({
    systems: [
      { system_id: 1, display_name_hint: "A", position: { x: 0, y: 0 } },
      { system_id: 2, display_name_hint: "B", position: { x: 10, y: 0 } },
    ],
    edges: [
      { source: 1, target: 2 },
      { source: 2, target: 99 },
    ],
  });
  assert.equal(galaxy.nodes.length, 2);
  assert.equal(galaxy.edges.length, 1);
  assert.equal(galaxy.byId.get("99"), undefined);
  assert.equal(galaxy.nodes[0].name, "A");
});

test("uses deterministic topology layout when coordinates are absent", () => {
  const galaxy = normalizeGalaxy({
    systems: [{ system_id: 1 }, { system_id: 2 }],
    edges: [{ source: 1, target: 2 }],
  });
  assert.equal(galaxy.usedFallbackLayout, true);
  assert.ok(Number.isFinite(galaxy.nodes[0].x));
  assert.ok(Number.isFinite(galaxy.nodes[1].y));
});

test("normalizes route identifiers without manufacturing entries", () => {
  assert.deepEqual(normalizeIds([1, "2", { system_id: 3 }, null]), ["1", "2", "3"]);
});

test("builds finite smooth geometry from ordered real route anchors", () => {
  const points = [{ x: 20, y: 40 }, { x: 100, y: 80 }, { x: 180, y: 30 }];
  const segments = smoothRouteSegments(points, [{ x: 0, y: 0 }, { x: 18, y: -24 }, { x: 0, y: 0 }]);
  assert.equal(segments.length, 2);
  for (const segment of segments) {
    for (const point of [segment.start, segment.control1, segment.control2, segment.end]) {
      assert.ok(Number.isFinite(point.x));
      assert.ok(Number.isFinite(point.y));
    }
  }
  const midpoint = cubicPoint(segments[0], 0.5);
  assert.ok(Number.isFinite(midpoint.x) && Number.isFinite(midpoint.y));
  assert.match(smoothRoutePath(points), /^M 20\.00 40\.00 C /);
});

test("returns empty geometry for a degenerate route", () => {
  assert.deepEqual(smoothRouteSegments([]), []);
  assert.deepEqual(smoothRouteSegments([{ x: 1, y: 2 }]), []);
  assert.equal(smoothRoutePath([{ x: Number.NaN, y: 2 }, { x: 3, y: 4 }]), "");
});

test("preserves map aspect ratio and keeps focus and cursor-anchored zoom stable", () => {
  const galaxy = normalizeGalaxy({ systems: [
    { id: 1, x: 0, y: 0 }, { id: 2, x: 10, y: 10 }, { id: 3, x: 200, y: 80 },
  ] });
  const first = galaxy.byId.get("1"), second = galaxy.byId.get("2");
  assert.ok(Math.abs((second.x - first.x) - (second.y - first.y)) < 1e-9);
  const camera = galaxyCamera(galaxy, [1, 2]);
  assert.ok(camera.width < galaxy.width);
  for (const point of [first, second]) {
    assert.ok(point.x > camera.x && point.x < camera.x + camera.width);
    assert.ok(point.y > camera.y && point.y < camera.y + camera.height);
  }
  const zoomed = zoomGalaxyCamera(galaxy, camera, 1.2, first);
  assert.ok(Math.abs((first.x - camera.x) / camera.width - (first.x - zoomed.x) / zoomed.width) < 1e-9);
  assert.equal(zoomGalaxyCamera(galaxy, camera, 100).width, galaxy.width / 10);
  assert.equal(zoomGalaxyCamera(galaxy, camera, 0.001).width, galaxy.width);
});

test("dense labels avoid each other while route labels receive priority", () => {
  const galaxy = normalizeGalaxy({ systems: Array.from({ length: 300 }, (_, i) => ({ id: i, name: `System ${i}`, x: i % 20, y: Math.floor(i / 20) })) });
  const camera = galaxyCamera(galaxy);
  const labels = galaxyLabels(galaxy, camera, [50, 150, 250]);
  assert.ok(labels.size < galaxy.nodes.length);
  assert.ok(labels.has("50") && labels.has("150") && labels.has("250"));
  const bounds = [...labels.values()].map((label) => label.bounds);
  for (let i = 0; i < bounds.length; i += 1) for (const other of bounds.slice(i + 1)) {
    const rect = bounds[i];
    assert.ok(rect.x + rect.width <= other.x || other.x + other.width <= rect.x || rect.y + rect.height <= other.y || other.y + other.height <= rect.y);
  }
  assert.deepEqual(galaxyCamera(galaxy, ["missing"]), camera);
});
