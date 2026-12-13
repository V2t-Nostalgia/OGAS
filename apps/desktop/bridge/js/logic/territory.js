// A bounded field around each observed owner, joined only along same-owner lanes.
import { createSpatialGrid } from './galaxy.js';

export function territoryFields(systems, lanes, ownerOf, spacing) {
  const step = spacing / 12;
  const limit = spacing * 1.3;
  const grid = createSpatialGrid(systems, limit);
  let left = Infinity, right = -Infinity;
  const points = new Map(systems.map(s => {
    const other = grid.nearest(s.mx, s.my, limit, s);
    const nearest = other ? Math.hypot(s.mx - other.mx, s.my - other.my) : limit;
    const radius = nearest * 0.43;
    left = Math.min(left, Math.floor((s.mx - radius) / step));
    right = Math.max(right, Math.floor((s.mx + radius) / step));
    return [s.id, { ...s, owner: ownerOf(s.id), radius }];
  }));
  const reserved = new Map();
  const occupied = new Map();
  // Lanes are narrower than both endpoint discs. Pad each row by one
  // empty cell so horizontal neighbours never wrap into the next row.
  const stride = right - left + 2;
  const key = (x, y) => y * stride + x;
  function visit(a, b, radius, apply) {
    const dx = b.mx - a.mx, dy = b.my - a.my, lengthSq = dx * dx + dy * dy;
    for (let j = Math.floor((Math.min(a.my, b.my) - radius) / step); (j + 0.5) * step <= Math.max(a.my, b.my) + radius; j++) {
      for (let i = Math.floor((Math.min(a.mx, b.mx) - radius) / step); (i + 0.5) * step <= Math.max(a.mx, b.mx) + radius; i++) {
        const x = (i + 0.5) * step - a.mx, y = (j + 0.5) * step - a.my;
        const t = lengthSq ? Math.max(0, Math.min(1, (x * dx + y * dy) / lengthSq)) : 0;
        if ((x - t * dx) ** 2 + (y - t * dy) ** 2 <= radius ** 2) apply(i, j);
      }
    }
  }
  for (const p of points.values()) {
    visit(p, p, p.radius, (x, y) => {
      const k = key(x, y);
      reserved.set(k, p.owner);
      if (p.owner !== null) occupied.set(k, { x, y, owner: p.owner });
    });
  }
  for (const [from, to] of lanes) {
    const a = points.get(from), b = points.get(to);
    if (!a || !b || a.owner === null || a.owner !== b.owner) continue;
    visit(a, b, Math.min(a.radius, b.radius) * 0.7, (x, y) => {
      const k = key(x, y), previous = occupied.get(k);
      if (reserved.has(k) && reserved.get(k) !== a.owner) return;
      const owner = previous && previous.owner !== a.owner ? null : a.owner;
      occupied.set(k, { x, y, owner });
    });
  }

  const fields = new Map();
  for (const [k, { x, y, owner }] of occupied) {
    if (owner === null) continue;
    if (!fields.has(owner)) fields.set(owner, { cells: [], edges: [] });
    const { cells, edges } = fields.get(owner);
    const x0 = x * step, x1 = (x + 1) * step, y0 = y * step, y1 = (y + 1) * step;
    cells.push([x0, y0]);
    if (occupied.get(k - stride)?.owner !== owner) edges.push([x0, y0, x1, y0]);
    if (occupied.get(k + stride)?.owner !== owner) edges.push([x0, y1, x1, y1]);
    if (occupied.get(k - 1)?.owner !== owner) edges.push([x0, y0, x0, y1]);
    if (occupied.get(k + 1)?.owner !== owner) edges.push([x1, y0, x1, y1]);
  }
  return { fields, step };
}

export function mapDetailLevel(spacingPx, zoom = Infinity) {
  if (spacingPx < 15 || zoom <= 1) return 'panorama';
  if (spacingPx < 34 || zoom < 1.75) return 'region';
  return 'local';
}

// Higher priorities get first choice of label space. The full chart can
// contain positions without current system intel.
export function labelPriority({ selected, highlighted, owned, colonies, starbase, threat, major, chartedOnly }) {
  if (selected) return 8;
  if (highlighted) return 7;
  if (chartedOnly) return 0;
  if (owned && colonies) return 6;
  if (threat) return 5;
  if (major) return 4;
  if (owned || starbase) return 3;
  return 1;
}

export function labelBox(point, width, gap, bounds, occupied, selected) {
  const { x, y } = point;
  const w = Math.ceil(width) + 8, h = 18;
  const positions = [
    { x: x + gap, y: y - h / 2 }, { x: x - gap - w, y: y - h / 2 },
    { x: x - w / 2, y: y + gap }, { x: x - w / 2, y: y - gap - h },
  ];
  const fits = p => p.x >= 0 && p.x + w <= bounds.w && p.y >= 0 && p.y + h <= bounds.h;
  const free = p => !occupied.some(q => p.x < q.x + q.w && p.x + w > q.x && p.y < q.y + q.h && p.y + h > q.y);
  const place = positions.find(p => fits(p) && free(p)) || (selected && positions.find(fits));
  return place ? { ...place, w, h } : null;
}
