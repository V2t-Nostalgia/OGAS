function systemId(system) {
  return String(system?.system_id ?? system?.id ?? system?.name ?? "");
}

function endpointId(value) {
  if (value && typeof value === "object") return systemId(value);
  return String(value ?? "");
}

function numericPosition(system) {
  const source = system?.position && typeof system.position === "object" ? system.position : system;
  const x = Number(source.x ?? source.position_x ?? source.pos_x);
  const y = Number(source.y ?? source.position_y ?? source.pos_y);
  if (Number.isFinite(x) && Number.isFinite(y)) return { x, y };
  if (Array.isArray(system?.position) && system.position.length >= 2) {
    const px = Number(system.position[0]);
    const py = Number(system.position[1]);
    if (Number.isFinite(px) && Number.isFinite(py)) return { x: px, y: py };
  }
  return null;
}

export function normalizeGalaxy(map) {
  const systems = Array.isArray(map?.systems) ? map.systems.filter((item) => item && typeof item === "object") : [];
  const rawEdges = Array.isArray(map?.edges) ? map.edges.filter((item) => item && typeof item === "object") : [];
  const positions = systems.map(numericPosition);
  const allPositioned = systems.length > 0 && positions.every(Boolean);
  const width = 760;
  const height = 520;
  const padding = 34;
  const rawMinX = allPositioned ? Math.min(...positions.map((point) => point.x)) : 0;
  const rawMaxX = allPositioned ? Math.max(...positions.map((point) => point.x)) : 1;
  const rawMinY = allPositioned ? Math.min(...positions.map((point) => point.y)) : 0;
  const rawMaxY = allPositioned ? Math.max(...positions.map((point) => point.y)) : 1;
  const spanX = Math.max(1, rawMaxX - rawMinX);
  const spanY = Math.max(1, rawMaxY - rawMinY);
  const positionScale = Math.min((width - padding * 2) / spanX, (height - padding * 2) / spanY);
  const nodes = systems.map((system, index) => {
    let x;
    let y;
    if (allPositioned) {
      x = width / 2 + (positions[index].x - (rawMinX + rawMaxX) / 2) * positionScale;
      y = height / 2 + (positions[index].y - (rawMinY + rawMaxY) / 2) * positionScale;
    } else {
      const angle = (index / Math.max(1, systems.length)) * Math.PI * 2 - Math.PI / 2;
      const radius = Math.min(width, height) * 0.39;
      x = width / 2 + Math.cos(angle) * radius;
      y = height / 2 + Math.sin(angle) * radius;
    }
    return {
      id: systemId(system),
      name: String(system.name || system.display_name || system.display_name_hint || system.name_key || system.id || system.system_id || ""),
      ownerId: String(system.owner_id ?? system.owner_country ?? system.owner ?? ""),
      ownerName: String(system.owner_name || ""),
      controlled: system.controlled === true || system.owned === true,
      enemyPower: Number.isFinite(Number(system.enemy_power)) ? Number(system.enemy_power) : null,
      enemyPowerUnknown: system.enemy_power_unknown === true,
      x,
      y,
      raw: system,
    };
  });
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const edges = [];
  for (const edge of rawEdges) {
    const from = endpointId(edge.from ?? edge.source ?? edge.a ?? edge.system_a ?? edge[0]);
    const to = endpointId(edge.to ?? edge.target ?? edge.b ?? edge.system_b ?? edge[1]);
    if (!from || !to || !byId.has(from) || !byId.has(to)) continue;
    edges.push({
      from,
      to,
      contested: edge.contested === true || edge.status === "contested" || edge.state === "blocked",
      raw: edge,
    });
  }
  return { width, height, nodes, byId, edges, usedFallbackLayout: systems.length > 0 && !allPositioned };
}

export function normalizeIds(values) {
  if (!Array.isArray(values)) return [];
  return values.map(endpointId).filter(Boolean);
}

export function galaxyCamera(galaxy, ids = []) {
  const points = ids.map((id) => galaxy.byId.get(String(id))).filter(Boolean);
  if (!points.length) return { x: 0, y: 0, width: galaxy.width, height: galaxy.height };
  const minX = Math.min(...points.map((point) => point.x));
  const maxX = Math.max(...points.map((point) => point.x));
  const minY = Math.min(...points.map((point) => point.y));
  const maxY = Math.max(...points.map((point) => point.y));
  const zoom = Math.min(6, galaxy.width / Math.max(1, (maxX - minX) * 1.8), galaxy.height / Math.max(1, (maxY - minY) * 1.8));
  const width = galaxy.width / Math.max(1, zoom);
  const height = galaxy.height / Math.max(1, zoom);
  return { x: (minX + maxX - width) / 2, y: (minY + maxY - height) / 2, width, height };
}

export function zoomGalaxyCamera(galaxy, camera, factor, anchor = null) {
  const zoom = Math.max(1, Math.min(10, galaxy.width / camera.width * factor));
  const width = galaxy.width / zoom;
  const height = galaxy.height / zoom;
  const pivot = anchor || { x: camera.x + camera.width / 2, y: camera.y + camera.height / 2 };
  return {
    x: pivot.x - (pivot.x - camera.x) * width / camera.width,
    y: pivot.y - (pivot.y - camera.y) * height / camera.height,
    width, height,
  };
}

// Labels are laid out in viewport units, so zooming reveals more detail without
// enlarging the type. Selected route nodes get the first collision-free slots.
export function galaxyLabels(galaxy, camera, priorityIds = [], reserved = []) {
  const scale = galaxy.width / camera.width;
  const priority = new Set(priorityIds.map(String));
  const visible = galaxy.nodes.filter((node) => node.x >= camera.x && node.x <= camera.x + camera.width && node.y >= camera.y && node.y <= camera.y + camera.height);
  const occupied = visible.map((node) => ({ x: (node.x - camera.x) * scale - 6, y: (node.y - camera.y) * scale - 6, width: 12, height: 12 }));
  occupied.push(...reserved.map((rect) => ({ x: (rect.x - camera.x) * scale, y: (rect.y - camera.y) * scale, width: rect.width * scale, height: rect.height * scale })));
  const intersects = (a, b) => a.x < b.x + b.width + 3 && a.x + a.width + 3 > b.x && a.y < b.y + b.height + 3 && a.y + a.height + 3 > b.y;
  const result = new Map();
  const ordered = [...visible].sort((a, b) => Number(priority.has(b.id)) - Number(priority.has(a.id)) || a.id.localeCompare(b.id));
  for (const node of ordered) {
    const fullName = node.name || node.id;
    const name = fullName.length > 24 ? fullName.slice(0, 23) + "…" : fullName;
    const width = [...name].reduce((sum, letter) => sum + (letter.charCodeAt(0) > 255 ? 9 : 5.3), 0);
    const px = (node.x - camera.x) * scale;
    const py = (node.y - camera.y) * scale;
    const offsets = [[10, -5], [-width / 2, -22], [-width / 2, 12], [-width - 10, -5], [12, -22], [12, 12]];
    const slot = offsets.map(([x, y]) => ({ x: px + x, y: py + y, width, height: 11 })).find((rect) => rect.x >= 4 && rect.y >= 4 && rect.x + rect.width < galaxy.width - 4 && rect.y + rect.height < galaxy.height - 4 && !occupied.some((other) => intersects(rect, other)));
    if (!slot) continue;
    occupied.push(slot);
    result.set(node.id, { text: name, x: camera.x + slot.x / scale, y: camera.y + (slot.y + 9) / scale, bounds: slot });
  }
  return result;
}

function finitePoint(point) {
  return point && Number.isFinite(Number(point.x)) && Number.isFinite(Number(point.y));
}

function offset(point) {
  return finitePoint(point) ? { x: Number(point.x), y: Number(point.y) } : { x: 0, y: 0 };
}

export function smoothRouteSegments(points, handles = [], tension = 1) {
  if (!Array.isArray(points) || points.length < 2 || !points.every(finitePoint)) return [];
  const normalized = points.map((point) => ({ x: Number(point.x), y: Number(point.y) }));
  const controls = normalized.map((_, index) => offset(handles[index]));
  const scale = Math.max(0, Math.min(1.5, Number(tension) || 1)) / 6;
  const segments = [];
  for (let index = 0; index < normalized.length - 1; index += 1) {
    const previous = normalized[Math.max(0, index - 1)];
    const start = normalized[index];
    const end = normalized[index + 1];
    const next = normalized[Math.min(normalized.length - 1, index + 2)];
    const startHandle = controls[index];
    const endHandle = controls[index + 1];
    segments.push({
      start,
      control1: {
        x: start.x + (end.x - previous.x) * scale + startHandle.x * 0.55,
        y: start.y + (end.y - previous.y) * scale + startHandle.y * 0.55,
      },
      control2: {
        x: end.x - (next.x - start.x) * scale + endHandle.x * 0.55,
        y: end.y - (next.y - start.y) * scale + endHandle.y * 0.55,
      },
      end,
    });
  }
  return segments.filter((segment) => [segment.start, segment.control1, segment.control2, segment.end].every(finitePoint));
}

export function smoothRoutePath(points, handles = [], tension = 1) {
  const segments = smoothRouteSegments(points, handles, tension);
  if (!segments.length) return "";
  let path = `M ${segments[0].start.x.toFixed(2)} ${segments[0].start.y.toFixed(2)}`;
  for (const segment of segments) {
    path += ` C ${segment.control1.x.toFixed(2)} ${segment.control1.y.toFixed(2)}`
      + ` ${segment.control2.x.toFixed(2)} ${segment.control2.y.toFixed(2)}`
      + ` ${segment.end.x.toFixed(2)} ${segment.end.y.toFixed(2)}`;
  }
  return path;
}

export function cubicPoint(segment, t) {
  const value = Math.max(0, Math.min(1, Number(t)));
  const inverse = 1 - value;
  return {
    x: inverse ** 3 * segment.start.x + 3 * inverse ** 2 * value * segment.control1.x + 3 * inverse * value ** 2 * segment.control2.x + value ** 3 * segment.end.x,
    y: inverse ** 3 * segment.start.y + 3 * inverse ** 2 * value * segment.control1.y + 3 * inverse * value ** 2 * segment.control2.y + value ** 3 * segment.end.y,
  };
}

export function cubicTangent(segment, t) {
  const value = Math.max(0, Math.min(1, Number(t)));
  const inverse = 1 - value;
  return {
    x: 3 * inverse ** 2 * (segment.control1.x - segment.start.x)
      + 6 * inverse * value * (segment.control2.x - segment.control1.x)
      + 3 * value ** 2 * (segment.end.x - segment.control2.x),
    y: 3 * inverse ** 2 * (segment.control1.y - segment.start.y)
      + 6 * inverse * value * (segment.control2.y - segment.control1.y)
      + 3 * value ** 2 * (segment.end.y - segment.control2.y),
  };
}

function normalizeVector(vector) {
  const length = Math.hypot(vector.x, vector.y);
  if (!Number.isFinite(length) || length < 1e-9) return { x: 0, y: 0 };
  return { x: vector.x / length, y: vector.y / length };
}

export function sampleSmoothRoute(points, handles = [], stepsPerSegment = 14) {
  const segments = smoothRouteSegments(points, handles);
  if (!segments.length) return [];
  const steps = Math.max(4, Math.min(36, Number(stepsPerSegment) || 14));
  const samples = [];
  segments.forEach((segment, segmentIndex) => {
    const start = segmentIndex === 0 ? 0 : 1;
    for (let index = start; index <= steps; index += 1) {
      const t = index / steps;
      const point = cubicPoint(segment, t);
      const tangent = normalizeVector(cubicTangent(segment, t));
      samples.push({ ...point, tangent });
    }
  });
  return samples.filter((point) => finitePoint(point));
}

export function smoothRouteRibbon(points, handles = [], width = 24, stepsPerSegment = 14) {
  const samples = sampleSmoothRoute(points, handles, stepsPerSegment);
  if (samples.length < 2) return "";
  const half = Math.max(2, Number(width) || 24) / 2;
  const left = samples.map((point) => ({ x: point.x - point.tangent.y * half, y: point.y + point.tangent.x * half }));
  const right = samples.map((point) => ({ x: point.x + point.tangent.y * half, y: point.y - point.tangent.x * half }));
  const format = (point) => `${point.x.toFixed(2)} ${point.y.toFixed(2)}`;
  return `M ${left.map(format).join(" L ")} L ${right.reverse().map(format).join(" L ")} Z`;
}

export function smoothRouteSpearhead(points, handles = [], width = 54, length = 30) {
  const samples = sampleSmoothRoute(points, handles, 20);
  if (samples.length < 2) return [];
  const tipSource = samples.at(-1);
  const tangent = tipSource.tangent;
  if (!tangent.x && !tangent.y) return [];
  const base = { x: tipSource.x - tangent.x * length * 0.28, y: tipSource.y - tangent.y * length * 0.28 };
  const normal = { x: -tangent.y, y: tangent.x };
  const half = Math.max(8, Number(width) || 54) / 2;
  return [
    { x: tipSource.x + tangent.x * length, y: tipSource.y + tangent.y * length },
    { x: base.x + normal.x * half, y: base.y + normal.y * half },
    { x: base.x - tangent.x * length * 0.16, y: base.y - tangent.y * length * 0.16 },
    { x: base.x - normal.x * half, y: base.y - normal.y * half },
  ];
}
