import { deepEqual } from '../core/store.js';

// Galaxy projection, geometry caching and dynamic diffing (contract §5.3). DOM-free.
// Only systems returned by bridge/galaxy exist. Nothing here invents geometry.

// Raw save coordinates → map space. Stellaris on-screen orientation mirrors x.
export function toMap(x, y) { return { x: -Number(x), y: Number(y) }; }

export function mapBounds(bounds) {
  if (!bounds) return null;
  const a = -Number(bounds.max_x), b = -Number(bounds.min_x);
  return { minX: Math.min(a, b), maxX: Math.max(a, b), minY: Number(bounds.min_y), maxY: Number(bounds.max_y) };
}

export function boundsFromSystems(systems) {
  if (!systems || !systems.length) return null;
  let minx = Infinity, maxx = -Infinity, miny = Infinity, maxy = -Infinity;
  for (const s of systems) { minx = Math.min(minx, s.x); maxx = Math.max(maxx, s.x); miny = Math.min(miny, s.y); maxy = Math.max(maxy, s.y); }
  return { min_x: minx, max_x: maxx, min_y: miny, max_y: maxy };
}

// View transform: screen = map * scale + t
export function fitTransform(bounds, width, height, padding = 24) {
  const mb = mapBounds(bounds);
  if (!mb || !(width > 0) || !(height > 0)) return { scale: 1, tx: width / 2 || 0, ty: height / 2 || 0 };
  const w = Math.max(1e-6, mb.maxX - mb.minX), h = Math.max(1e-6, mb.maxY - mb.minY);
  const aw = Math.max(1, width - padding * 2), ah = Math.max(1, height - padding * 2);
  let scale = Math.min(aw / w, ah / h);
  if (!Number.isFinite(scale) || scale <= 0) scale = 1;
  if (w < 1e-3 && h < 1e-3) scale = 1; // single system
  const tx = padding + (aw - w * scale) / 2 - mb.minX * scale;
  const ty = padding + (ah - h * scale) / 2 - mb.minY * scale;
  return { scale, tx, ty };
}

export function worldToScreen(t, mx, my) { return { x: mx * t.scale + t.tx, y: my * t.scale + t.ty }; }
export function screenToWorld(t, sx, sy) { return { x: (sx - t.tx) / t.scale, y: (sy - t.ty) / t.scale }; }

export function centeredTransform(center, scale, width, height) {
  return { scale, tx: width / 2 - center.x * scale, ty: height / 2 - center.y * scale };
}

export function zoomAt(t, factor, sx, sy, { min = 0.05, max = 80 } = {}) {
  const scale = Math.min(max, Math.max(min, t.scale * factor));
  const wx = (sx - t.tx) / t.scale, wy = (sy - t.ty) / t.scale;
  return { scale, tx: sx - wx * scale, ty: sy - wy * scale };
}

export function panBy(t, dx, dy) { return { ...t, tx: t.tx + dx, ty: t.ty + dy }; }

// Zoom limits relative to a fitted transform.
export function zoomLimits(fit) { return { min: fit.scale * 0.6, max: fit.scale * 24 }; }

// Uniform grid for nearest-system hit testing (map space).
export function createSpatialGrid(points, cellSize) {
  const cs = cellSize > 0 ? cellSize : 10;
  const cells = new Map();
  const key = (cx, cy) => `${cx},${cy}`;
  for (const p of points) {
    const k = key(Math.floor(p.mx / cs), Math.floor(p.my / cs));
    if (!cells.has(k)) cells.set(k, []);
    cells.get(k).push(p);
  }
  return {
    nearest(mx, my, maxDist, exclude) {
      const r = Math.max(1, Math.ceil(maxDist / cs));
      const cx = Math.floor(mx / cs), cy = Math.floor(my / cs);
      let best = null, bd = maxDist * maxDist;
      for (let i = cx - r; i <= cx + r; i++) for (let j = cy - r; j <= cy + r; j++) {
        for (const p of cells.get(key(i, j)) || []) {
          if (p === exclude) continue;
          const d = (p.mx - mx) ** 2 + (p.my - my) ** 2;
          if (d <= bd) { bd = d; best = p; }
        }
      }
      return best;
    },
  };
}

export function buildAdjacency(lanes) {
  const adj = new Map();
  const add = (a, b) => { if (!adj.has(a)) adj.set(a, new Set()); adj.get(a).add(b); };
  for (const l of lanes || []) {
    let a, b;
    if (Array.isArray(l)) [a, b] = l; else if (l && typeof l === 'object') { a = l.source; b = l.target; }
    a = Number(a); b = Number(b);
    if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) continue;
    add(a, b); add(b, a);
  }
  return adj;
}

function normGeometry(g) {
  const systems = (g.systems || []).map((s) => {
    const m = toMap(s.x, s.y);
    return { id: Number(s.id), name: s.name ?? null, x: Number(s.x), y: Number(s.y), mx: m.x, my: m.y,
      star_class: s.star_class ?? null, star_class_name: s.star_class_name ?? null,
      ...(s.charted_only ? { charted_only: true } : {}) };
  }).filter((s) => Number.isFinite(s.id) && Number.isFinite(s.mx) && Number.isFinite(s.my));
  const ids = new Set(systems.map((s) => s.id));
  const hyperlanes = (g.hyperlanes || []).map((l) => (Array.isArray(l) ? [Number(l[0]), Number(l[1])] : [Number(l.source), Number(l.target)]))
    .filter(([a, b]) => ids.has(a) && ids.has(b));
  const bounds = g.bounds || boundsFromSystems(systems);
  return { bounds, systems, hyperlanes };
}

// Dynamic layer diff → which system ids and fleets changed.
export function diffDynamic(prev, next) {
  const out = { full: !prev, systems: new Set(), fleets: new Set(), countries: false };
  if (!next) return { ...out, full: !!prev };
  if (!prev) {
    for (const s of next.systems || []) out.systems.add(Number(s.id));
    for (const f of next.fleets || []) out.fleets.add(String(f.fleet_id));
    out.countries = true;
    return out;
  }
  const ps = new Map((prev.systems || []).map((s) => [Number(s.id), s]));
  for (const s of next.systems || []) {
    const p = ps.get(Number(s.id));
    if (!deepEqual(p, s)) out.systems.add(Number(s.id));
    ps.delete(Number(s.id));
  }
  for (const id of ps.keys()) out.systems.add(id);
  const pf = new Map((prev.fleets || []).map((f) => [String(f.fleet_id), f]));
  for (const f of next.fleets || []) {
    const p = pf.get(String(f.fleet_id));
    if (!deepEqual(p, f)) {
      out.fleets.add(String(f.fleet_id));
      if (p) out.systems.add(Number(p.system_id));
      out.systems.add(Number(f.system_id));
    }
    pf.delete(String(f.fleet_id));
  }
  for (const [id, f] of pf) { out.fleets.add(id); out.systems.add(Number(f.system_id)); }
  out.countries = !deepEqual(prev.countries || [], next.countries || []);
  return out;
}

// Save fleet tables also contain fixed orbital installations. Keep their names
// available to inspectors without counting them as mobile forces.
const STATIONS = new Set(['shipclass_starbase', 'shipclass_mining_station', 'shipclass_research_station']);
export function isStation(row) {
  return row.stationary_installation === true || STATIONS.has(row.ship_class);
}

export function splitForces(rows) {
  const fleets = [], stations = [];
  for (const row of rows) (isStation(row) ? stations : fleets).push(row);
  return { fleets, stations };
}

export function aggregateFleets(fleets, playerCountryId) {
  const by = new Map();
  for (const f of fleets || []) {
    if (f.system_id == null || isStation(f)) continue;
    const sid = Number(f.system_id);
    if (!by.has(sid)) by.set(sid, { own: [], hostile: [], other: [], ownPower: 0, hostilePower: 0, militaryCount: 0 });
    const a = by.get(sid);
    const own = !f.hostile && playerCountryId != null && f.owner_country_id != null && Number(f.owner_country_id) === Number(playerCountryId);
    if (own) {
      a.own.push(f);
      if (f.kind !== 'civilian') a.militaryCount++;
      a.ownPower += Number(f.power) || 0;
    }
    else if (f.hostile) { a.hostile.push(f); a.hostilePower += Number(f.power) || 0; }
    else a.other.push(f);
  }
  const groups = [...by.values()];
  const armed = groups.filter(group => group.militaryCount);
  const meanPower = armed.reduce((sum, group) => sum + group.ownPower, 0) / (armed.length || 1);
  for (const group of groups) {
    group.major = group.militaryCount > 1 || (group.militaryCount > 0 && group.ownPower >= meanPower);
  }
  return by;
}

export function fleetTrack(fleet, adjacency) {
  if (!fleet.in_transit) return { legs: [], direction: null };
  const legs = (fleet.route_legs || []).filter(([a, b]) => adjacency.get(a)?.has(b));
  const direction = fleet.target_system_id != null && fleet.system_id != null &&
    fleet.target_system_id !== fleet.system_id && !legs.some(([a]) => a === fleet.system_id)
    ? [fleet.system_id, fleet.target_system_id] : null;
  return { legs, direction };
}

// A dashed lane has no heading. Render shared legs once per side, while
// direction marks stay directional and never become lines to the destination.
export function fleetTracks(fleets, adjacency, selected, level) {
  if (selected == null && level !== 'local') return [];
  const tracks = new Map();
  for (const fleet of fleets) {
    if (selected != null && (fleet.system_id == null || Number(fleet.system_id) !== selected)) continue;
    const { legs, direction } = fleetTrack(fleet, adjacency);
    const hostile = !!fleet.hostile;
    for (const [from, to] of legs) {
      const key = [hostile, Math.min(from, to), Math.max(from, to)].join(':');
      tracks.set(key, { from, to, hostile });
    }
    if (direction) {
      const [from, to] = direction;
      tracks.set([hostile, 'direction', from, to].join(':'), { from, to, hostile, directionOnly: true });
    }
  }
  return [...tracks.values()];
}

export function createGalaxyCache() {
  let geometryKey = null;
  let geometry = null;
  let byId = new Map();
  let adjacency = new Map();
  let grid = null;
  let dynamic = null;
  let dynById = new Map();
  let meta = { snapshot_id: null, game_date: null, visibility: null };
  let revision = 0; // increments when geometry changes (render cache key)
  let chart = null;
  let communications = [];

  function rebuild() {
    byId = new Map(geometry.systems.map((s) => [s.id, s]));
    adjacency = buildAdjacency(geometry.hyperlanes);
    const mb = mapBounds(geometry.bounds);
    const span = mb ? Math.max(mb.maxX - mb.minX, mb.maxY - mb.minY) : 100;
    grid = createSpatialGrid(geometry.systems, Math.max(1, span / 40));
    revision++;
  }

  return {
    // Ingest a bridge/galaxy response. Returns {geometryChanged, changes, needsFull}.
    ingest(resp) {
      if (!resp) return { geometryChanged: false, changes: null, needsFull: false };
      let geometryChanged = false;
      if (resp.geometry) {
        geometry = normGeometry(resp.geometry);
        geometryKey = resp.geometry_key ?? null;
        rebuild();
        geometryChanged = true;
      } else if (resp.geometry_key !== geometryKey || !geometry) {
        // The server omitted geometry but our cache does not match: refetch without `since`.
        return { geometryChanged: false, changes: null, needsFull: true };
      }
      const changes = diffDynamic(dynamic, resp.dynamic || null);
      const dateChanged = meta.game_date !== (resp.game_date ?? null);
      const chartChanged = !!chart !== !!resp.chart ||
        !deepEqual(communications, resp.chart?.countries || []);
      dynamic = resp.dynamic || null;
      dynById = new Map(((dynamic && dynamic.systems) || []).map((s) => [Number(s.id), s]));
      meta = { snapshot_id: resp.snapshot_id ?? null, game_date: resp.game_date ?? null, visibility: resp.visibility ?? null };
      if (resp.chart) {
        chart ||= createGalaxyCache();
        const chartKey = resp.chart.geometry_key ?? resp.geometry_key;
        const chartGeometry = chart.since === chartKey ? null : resp.chart.geometry;
        const chartUpdate = chart.ingest({ ...resp, chart: null, geometry_key: chartKey, geometry: chartGeometry });
        geometryChanged ||= chartUpdate.geometryChanged;
        communications = resp.chart.countries || [];
      } else {
        chart = null;
        communications = [];
      }
      return { geometryChanged, changes, dateChanged, chartChanged, needsFull: false };
    },
    // Use military/{id}.map as a geometry source (only when bridge/galaxy is unavailable).
    ingestMilitaryMap(map) {
      if (!map || !Array.isArray(map.systems)) return false;
      const key = `military:${map.source_snapshot || ''}:${map.systems.length}`;
      if (key === geometryKey && geometry) return false;
      // ASSUMPTION(Q2): military.map uses the same raw save coordinates as bridge/galaxy.
      geometry = normGeometry({ systems: map.systems.map((s) => ({ id: s.system_id ?? s.id, name: s.name, x: s.x, y: s.y })), hyperlanes: (map.edges || []).map((e) => [e.source, e.target]) });
      geometryKey = key;
      rebuild();
      if (!dynamic) {
        dynamic = { systems: map.systems.map((s) => ({ id: Number(s.system_id ?? s.id), surveyed: s.surveyed ?? null,
          survey_status: s.survey_status, owned_by_player: !!s.owned,
          owner_country_id: s.owned ? map.country_id ?? null : null })), countries: [], fleets: [] };
        dynById = new Map(dynamic.systems.map((s) => [s.id, s]));
      }
      return true;
    },
    get since() { return geometryKey; },
    get geometry() { return geometry; },
    get chart() { return chart; },
    get communications() { return communications; },
    get dynamic() { return dynamic; },
    get meta() { return meta; },
    get revision() { return revision; },
    get adjacency() { return adjacency; },
    system(id) { return byId.get(Number(id)) || null; },
    dyn(id) { return dynById.get(Number(id)) || null; },
    nearest(mx, my, maxDist) { return grid ? grid.nearest(mx, my, maxDist) : null; },
    country(id) { return ((dynamic && dynamic.countries) || []).find((c) => Number(c.country_id) === Number(id)) || null; },
    reset() { geometryKey = null; geometry = null; dynamic = null; chart = null; communications = []; byId = new Map(); dynById = new Map(); adjacency = new Map(); grid = null; revision++; },
  };
}

// Label density: show names only when systems are far enough apart on screen.
export function labelsVisible(scale, typicalSpacing) { return scale * typicalSpacing > 46; }
