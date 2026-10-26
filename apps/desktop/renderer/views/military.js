import { asArray, emptyState, errorState, html, mount, percentage, prettyJson, statusClass, textValue } from "../lib/dom.js";
import {
  cubicPoint,
  cubicTangent,
  galaxyCamera,
  galaxyLabels,
  normalizeGalaxy,
  normalizeIds,
  smoothRoutePath,
  smoothRouteRibbon,
  smoothRouteSegments,
  smoothRouteSpearhead,
  zoomGalaxyCamera,
} from "../lib/galaxy-map.js";

const ARMY_COLORS = ["#b99a5b", "#738fa8", "#8a748f", "#a56b63", "#7e8e61", "#b59c7b"];

function armyColor(identifier) {
  const text = String(identifier || "army");
  let hash = 0;
  for (let index = 0; index < text.length; index += 1) hash = (hash * 31 + text.charCodeAt(index)) >>> 0;
  return ARMY_COLORS[hash % ARMY_COLORS.length];
}

function chevronMarkup(segments, color, unit) {
  return segments.map((segment, index) => {
    const point = cubicPoint(segment, index === segments.length - 1 ? 0.7 : 0.55);
    const tangent = cubicTangent(segment, index === segments.length - 1 ? 0.7 : 0.55);
    const length = Math.hypot(tangent.x, tangent.y) || 1;
    const tx = tangent.x / length * unit;
    const ty = tangent.y / length * unit;
    const nx = -ty;
    const ny = tx;
    const tip = { x: point.x + tx * 7, y: point.y + ty * 7 };
    const back1 = { x: point.x - tx * 5 + nx * 6, y: point.y - ty * 5 + ny * 6 };
    const back2 = { x: point.x - tx * 5 - nx * 6, y: point.y - ty * 5 - ny * 6 };
    return html`<path class="operation-chevron" d="M ${back1.x.toFixed(2)} ${back1.y.toFixed(2)} L ${tip.x.toFixed(2)} ${tip.y.toFixed(2)} L ${back2.x.toFixed(2)} ${back2.y.toFixed(2)}" stroke="${color}"></path>`;
  });
}

function groupId(group) {
  return String(group?.group_id ?? group?.id ?? "");
}

function groupRoleLabel(role) {
  return String(role || "").toUpperCase() === "FOLLOW_ON" ? "后续梯队" : "主攻";
}

function operationId(operation) {
  return String(operation?.operation_id ?? operation?.id ?? "");
}

function operationPlan(operation) {
  return operation?.plan && typeof operation.plan === "object" ? operation.plan : operation;
}

function operationRoute(operation) {
  const plan = operationPlan(operation);
  return normalizeIds(plan?.trunk ?? plan?.attack_line ?? operation?.trunk ?? operation?.route ?? operation?.target_system_ids ?? operation?.system_ids);
}

function operationFlanks(operation) {
  const plan = operationPlan(operation);
  const flanks = operation?.flanks && typeof operation.flanks === "object" ? operation.flanks : {};
  const tasks = Array.isArray(plan?.tasks) ? plan.tasks : Array.isArray(operation?.tasks) ? operation.tasks : [];
  const taskFlanks = tasks
    .filter((task) => String(task?.role || "").toUpperCase() === "FLANK").map((task) => task.system_id)
    .filter((id) => id !== undefined && id !== null);
  const formalTargets = Array.isArray(plan?.formal_targets) ? plan.formal_targets : [];
  const endpoint = operationRoute(operation).at(-1);
  const formalFlanks = formalTargets.filter((id) => String(id) !== String(endpoint));
  const leftSides = normalizeIds(flanks.left ?? plan?.left_flank_system_ids ?? operation?.left_flank_system_ids ?? operation?.left_flank ?? operation?.left_flanks);
  const rightSides = normalizeIds(flanks.right ?? plan?.right_flank_system_ids ?? operation?.right_flank_system_ids ?? operation?.right_flank ?? operation?.right_flanks);
  const sideMetadataKnown = leftSides.length > 0 || rightSides.length > 0;
  const unionFlanks = normalizeIds(plan?.flank_system_ids ?? operation?.flank_system_ids ?? (taskFlanks.length ? taskFlanks : formalFlanks));
  return {
    left: sideMetadataKnown ? leftSides : unionFlanks,
    right: sideMetadataKnown ? rightSides : [],
  };
}

function operationGroups(operation) {
  const plan = operationPlan(operation);
  const specs = Array.isArray(plan?.groups) ? plan.groups : [];
  const runtime = operation?.groups && typeof operation.groups === "object" && !Array.isArray(operation.groups)
    ? Object.values(operation.groups)
    : Array.isArray(operation?.groups) ? operation.groups : [];
  const merged = new Map();
  for (const group of specs) merged.set(groupId(group), { ...group });
  for (const group of runtime) {
    merged.set(groupId(group), { ...(merged.get(groupId(group)) || {}), ...group });
  }
  return [...merged.values()].filter((group) => groupId(group));
}

function operationProgress(operation) {
  const progress = operation?.progress && typeof operation.progress === "object" ? operation.progress : {};
  const plan = operationPlan(operation);
  const tasks = Array.isArray(plan?.tasks) ? plan.tasks : [];
  if (progress.operation_done === true) return 1;
  if (Array.isArray(progress.completed_tasks) && tasks.length) return Math.min(1, progress.completed_tasks.length / tasks.length);
  if (!tasks.length) return percentage(operation?.progress);
  const done = tasks.filter((task) => ["verified", "completed", "complete"].includes(String(task.state || task.status || "").toLowerCase())).length;
  return done / tasks.length;
}

function routeMarkup(galaxy, draft, camera) {
  if (!galaxy.nodes.length) return html`<div class="empty-state" style="position:absolute;inset:20px;background:rgba(2,8,11,.82)"><strong>尚未读取到银河地图</strong><p>当前会话没有可见恒星系与航道。此视图不会生成模拟星图。</p></div>`;
  const points = (ids) => ids.map((id) => galaxy.byId.get(String(id))).filter(Boolean);
  const unit = camera.width / galaxy.width;
  const axis = points(draft.axis);
  const left = points(draft.left);
  const right = points(draft.right);
  const color = armyColor(draft.groupId);
  const leftMarker = "army-arrow-left";
  const rightMarker = "army-arrow-right";
  const segments = smoothRouteSegments(axis, draft.handles || []);
  const ribbonPath = smoothRouteRibbon(axis, draft.handles || [], 24 * unit);
  const spearhead = smoothRouteSpearhead(axis, draft.handles || [], 54 * unit, 32 * unit);
  const spearheadPath = spearhead.length ? `M ${spearhead.map((point) => `${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(" L ")} Z` : "";
  const flankPath = (targets) => {
    if (!targets.length) return "";
    const origin = [...axis].sort((a, b) => Math.hypot(a.x - targets[0].x, a.y - targets[0].y) - Math.hypot(b.x - targets[0].x, b.y - targets[0].y))[0];
    return smoothRoutePath(origin ? [origin, ...targets] : targets);
  };
  const leftPath = flankPath(left);
  const rightPath = flankPath(right);
  const actualPath = axis.length > 1 ? axis.map((node, index) => `${index ? "L" : "M"} ${node.x.toFixed(1)} ${node.y.toFixed(1)}`).join(" ") : "";
  const terminal = axis.at(-1);
  const previous = axis.at(-2);
  let objective = null;
  if (terminal && previous) {
    const dx = terminal.x - previous.x;
    const dy = terminal.y - previous.y;
    const length = Math.hypot(dx, dy) || 1;
    const tx = dx / length * unit;
    const ty = dy / length * unit;
    const nx = -ty;
    const ny = tx;
    const center = { x: terminal.x + tx * 36, y: terminal.y + ty * 36 };
    const start = { x: center.x + nx * 25, y: center.y + ny * 25 };
    const end = { x: center.x - nx * 25, y: center.y - ny * 25 };
    const control = { x: center.x + tx * 7, y: center.y + ty * 7 };
    objective = {
      start,
      end,
      control,
      hatches: [-18, -9, 0, 9, 18].map((offset) => {
        const point = { x: center.x + nx * offset, y: center.y + ny * offset };
        return {
          a: { x: point.x - tx * 6, y: point.y - ty * 6 },
          b: { x: point.x + tx * 4, y: point.y + ty * 4 },
        };
      }),
    };
  }
  const frontPoints = objective ? [objective.start, objective.end, objective.control, ...objective.hatches.flatMap((hatch) => [hatch.a, hatch.b])] : [];
  const reserved = frontPoints.length ? [{
    x: Math.min(...frontPoints.map((point) => point.x)) - 3 * unit,
    y: Math.min(...frontPoints.map((point) => point.y)) - 3 * unit,
    width: Math.max(...frontPoints.map((point) => point.x)) - Math.min(...frontPoints.map((point) => point.x)) + 6 * unit,
    height: Math.max(...frontPoints.map((point) => point.y)) - Math.min(...frontPoints.map((point) => point.y)) + 6 * unit,
  }] : [];
  const labels = galaxyLabels(galaxy, camera, [...draft.axis, ...draft.left, ...draft.right], reserved);
  return html`<svg class="galaxy-svg" viewBox="${camera.x} ${camera.y} ${camera.width} ${camera.height}" style="--map-unit:${unit}" role="img" aria-label="银河恒星系与超空间航道">
    <defs>
      <marker id="${leftMarker}" viewBox="0 0 14 12" refX="12" refY="6" markerWidth="7" markerHeight="7" orient="auto"><path d="M 1 1 L 13 6 L 1 11 L 4 6 Z" fill="#e36d6d"></path></marker>
      <marker id="${rightMarker}" viewBox="0 0 14 12" refX="12" refY="6" markerWidth="7" markerHeight="7" orient="auto"><path d="M 1 1 L 13 6 L 1 11 L 4 6 Z" fill="#79a9dc"></path></marker>
    </defs>
    <g class="galaxy-edges">${galaxy.edges.map((edge) => {
      const from = galaxy.byId.get(edge.from);
      const to = galaxy.byId.get(edge.to);
      return html`<line class="galaxy-edge ${edge.contested ? "contested" : ""}" x1="${from.x}" y1="${from.y}" x2="${to.x}" y2="${to.y}"></line>`;
    })}</g>
    ${actualPath ? html`<path class="actual-hop-route" d="${actualPath}"></path>` : ""}
    ${leftPath ? html`<g class="flank-operation"><path class="flank-sweep" d="${leftPath}" stroke="#e36d6d"></path><path class="flank-core" d="${leftPath}" stroke="#e36d6d" marker-end="url(#${leftMarker})"></path></g>` : ""}
    ${rightPath ? html`<g class="flank-operation"><path class="flank-sweep" d="${rightPath}" stroke="#79a9dc"></path><path class="flank-core" d="${rightPath}" stroke="#79a9dc" marker-end="url(#${rightMarker})"></path></g>` : ""}
    ${ribbonPath ? html`<g class="army-operation-arrow" data-army-arrow="${draft.groupId || "draft"}" style="color:${color}">
      <title>进攻线：拖动曲线控制点只改变显示弧度，不改变实际途经恒星系</title>
      <path class="operation-ribbon" d="${ribbonPath}" fill="${color}"></path>
      <path class="operation-spearhead" d="${spearheadPath}" fill="${color}"></path>
    </g>` : ""}
    ${chevronMarkup(segments, "#e7f2ed", unit)}
    ${objective ? html`<g class="operation-objective"><path class="objective-front" d="M ${objective.start.x.toFixed(2)} ${objective.start.y.toFixed(2)} Q ${objective.control.x.toFixed(2)} ${objective.control.y.toFixed(2)} ${objective.end.x.toFixed(2)} ${objective.end.y.toFixed(2)}"></path>${objective.hatches.map((hatch) => html`<line class="objective-hatch" x1="${hatch.a.x.toFixed(2)}" y1="${hatch.a.y.toFixed(2)}" x2="${hatch.b.x.toFixed(2)}" y2="${hatch.b.y.toFixed(2)}"></line>`)}</g>` : ""}
    <g class="galaxy-nodes">${galaxy.nodes.map((node) => {
      const selected = draft.axis.includes(node.id) || draft.left.includes(node.id) || draft.right.includes(node.id);
      const enemy = (node.enemyPower !== null && node.enemyPower > 0) || node.enemyPowerUnknown || (node.ownerId && node.ownerId !== String(draft.countryId));
      const neutral = !node.controlled && !node.ownerId && !enemy;
      const label = labels.get(node.id);
      return html`<g class="galaxy-node ${enemy ? "enemy" : neutral ? "neutral" : ""} ${selected ? "selected" : ""}" data-system-id="${node.id}" tabindex="0" role="button" aria-label="恒星系 ${node.name || node.id}"><title>${node.name || node.id} #${node.id} · ${node.controlled ? "controlled" : "observed"}${node.enemyPowerUnknown ? " · enemy power unknown" : node.enemyPower !== null ? ` · enemy power ${node.enemyPower}` : ""}</title><circle cx="${node.x}" cy="${node.y}" r="${(selected ? 5 : 3.2) * unit}"></circle>${label ? html`<text class="system-label" x="${label.x}" y="${label.y}">${label.text}</text>` : ""}<text class="hover-label" x="${node.x}" y="${node.y - 14 * unit}">${node.name || node.id} · #${node.id}</text></g>`;
    })}</g>
    <g class="curvature-handles">${axis.map((node, index) => {
      if (index === 0 || index === axis.length - 1) return "";
      const bend = draft.handles?.[index] || { x: 0, y: 0 };
      const handle = { x: node.x + Number(bend.x || 0), y: node.y + Number(bend.y || 0) };
      return html`<g class="curve-handle-group" data-curve-handle="${index}" tabindex="0" role="slider" aria-label="进攻线弧度控制点 ${index + 1}"><line class="curve-tether" x1="${node.x}" y1="${node.y}" x2="${handle.x}" y2="${handle.y}"></line><circle class="curve-handle" cx="${handle.x}" cy="${handle.y}" r="${6 * unit}" stroke="${color}"></circle><title>拖动或使用方向键调整进攻线弧度（实际航路不变）</title></g>`;
    })}</g>
  </svg>`;
}

function routeListMarkup(galaxy, values, mode) {
  if (!values.length) return html`<p class="hint">尚未添加。选择地图上的真实恒星系。</p>`;
  return html`<div class="route-list">${values.map((id, index) => html`<div class="route-item"><span class="route-index">${index + 1}</span><span>${galaxy.byId.get(id)?.name || id} <small class="mono">#${id}</small></span><span><button type="button" class="icon-button" data-route-move="up" data-mode="${mode}" data-index="${index}" title="上移">↑</button><button type="button" class="icon-button" data-route-remove="${mode}" data-index="${index}" title="移除">×</button></span></div>`)}</div>`;
}

function draftForOperation(group, operation, countryId) {
  const flanks = operationFlanks(operation);
  const plan = operationPlan(operation);
  const axis = operationRoute(operation);
  return {
    countryId,
    groupId: groupId(group),
    operationId: operationId(operation),
    name: operation?.name || "",
    units: group?.units ?? group?.unit_count ?? group?.strength ?? "",
    startId: String(operation?.deployment?.system_id ?? operation?.start_system_id ?? operationRoute(operation)[0] ?? group?.anchor_system_id ?? ""),
    axis,
    handles: axis.map(() => ({ x: 0, y: 0 })),
    left: flanks.left,
    right: flanks.right,
    requiredPower: plan?.required_power ?? plan?.tasks?.find?.((task) => String(task.role || "").toUpperCase() === "ASSAULT")?.required_power ?? 1,
  };
}

export async function showMilitary(container, context, isCurrent) {
  let empires = context.state.empires;
  if (!empires.length) {
    empires = asArray(await context.api.listEmpires(), ["empires"]);
    context.setEmpires(empires);
  }
  if (!isCurrent()) return;
  if (!empires.length) {
    mount(container, html`<div class="view-heading"><div><p class="eyebrow">MILITARY COMMAND</p><h2>银河作战</h2></div></div>${emptyState("没有可指挥的帝国", "先在“帝国与角色”建立真实国家映射。")}`);
    return;
  }
  const selected = context.selectedEmpire();
  const countryId = Number(selected?.country_id ?? selected?.id ?? empires[0].country_id ?? empires[0].id);
  let payload;
  try {
    payload = await context.api.getMilitary(countryId);
  } catch (error) {
    if (!isCurrent()) return;
    mount(container, html`<div class="view-heading"><div><p class="eyebrow">MILITARY COMMAND</p><h2>银河作战</h2></div></div>${errorState(error)}`);
    return;
  }
  if (!isCurrent()) return;
  const galaxy = normalizeGalaxy(payload?.map);
  const operations = asArray(payload, ["operations"]);
  const seenGroups = new Set();
  const groups = [
    ...asArray(payload, ["groups", "army_groups"]),
    ...operations.flatMap(operationGroups),
  ].filter((group) => {
    const id = groupId(group);
    if (!id || seenGroups.has(id)) return false;
    seenGroups.add(id);
    return true;
  });
  let selectedGroup = groups[0] || null;
  let selectedOperation = operations.find((operation) => operationGroups(operation).some((item) => groupId(item) === groupId(selectedGroup))) || operations[0] || null;
  if (!selectedGroup && selectedOperation) selectedGroup = operationGroups(selectedOperation)[0] || null;
  let draft = draftForOperation(selectedGroup, selectedOperation, countryId);
  if (selectedGroup && !draft.units) draft.units = selectedGroup.units ?? selectedGroup.unit_count ?? selectedGroup.strength ?? "";
  let mode = "axis";
  let sendLocked = false;
  let editorDirty = false;
  let camera = galaxyCamera(galaxy, [...draft.axis, ...draft.left, ...draft.right]);

  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">GALACTIC OPERATIONS</p><h2>银河作战与集团军群</h2><p>地图只渲染当前观察到的恒星系与航道。点击节点可编辑有序进攻线、侧翼与推进方向。</p></div><div class="view-actions"><span class="status-tag ${galaxy.nodes.length ? "good" : "warn"}">${galaxy.nodes.length} 个恒星系 · ${galaxy.edges.length} 条航道</span><span class="status-tag ${galaxy.usedFallbackLayout ? "warn" : ""}">${galaxy.usedFallbackLayout ? "坐标缺失：按连接关系布局" : "已提供坐标"}</span></div></div>
    <div class="military-layout">
      <section class="panel galaxy-panel">
        <div class="galaxy-toolbar"><div class="map-mode-group"><button type="button" class="map-mode active" data-map-mode="axis">进攻线</button><button type="button" class="map-mode" data-map-mode="left">左翼</button><button type="button" class="map-mode" data-map-mode="right">右翼</button><button type="button" id="clear-route" class="quiet-button">清空当前路线</button></div><span class="hint" id="map-click-hint">点击节点追加到进攻线</span></div>
        <div class="galaxy-camera-controls"><div class="button-row"><button type="button" id="map-fit-operation">聚焦战役</button><button type="button" id="map-fit-galaxy">全银河</button><button type="button" id="map-zoom-out" aria-label="缩小地图">−</button><output id="map-zoom">100%</output><button type="button" id="map-zoom-in" aria-label="放大地图">＋</button></div><span class="hint">滚轮缩放 · 拖动空白处平移 · 悬停查看名称</span></div>
        <div class="galaxy-map" id="galaxy-map">${routeMarkup(galaxy, draft, camera)}</div>
        <div class="map-legend"><span class="legend-line"><i id="legend-army-color"></i>当前集团军群</span><span class="legend-line left"><i></i>左侧翼</span><span class="legend-line right"><i></i>右侧翼</span><span>细点线：实际航路（争夺航道另以虚线标示）</span></div>
        <div class="route-editor" id="route-editor"></div>
      </section>
      <aside class="military-side">
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">ARMY GROUPS</p><h3>集团军群</h3></div><div class="button-row"><span class="status-tag">${groups.length}</span><button type="button" id="new-group" class="quiet-button">新建集团军群</button></div></div>
          <div class="list" id="group-list">${groups.length ? groups.map((group) => html`<button type="button" class="army-card ${groupId(group) === draft.groupId ? "active" : ""}" data-group-id="${groupId(group)}"><header><strong>${group.name || `集团军群 ${groupId(group)}`}</strong><span class="status-tag ${statusClass(group.operational_state || group.status || group.state)}">${groupRoleLabel(group.role)}</span></header><small>旗舰 ${textValue(group.flagship_fleet_id)} · 成员 ${Array.isArray(group.member_fleet_ids) ? group.member_fleet_ids.length : 0} · 集结点 ${textValue(group.anchor_system_id, "未指定")}</small></button>`) : emptyState("尚无集团军群", "规划器会根据可见舰队建立初始集团军群；之后可编辑旗舰、编队与集结点。")}</div>
        </section>
        <section class="panel" id="group-editor"></section>
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">OPERATIONS</p><h3>作战计划</h3></div><button type="button" id="new-operation" class="quiet-button">新操作</button></div>
          <div class="list">${operations.length ? operations.map((operation) => html`<button type="button" class="operation-card" data-operation-id="${operationId(operation)}" style="text-align:left"><strong>${operation.name || `作战 ${operationId(operation)}`}</strong><small>${textValue(operation.status || operation.state, "planned")} · ${operationRoute(operation).length} 个航点 · ${(operationPlan(operation)?.tasks || []).length} 项任务</small>${operationProgress(operation) !== null ? html`<div class="progress-track" style="margin-top:7px"><i style="width:${operationProgress(operation) * 100}%"></i></div>` : ""}</button>`) : emptyState("尚无作战操作", "绘制进攻线和侧翼后，保存第一条作战操作。")}</div>
        </section>
        <section class="panel"><p class="hint" id="military-live-state">任务进度每 3 秒更新</p><details class="details-block"><summary>打开视图时的军事观察快照</summary><pre>${prettyJson(payload)}</pre></details></section>
      </aside>
    </div>`);

  const map = document.getElementById("galaxy-map");
  const editor = document.getElementById("route-editor");
  const groupEditor = document.getElementById("group-editor");
  const groupList = document.getElementById("group-list");

  function updateSvg() {
    map.innerHTML = String(routeMarkup(galaxy, draft, camera));
    document.getElementById("map-zoom").textContent = `${Math.round(galaxy.width / camera.width * 100)}%`;
    document.getElementById("map-zoom-out").disabled = camera.width >= galaxy.width;
    document.getElementById("map-zoom-in").disabled = camera.width <= galaxy.width / 10;
    const legend = document.getElementById("legend-army-color");
    if (legend) legend.style.background = armyColor(draft.groupId);
  }
  function updateRouteEditor() {
    editor.innerHTML = String(html`
      <div class="panel-heading"><div><p class="kicker">ROUTE EDITOR</p><h3>${draft.operationId ? "编辑作战操作" : "新建作战操作"}</h3><p>节点顺序即推进路径；侧翼同样只能选择当前观察到的恒星系。</p></div><span class="status-tag ${draft.axis.length ? "good" : "warn"}">${draft.axis.length} 个航点</span></div>
      <div class="two-fields"><label>操作名称<input id="operation-name" value="${draft.name}" placeholder="作战操作名称"></label><label>推进方向<input value="沿进攻线推进（起点 → 终点）" disabled></label></div>
      <div class="three-fields"><label>起始系统<select id="operation-start" ${draft.operationId ? "disabled" : ""}><option value="">未指定</option>${galaxy.nodes.map((node) => html`<option value="${node.id}" ${draft.startId === node.id ? "selected" : ""}>${node.name || node.id}</option>`)}</select></label><label>所属集团军群<input value="${draft.groupId || "未指定"}" disabled></label><label>最低战力<input id="operation-required-power" type="number" min="0.000001" step="0.1" value="${draft.requiredPower}"></label></div>
      <div class="grid-3"><div><strong class="kicker">AXIS</strong>${routeListMarkup(galaxy, draft.axis, "axis")}</div><div><strong class="kicker" style="color:var(--red)">LEFT FLANK</strong>${routeListMarkup(galaxy, draft.left, "left")}</div><div><strong class="kicker" style="color:var(--blue)">RIGHT FLANK</strong>${routeListMarkup(galaxy, draft.right, "right")}</div></div>
      <p class="hint">地图上的细虚线是实际航道；拖动曲线控制点只改变显示弧度，不改变途经恒星系。左右侧翼会分别保存。</p>
      <div class="button-row" style="margin-top:10px"><button type="button" class="primary" id="save-operation" ${!draft.axis.length || draft.axis.length < 2 ? "disabled" : ""}>${draft.operationId ? "保存操作" : "部署操作"}</button><button type="button" id="release-operation" ${!draft.operationId ? "disabled" : ""}>释放任务</button><button type="button" id="release-control" ${!draft.groupId ? "disabled" : ""}>释放控制</button><span class="hint" id="operation-save-state"></span></div>
      <div class="notice ${draft.axis.length >= 2 ? "" : "error"}">${draft.axis.length >= 2 ? "路线会按当前航道验证；提交后仍需等待执行与战果证据。" : "至少选择两个按当前航道相连的真实恒星系作为进攻线。"}</div>
    `);
    bindEditor();
  }
  function updateGroupEditor() {
    const group = groups.find((item) => groupId(item) === draft.groupId) || null;
    groupEditor.innerHTML = String(group ? html`
      <div class="panel-heading"><div><p class="kicker">FORMATION EDITOR</p><h3>${group.name || `集团军群 ${groupId(group)}`}</h3><p>编辑旗舰、成员、编队与集结点；应用后随“保存操作”一起提交。</p></div><span class="status-tag ${statusClass(group.operational_state)}">${textValue(group.operational_state, "configured")}</span></div>
      <form id="group-edit-form">
        <div class="two-fields"><label>集团军群 ID<input value="${groupId(group)}" disabled></label><label>职责<input value="${groupRoleLabel(group.role)}" disabled></label></div>
        <div class="two-fields"><label>旗舰舰队 ID<input id="edit-group-flagship" type="number" min="1" value="${textValue(group.flagship_fleet_id, "")}" required></label><label>成员舰队 IDs<input id="edit-group-members" value="${Array.isArray(group.member_fleet_ids) ? group.member_fleet_ids.join(", ") : ""}" placeholder="12, 13"></label></div>
        <div class="two-fields"><label>编队层级<select id="edit-group-formation"><option value="2" ${Number(group.formation_level) === 2 ? "selected" : ""}>2 · 标准</option><option value="1" ${Number(group.formation_level) === 1 ? "selected" : ""}>1 · 紧密</option></select></label><label>集结点<select id="edit-group-anchor">${galaxy.nodes.map((node) => html`<option value="${node.id}" ${String(node.id) === String(group.anchor_system_id) ? "selected" : ""}>${node.name || node.id}</option>`)}</select></label></div>
        <label class="check-line"><input id="edit-group-emergency" type="checkbox" ${group.allow_emergency_reserve === true ? "checked" : ""}>允许紧急预备队</label>
        <div class="button-row"><button type="button" id="apply-group-edit" class="primary">应用集团军群修改</button><span id="group-edit-state" class="hint">尚未修改</span></div>
        ${group.anchor_target_system_id ? html`<div class="notice">当前集结点正在移动到系统 ${group.anchor_target_system_id}。</div>` : ""}
        ${Array.isArray(group.warnings) && group.warnings.length ? html`<div class="notice error"><strong>编队警告</strong><ul>${group.warnings.map((warning) => html`<li>${warning}</li>`)}</ul></div>` : ""}
        ${group.controls && Object.keys(group.controls).length ? html`<details class="details-block"><summary>舰队控制与交还状态</summary><pre>${prettyJson(group.controls)}</pre></details>` : ""}
      </form>
      <p class="hint">若需更换集团军群职责，请新建集团军群并重新分配任务。</p>
    ` : html`
      <div class="panel-heading"><div><p class="kicker">FORMATION EDITOR</p><h3>新建集团军群</h3></div></div>
      <form id="new-group-form">
        <div class="two-fields"><label>集团军群 ID<input id="new-group-id" required maxlength="80" placeholder="group-1"></label><label>职责<select id="new-group-role"><option value="ASSAULT">主攻</option><option value="FOLLOW_ON">后续梯队</option></select></label></div>
        <div class="two-fields"><label>旗舰舰队 ID<input id="new-group-flagship" type="number" min="1" required></label><label>成员舰队 IDs<input id="new-group-members" placeholder="12, 13, 14"></label></div>
        <div class="two-fields"><label>编队层级<select id="new-group-formation"><option value="2">2 · 标准</option><option value="1">1 · 紧密</option></select></label><label>集结点<select id="new-group-system">${galaxy.nodes.map((node) => html`<option value="${node.id}">${node.name || node.id}</option>`)}</select></label></div>
        <label class="check-line"><input id="new-group-emergency" type="checkbox">允许紧急预备队</label>
        <div class="button-row"><button type="submit" class="primary" id="create-group-submit">保存集团军群</button><span id="group-save-state" class="hint">${selectedOperation ? `将加入 ${operationId(selectedOperation)}` : "将保存为未执行草稿"}</span></div>
      </form>
      <p class="hint">舰队与集结点必须来自当前观察；同一整支舰队不能同时属于两个集团军群。</p>
    `);
    if (!group) {
      document.getElementById("new-group-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (sendLocked) return;
        sendLocked = true;
        const button = document.getElementById("create-group-submit");
        const stateNode = document.getElementById("group-save-state");
        button.disabled = true;
        stateNode.textContent = "提交中…";
        try {
          await context.api.updateMilitary(countryId, {
            operation: "create_group",
            operation_id: selectedOperation ? operationId(selectedOperation) : undefined,
            group_id: document.getElementById("new-group-id").value.trim(),
            role: document.getElementById("new-group-role").value,
            flagship_fleet_id: Number(document.getElementById("new-group-flagship").value),
            member_fleet_ids: document.getElementById("new-group-members").value.split(",").map((value) => value.trim()).filter(Boolean).map(Number),
            formation_level: Number(document.getElementById("new-group-formation").value),
            anchor_system_id: Number(document.getElementById("new-group-system").value),
            allow_emergency_reserve: document.getElementById("new-group-emergency").checked,
          });
          context.toast(selectedOperation ? "集团军群已加入作战" : "集团军群草稿已保存");
          await showMilitary(container, context, isCurrent);
        } catch (error) {
          stateNode.textContent = `提交失败：${error.message}`;
          button.disabled = false;
          sendLocked = false;
        }
      });
      return;
    }
    document.getElementById("apply-group-edit")?.addEventListener("click", () => {
      const flagship = Number(document.getElementById("edit-group-flagship").value);
      const members = document.getElementById("edit-group-members").value.split(",").map((value) => value.trim()).filter(Boolean).map(Number);
      const anchor = Number(document.getElementById("edit-group-anchor").value);
      const stateNode = document.getElementById("group-edit-state");
      if (!Number.isSafeInteger(flagship) || flagship < 1) {
        stateNode.textContent = "旗舰舰队 ID 必须是正整数。";
        return;
      }
      if (members.some((value) => !Number.isSafeInteger(value) || value < 1)) {
        stateNode.textContent = "成员舰队 ID 必须是逗号分隔的正整数。";
        return;
      }
      if (members.includes(flagship)) {
        stateNode.textContent = "旗舰不能同时出现在成员列表中。";
        return;
      }
      if (!Number.isSafeInteger(anchor) || anchor < 0) {
        stateNode.textContent = "请选择观察到的集结点系统。";
        return;
      }
      group.flagship_fleet_id = flagship;
      group.member_fleet_ids = members;
      group.formation_level = Number(document.getElementById("edit-group-formation").value);
      group.anchor_system_id = anchor;
      group.allow_emergency_reserve = document.getElementById("edit-group-emergency").checked;
      selectedGroup = group;
      draft.groupId = groupId(group);
      stateNode.textContent = "修改已暂存；点击“保存操作”提交。";
    });
  }
  function addNode(id) {
    const target = mode === "axis" ? draft.axis : mode === "left" ? draft.left : draft.right;
    if (!target.includes(id)) {
      target.push(id);
      if (mode === "axis") draft.handles.push({ x: 0, y: 0 });
    }
    editorDirty = true;
    updateSvg();
    updateRouteEditor();
  }
  function bindEditor() {
    document.getElementById("operation-name")?.addEventListener("input", (event) => { draft.name = event.target.value; editorDirty = true; });
    document.getElementById("operation-start")?.addEventListener("change", (event) => { draft.startId = event.target.value; editorDirty = true; });
    document.getElementById("operation-required-power")?.addEventListener("input", (event) => { draft.requiredPower = event.target.value; editorDirty = true; });
    editor.querySelectorAll("[data-route-remove]").forEach((button) => button.addEventListener("click", () => {
      const target = draft[button.dataset.routeRemove];
      const index = Number(button.dataset.index);
      target.splice(index, 1);
      if (button.dataset.routeRemove === "axis") draft.handles.splice(index, 1);
      editorDirty = true;
      updateSvg();
      updateRouteEditor();
    }));
    editor.querySelectorAll("[data-route-move]").forEach((button) => button.addEventListener("click", () => {
      const target = draft[button.dataset.mode];
      const index = Number(button.dataset.index);
      if (index <= 0) return;
      [target[index - 1], target[index]] = [target[index], target[index - 1]];
      if (button.dataset.mode === "axis") [draft.handles[index - 1], draft.handles[index]] = [draft.handles[index], draft.handles[index - 1]];
      editorDirty = true;
      updateSvg();
      updateRouteEditor();
    }));
    document.getElementById("save-operation")?.addEventListener("click", async () => {
      if (sendLocked || draft.axis.length < 2) return;
      sendLocked = true;
      const button = document.getElementById("save-operation");
      const stateNode = document.getElementById("operation-save-state");
      button.disabled = true;
      button.textContent = "提交中…";
      stateNode.textContent = "正在提交…";
      const axis = draft.axis.map(Number);
      const generatedId = `operation-${globalThis.crypto?.randomUUID?.() || Date.now()}`;
      const body = {
        operation: draft.operationId ? "edit_operation" : "create_operation",
        operation_id: draft.operationId || generatedId,
        attack_line: axis,
        flank_system_ids: [...draft.left, ...draft.right].map(Number).filter((value, index, list) => list.indexOf(value) === index),
        left_flank_system_ids: draft.left.map(Number),
        right_flank_system_ids: draft.right.map(Number),
      };
      if (draft.operationId) {
        body.name = draft.name || undefined;
        body.endpoint = axis[axis.length - 1];
        body.required_power = Number(draft.requiredPower) || 1;
        body.group_updates = groups.map((group) => ({
          group_id: groupId(group),
          role: group.role,
          flagship_fleet_id: Number(group.flagship_fleet_id),
          member_fleet_ids: (group.member_fleet_ids || []).map(Number),
          formation_level: Number(group.formation_level),
          anchor_system_id: Number(group.anchor_system_id),
          allow_emergency_reserve: group.allow_emergency_reserve === true,
        }));
      } else {
        body.name = draft.name || `Operation ${new Date().toISOString().slice(0, 10)}`;
        body.start_system_id = Number(draft.startId || axis[0]);
        body.endpoint_system_id = axis[axis.length - 1];
        body.required_power = Number(draft.requiredPower) || 1;
      }
      try {
        await context.api.updateMilitary(countryId, body);
        context.toast(draft.operationId ? "作战操作已提交" : "作战操作已部署");
        await showMilitary(container, context, isCurrent);
      } catch (error) {
        stateNode.textContent = `提交失败：${error.message}`;
        button.disabled = false;
        button.textContent = draft.operationId ? "保存操作" : "部署操作";
        sendLocked = false;
      }
    });
    document.getElementById("release-operation")?.addEventListener("click", async (event) => {
      if (sendLocked || !draft.operationId) return;
      sendLocked = true;
      event.currentTarget.disabled = true;
      try {
        await context.api.updateMilitary(countryId, { operation: "release_task", operation_id: draft.operationId, group_id: draft.groupId });
        context.toast("任务释放请求已提交");
        await showMilitary(container, context, isCurrent);
      } catch (error) {
        context.toast(`释放失败：${error.message}`, true);
        sendLocked = false;
      }
    });
    document.getElementById("release-control")?.addEventListener("click", async (event) => {
      if (sendLocked || !draft.groupId) return;
      sendLocked = true;
      event.currentTarget.disabled = true;
      try {
        await context.api.updateMilitary(countryId, { operation: "release_control", operation_id: draft.operationId, group_id: draft.groupId });
        context.toast("控制释放请求已提交");
        await showMilitary(container, context, isCurrent);
      } catch (error) {
        context.toast(`释放失败：${error.message}`, true);
        sendLocked = false;
      }
    });
  }

  map.addEventListener("click", (event) => {
    if (suppressClick) { suppressClick = false; return; }
    const node = event.target.closest?.("[data-system-id]");
    if (node) addNode(node.dataset.systemId);
  });
  map.addEventListener("keydown", (event) => {
    const handle = event.target.closest?.("[data-curve-handle]");
    if (handle) {
      const index = Number(handle.dataset.curveHandle);
      const amount = (event.shiftKey ? 18 : 7) * camera.width / galaxy.width;
      const bend = draft.handles[index] || { x: 0, y: 0 };
      if (event.key === "ArrowLeft" || event.key === "ArrowRight" || event.key === "ArrowUp" || event.key === "ArrowDown") {
        if (event.key === "ArrowLeft") bend.x -= amount;
        if (event.key === "ArrowRight") bend.x += amount;
        if (event.key === "ArrowUp") bend.y -= amount;
        if (event.key === "ArrowDown") bend.y += amount;
        draft.handles[index] = bend;
        updateSvg();
        map.querySelector(`[data-curve-handle="${index}"]`)?.focus();
        event.preventDefault();
        return;
      }
    }
    if (event.key !== "Enter" && event.key !== " ") return;
    const node = event.target.closest?.("[data-system-id]");
    if (node) { event.preventDefault(); addNode(node.dataset.systemId); }
  });
  let draggedCurveHandle = null;
  let pan = null;
  let suppressClick = false;
  function mapPoint(event) {
    const svg = map.querySelector("svg");
    const matrix = svg?.getScreenCTM();
    if (!matrix) return null;
    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    return point.matrixTransform(matrix.inverse());
  }
  document.getElementById("map-fit-operation").addEventListener("click", () => {
    camera = galaxyCamera(galaxy, [...draft.axis, ...draft.left, ...draft.right]); updateSvg();
  });
  document.getElementById("map-fit-galaxy").addEventListener("click", () => {
    camera = galaxyCamera(galaxy); updateSvg();
  });
  for (const [id, factor] of [["map-zoom-in", 1.3], ["map-zoom-out", 1 / 1.3]]) {
    document.getElementById(id).addEventListener("click", () => { camera = zoomGalaxyCamera(galaxy, camera, factor); updateSvg(); });
  }
  map.addEventListener("wheel", (event) => {
    event.preventDefault();
    camera = zoomGalaxyCamera(galaxy, camera, Math.exp(-event.deltaY * 0.0015), mapPoint(event));
    updateSvg();
  }, { passive: false });
  map.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    suppressClick = false;
    const handle = event.target.closest?.("[data-curve-handle]");
    if (!handle) {
      if (event.target.closest?.("[data-system-id]")) return;
      const matrix = map.querySelector("svg")?.getScreenCTM();
      if (!matrix) return;
      pan = { clientX: event.clientX, clientY: event.clientY, camera: { ...camera }, scale: matrix.a };
      map.setPointerCapture(event.pointerId);
      map.classList.add("panning");
      event.preventDefault();
      return;
    }
    draggedCurveHandle = Number(handle.dataset.curveHandle);
    map.setPointerCapture(event.pointerId);
    map.classList.add("dragging-curve");
    event.preventDefault();
    event.stopPropagation();
  });
  map.addEventListener("pointermove", (event) => {
    if (pan) {
      const dx = (event.clientX - pan.clientX) / pan.scale;
      const dy = (event.clientY - pan.clientY) / pan.scale;
      if (Math.hypot(event.clientX - pan.clientX, event.clientY - pan.clientY) > 3) suppressClick = true;
      camera = { ...pan.camera, x: pan.camera.x - dx, y: pan.camera.y - dy };
      updateSvg();
      return;
    }
    if (draggedCurveHandle === null) return;
    const anchor = galaxy.byId.get(String(draft.axis[draggedCurveHandle]));
    const local = mapPoint(event);
    if (!anchor || !local) return;
    let dx = local.x - anchor.x;
    let dy = local.y - anchor.y;
    const magnitude = Math.hypot(dx, dy);
    if (magnitude > 120) {
      dx = dx / magnitude * 120;
      dy = dy / magnitude * 120;
    }
    draft.handles[draggedCurveHandle] = { x: dx, y: dy };
    updateSvg();
  });
  const finishCurveDrag = (event) => {
    if (draggedCurveHandle === null && !pan) return;
    if (draggedCurveHandle !== null) suppressClick = true;
    draggedCurveHandle = null;
    pan = null;
    map.classList.remove("dragging-curve", "panning");
    try { map.releasePointerCapture(event.pointerId); } catch { /* already released */ }
  };
  map.addEventListener("pointerup", finishCurveDrag);
  map.addEventListener("pointercancel", finishCurveDrag);
  document.querySelectorAll("[data-map-mode]").forEach((button) => button.addEventListener("click", () => {
    mode = button.dataset.mapMode;
    document.querySelectorAll("[data-map-mode]").forEach((item) => item.classList.toggle("active", item === button));
    document.getElementById("map-click-hint").textContent = mode === "axis" ? "点击节点追加到进攻线" : mode === "left" ? "点击节点追加到左侧翼" : "点击节点追加到右侧翼";
  }));
  document.getElementById("clear-route")?.addEventListener("click", () => {
    draft[mode] = [];
    if (mode === "axis") draft.handles = [];
    editorDirty = true;
    updateSvg();
    updateRouteEditor();
  });
  document.querySelectorAll("[data-group-id]").forEach((button) => button.addEventListener("click", () => {
    selectedGroup = groups.find((item) => groupId(item) === button.dataset.groupId) || null;
    selectedOperation = operations.find((operation) => operationGroups(operation).some((group) => groupId(group) === button.dataset.groupId)) || selectedOperation;
    draft = draftForOperation(selectedGroup, selectedOperation, countryId);
    camera = galaxyCamera(galaxy, [...draft.axis, ...draft.left, ...draft.right]);
    if (selectedGroup && !draft.units) draft.units = selectedGroup.units ?? selectedGroup.unit_count ?? selectedGroup.strength ?? "";
    groupList.querySelectorAll("[data-group-id]").forEach((item) => item.classList.toggle("active", item === button));
    updateSvg();
    updateGroupEditor();
    updateRouteEditor();
  }));
  document.querySelectorAll("[data-operation-id]").forEach((button) => button.addEventListener("click", () => {
    selectedOperation = operations.find((operation) => operationId(operation) === button.dataset.operationId) || null;
    selectedGroup = operationGroups(selectedOperation)[0] || null;
    draft = draftForOperation(selectedGroup, selectedOperation, countryId);
    camera = galaxyCamera(galaxy, [...draft.axis, ...draft.left, ...draft.right]);
    updateSvg();
    updateGroupEditor();
    updateRouteEditor();
  }));
  document.getElementById("new-group")?.addEventListener("click", () => {
    selectedGroup = null;
    draft.groupId = "";
    updateGroupEditor();
    updateRouteEditor();
  });
  document.getElementById("new-operation")?.addEventListener("click", () => {
    selectedOperation = null;
    selectedGroup = null;
    draft = draftForOperation(null, null, countryId);
    camera = galaxyCamera(galaxy);
    updateSvg();
    updateRouteEditor();
  });
  updateSvg();
  updateGroupEditor();
  updateRouteEditor();
  let refreshingProgress = false;
  const progressTimer = setInterval(async () => {
    const active = () => isCurrent() && document.getElementById("galaxy-map") === map;
    if (!active()) { clearInterval(progressTimer); return; }
    if (refreshingProgress || sendLocked) return;
    refreshingProgress = true;
    try {
      const latest = await context.api.getMilitary(countryId);
      if (!active()) return;
      const byId = new Map(asArray(latest, ["operations"]).map((operation) => [operationId(operation), operation]));
      container.querySelectorAll(".operation-card[data-operation-id]").forEach((card) => {
        const operation = byId.get(card.dataset.operationId);
        if (!operation) return;
        card.querySelector("small").textContent = `${textValue(operation.status || operation.state, "planned")} · ${operationRoute(operation).length} 个航点 · ${(operationPlan(operation)?.tasks || []).length} 项任务`;
        const progress = operationProgress(operation);
        const bar = card.querySelector(".progress-track i");
        if (bar && progress !== null) bar.style.width = `${progress * 100}%`;
      });
      document.getElementById("military-live-state").textContent = `任务进度已更新 · ${new Date().toLocaleTimeString()}${editorDirty ? " · 保留当前编辑" : ""}`;
    } catch {
      if (active()) document.getElementById("military-live-state").textContent = "进度更新暂不可用，正在重试";
    } finally { refreshingProgress = false; }
  }, 3000);
}
