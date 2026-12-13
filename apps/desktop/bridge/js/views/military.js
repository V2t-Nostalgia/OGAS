// Military theatre: order of battle · theatre map · inspector & planner.
// Truth ladder: planned → accepted → arrived → controlled
// ("accepted is not arrived; arrival is not control; control is not victory").
// Planning (groups, operations) is an OGAS-internal record; fleet commands only
// move ships with a live native session — otherwise they stay DESIRED/RESERVED.

import { h, mount } from '../core/dom.js';
import { fmtNumber, fmtAgo, humanize } from '../core/format.js';
import {
  createOperationDraft, setStart, setEndpoint, addWaypoint, removeWaypoint, toggleFlank, setWeight, validateOperationDraft,
  toCreateOperationPayload, hasEditChanges, newGroupId, buildCreateGroup, buildRelease, fleetsInUse, operationLadder, trunkStatus,
  arrowGeometry, flankCandidates, editDraft, editPayload, operationSystems, fleetAssignments, draftFormalTargets, statusLamp,
  commandTier, executionReadiness, recomputeAttackLine, combatGroupEligibility, operationViewState,
} from '../logic/military.js';
import { consoleEl, lamp, tierChip, stateBox, errorState, staleNote, tabs, gateNote, actionButton, field, check, seg, defList, provenance, jsonBlock } from './ui.js';
import { splitForces } from '../logic/galaxy.js';
import { createGalaxyMap, surveyLabel } from './galaxymap.js';
import { icon } from './icons.js';
import { isReadOnlyPlanning } from '../logic/launch.js';

const LADDER = ['planned', 'accepted', 'arrived', 'controlled'];

export function createMilitaryPage(ctx) {
  const { t, store } = ctx;
  const countryId = ctx.identity.country_id;
  let leftTab = 'operations';
  let mode = { kind: 'theatre' };      // theatre | operation | group | system | plan | group-new
  let draft = null;                    // operation draft while planning/editing
  let pick = null;                     // start | endpoint | waypoint | left | right | flank | anchor
  let groupForm = null;
  let fleetSystem = null;
  let orderSig = null;
  let inspectorSig = null;
  let plannerInputRefresh = null;
  let ladderLocale = null;
  let completionTimer = null;
  const pendingForms = new Set();
  const releaseReasons = new Map();

  const order = consoleEl({ title: t('mil.order'), cls: 'mil-order' });
  const map = createGalaxyMap(ctx, { onSelect: onMapSelect, onPick: onMapPick, overlay: drawOverlay, ariaLabel: t('mil.map_aria') });
  const pickBar = h('div', { class: 'mil-pickbar', hidden: true, role: 'status' });
  const ladderEl = h('div', { class: 'mil-ladder' });
  const theatre = consoleEl({ title: t('mil.theatre'), cls: 'mil-theatre flush open', body: h('div', { class: 'mil-stage' }, map.el, pickBar, ladderEl) });
  theatre.bodyEl.style.display = 'flex';
  const inspector = consoleEl({ title: t('mil.inspector'), cls: 'mil-inspector' });
  const grid = h('div', { class: 'mil-grid' }, order, theatre, inspector);
  const el = h('div', { class: 'page', id: 'page-military' }, grid);
  ctx.maps = { ...(ctx.maps || {}), military: map };

  // ---------------------------------------------------------------- data access
  const status = () => store.get('military').data;
  const ops = () => ((status() || {}).operations) || [];
  const groups = () => ((status() || {}).groups) || [];
  const linkState = () => (store.get('link') || {}).state;
  const recordGate = () => ctx.can(isReadOnlyPlanning(store.get('status')?.data) ? 'live' : 'platform');
  function ownFleets() {
    const observed = status();
    const overview = store.get('overview').data;
    const mapObservation = ctx.galaxy.meta;
    if (Array.isArray(observed?.fleets)) {
      const snapshot = observed.observed_snapshot_id;
      const saved = observed.runtime_observation?.saved_source;
      const savedDate = saved?.game_date ?? (snapshot && (
        (snapshot === mapObservation?.snapshot_id ? mapObservation.game_date : null) ??
        (snapshot === overview?.observation?.snapshot_id ? overview.observation.game_date : null)
      ));
      return observed.fleets.map((f) => {
        const movement = observed.fact_sources?.[f.fleet_id]?.movement;
        return { ...f, savedLocation: movement?.source !== 'native_runtime',
          savedLocationDate: movement?.source === 'save' ? movement.game_date ?? savedDate : savedDate };
      });
    }
    const dyn = ctx.galaxy.dynamic;
    const fromMap = Array.isArray(dyn?.fleets) ? dyn.fleets.filter((f) => !f.hostile && Number(f.owner_country_id) === Number(countryId)) : null;
    const list = fromMap || overview?.military?.fleets || [];
    const savedDate = fromMap ? mapObservation?.game_date : overview?.observation?.game_date;
    // Map/overview are display fallbacks, not a current FleetState qualification.
    return list.map((f) => ({ ...f, savedLocation: true, savedLocationDate: savedDate, can_move: null, can_attack: null,
      combat_group_eligibility: { status: 'UNKNOWN', planning_allowed: false, reasons: ['current_military_world_unavailable'] } }));
  }
  const fleetName = (id) => ownFleets().find((x) => String(x.fleet_id) === String(id))?.name || t('map.unnamed_fleet');
  const sysName = (id) => id == null ? t('common.unknown') : ctx.galaxy.system(id)?.name || t('map.unnamed_system');
  const fleetSavedLabel = (f) => !f.savedLocation || f.system_id == null ? null : f.savedLocationDate
    ? t('mil.location_saved_on', { date: f.savedLocationDate }) : t('mil.location_saved_unknown_date');
  const fleetPosition = (f) => [f.system_name || sysName(f.system_id), fleetSavedLabel(f)].filter(Boolean).join(' · ');
  const opById = (id) => ops().find((o) => o.operation_id === id) || null;
  const groupById = (id) => groups().find((g) => g.group_id === id) || null;
  const fleetSignature = () => ownFleets().map((f) => [f.fleet_id, f.name, f.system_id, f.system_name, f.power, f.in_transit, combatGroupEligibility(f), f.can_move, f.can_attack, f.ship_class, f.mobile, f.valid_for_combat, f.stationary_installation, f.availability_reasons, fleetSavedLabel(f)]);
  const planningFleets = () => ownFleets().filter((f) => combatGroupEligibility(f).planning_allowed);
  const systemNames = () => (ctx.galaxy.geometry?.systems || []).map((s) => [s.id, s.name]);
  function eligibilityPanel(fleets) {
    if (!fleets.length) return null;
    const truth = (value) => t(value === true ? 'common.yes' : value === false ? 'common.no' : 'common.unknown');
    return h('div', { class: 'stack' }, fleets.map((f) => {
      const e = combatGroupEligibility(f);
      return h('div', { class: 'tiny' },
        h('div', null, f.name || fleetName(f.fleet_id), ` #${f.fleet_id} · `,
          t(e.status === 'UNKNOWN' ? 'common.unknown' : e.planning_allowed ? 'mil.planning_only' : 'state.unavailable')),
        defList([[t('mil.step.group'), t(e.planning_allowed ? 'mil.planning_only' : 'state.unavailable')], [t('mil.kind.MOVE'), truth(f.can_move)], [t('mil.kind.ATTACK'), truth(f.can_attack)]]),
        h('details', { class: 'more' }, h('summary', null, t('common.details')), jsonBlock({ ship_class: f.ship_class ?? null, mobile: f.mobile ?? null, valid_for_combat: f.valid_for_combat ?? null, stationary_installation: f.stationary_installation ?? null, availability_reasons: f.availability_reasons ?? [], can_move: f.can_move ?? null, can_attack: f.can_attack ?? null, combat_group_eligibility: e })));
    }));
  }
  function groupFleets(g) {
    return [g.flagship_fleet_id, ...(g.member_fleet_ids || [])].filter((id) => id != null).map((id) => ownFleets().find((f) => String(f.fleet_id) === String(id)) || { fleet_id: id });
  }

  // ---------------------------------------------------------------- left column
  function renderOrder() {
    const slice = store.get('military');
    const st = status();
    // Same discipline as the other pages: op cards and fleet rows carry lamps
    // and tier chips; a poll that changes nothing visible must not rebuild
    // them, even when the slice carries a fresh per-request timestamp. Sign
    // only what the list renders.
    const sig = JSON.stringify([
      ctx.i18n.locale, leftTab, mode.kind === 'operation' || mode.kind === 'group' ? [mode.kind, mode.id] : mode.kind,
      fleetSystem, linkState(), recordGate(),
      st ? 'data' : (slice.error && slice.error.message) || 'loading', slice.error?.message,
      ops().map((o) => [o.operation_id, o.name, o.status, o.revision, operationSystems(o).trunk, operationLadder(o)]),
      groups().map((g) => [g.group_id, g.name, g.status, g.role, g.operational_state, g.operation_id, g.flagship_fleet_id, (g.member_fleet_ids || []).length]),
      fleetSignature(), systemNames(),
    ]);
    if (sig === orderSig) return;
    orderSig = sig;
    const forces = splitForces(ownFleets().filter((fleet) => fleetSystem === null ||
      (fleet.system_id != null && Number(fleet.system_id) === fleetSystem)));
    const items = [['operations', t('mil.tab.operations'), ops().length || null], ['groups', t('mil.tab.groups'), groups().length || null], ['fleets', t('mil.tab.fleets'), forces.fleets.length || null]];
    let body;
    if (!st) body = slice.error ? errorState(t, slice.error, t('mil.unavailable')) : stateBox('loading', t('state.loading'), t('mil.loading'));
    else if (leftTab === 'operations') body = renderOps();
    else if (leftTab === 'groups') body = renderGroups();
    else body = renderFleets(forces);
    mount(order.bodyEl, tabs(items, leftTab, (id) => { leftTab = id; fleetSystem = null; ctx.sound.play('tap'); renderOrder(); }, { label: t('mil.order') }), staleNote(t, slice), h('div', { class: 'tab-body' }, body));
  }

  function renderOps() {
    const list = ops();
    const gate = recordGate();
    return h('div', { class: 'stack' },
      h('button', { type: 'button', class: 'btn primary', disabled: !gate.ok, title: gate.reason || '', on: { click: () => startPlan() } }, icon('plus'), t('mil.new_operation')),
      gate.ok ? null : gateNote(gate.reason),
      list.length ? list.map((op) => {
        const lad = operationLadder(op);
        return h('button', { type: 'button', class: 'op-card', 'aria-selected': String(mode.kind === 'operation' && mode.id === op.operation_id), on: { click: () => selectOperation(op.operation_id) } },
          h('div', { class: 'row' }, lamp(statusLamp(op.status)), h('span', { class: 'nm grow ellipsis' }, op.name || op.operation_id), h('span', { class: 'tiny dim' }, t(`mil.status.${op.status}`, { default: humanize(op.status) }))),
          h('div', { class: 'tiny dim' }, t('mil.op_line', { from: sysName(lad.trunkLength ? op.plan.trunk[0] : null), to: sysName(lad.trunkLength ? op.plan.trunk[op.plan.trunk.length - 1] : null), n: lad.trunkLength })),
          ladderMini(lad));
      }) : stateBox('empty', t('mil.no_ops_head'), t('mil.no_ops')));
  }

  function ladderMini(lad) {
    const c = lad.commands;
    return h('div', { class: 'ladder' },
      LADDER.map((k) => {
        const n = k === 'controlled' ? lad.controlledOnTrunk : (c[k] || 0);
        return h('span', { class: `rung${n ? ' on' : ''} t-${k}` }, h('b', null, String(n)), t(`tier.${k}`));
      }),
      lad.planningOnly ? h('span', { class: 'prov' }, t('mil.planning_only')) : null);
  }

  function renderGroups() {
    const list = groups();
    const gate = recordGate();
    return h('div', { class: 'stack' },
      h('button', { type: 'button', class: 'btn', disabled: !gate.ok, title: gate.reason || '', on: { click: () => startGroup() } }, icon('plus'), t('mil.new_group')),
      list.length ? list.map((g) => h('button', { type: 'button', class: 'op-card', 'aria-selected': String(mode.kind === 'group' && mode.id === g.group_id), on: { click: () => selectGroup(g.group_id) } },
        h('div', { class: 'row' }, lamp(statusLamp(g.status)), h('span', { class: 'nm grow ellipsis' }, g.name || g.group_id), h('span', { class: 'badge-s' }, t(`mil.role.${g.role}`, { default: g.role }))),
        h('div', { class: 'tiny dim' }, t('mil.group_line', { flagship: fleetName(g.flagship_fleet_id), n: (g.member_fleet_ids || []).length + 1 })),
        h('div', { class: 'tiny dim' }, [t(`mil.status.${g.status}`, { default: humanize(g.status) }), g.operational_state ? t(`mil.opstate.${g.operational_state}`, { default: humanize(g.operational_state) }) : null, g.operation_id ? t('mil.in_operation', { name: (opById(g.operation_id) || {}).name || g.operation_id }) : null].filter(Boolean).join(' · ')))) :
        stateBox('empty', t('mil.no_groups_head'), t('mil.no_groups')));
  }

  function renderFleets({ fleets, stations }) {
    const assign = fleetAssignments(status());
    if (!fleets.length && !stations.length) return stateBox('empty', null, t('overview.no_fleets'));
    function focusFleet(f) {
      if (f.system_id == null) return;
      map.focusSystems([f.system_id]);
      map.setSelected(Number(f.system_id));
    }
    const rows = fleets.map((f) => {
      const a = assign.get(String(f.fleet_id));
      const eligibility = combatGroupEligibility(f);
      return h('button', { type: 'button', class: 'fleet-pick as-row', on: { click: () => focusFleet(f) } },
        h('span', { class: `lamp ${a ? 'working' : 'idle'}` }),
        h('span', { class: 'col', style: { gap: '0' } }, h('span', { class: 'ellipsis' }, f.name || t('map.unnamed_fleet')),
          h('span', { class: 'tiny dim' }, [fleetPosition(f), a ? (a.flagship ? t('mil.flagship_of', { group: a.groupId }) : t('mil.member_of', { group: a.groupId })) : t('mil.unassigned'), f.in_transit ? t('mil.in_transit') : null, eligibility.status === 'UNKNOWN' ? t('common.unknown') : !eligibility.planning_allowed ? t('state.unavailable') : null].filter(Boolean).join(' · '))),
        h('span', { class: 'num small' }, fmtNumber(f.power)));
    });
    return h('div', null, rows, stations.length ? h('details', { class: 'more' },
      h('summary', null, t('map.station_count', { n: stations.length })),
      stations.map(f => h('button', { type: 'button', class: 'fleet-pick as-row',
        on: { click: () => focusFleet(f) } },
        h('span', { class: 'col' }, f.name || t('map.unnamed_station'),
          h('span', { class: 'tiny dim' }, fleetPosition(f)))))) : null);
  }

  // ---------------------------------------------------------------- inspector
  function inspectorSignature() {
    // Sign the rendered inputs; identical poll data (even with fresh
    // bookkeeping timestamps) must not rebuild the inspector or restart its
    // lamps.
    const gate = recordGate();
    return JSON.stringify([
      ctx.i18n.locale, mode, linkState(), gate.ok, gate.reason, ctx.prefs.get().developer.enabled,
      draft, pick, groupForm,
      ops().map((o) => ctx.prefs.get().developer.enabled ? o : operationViewState(o)),
      groups().map((g) => [g.group_id, g.name, g.role, g.status, g.operational_state, g.operation_id, g.flagship_fleet_id, g.member_fleet_ids, g.formation_level, g.anchor_system_id, g.flagship_alive, g.warnings]),
      mode.kind === 'group-new' ? [...fleetsInUse(status())].sort() : null,
      fleetSignature(),
      ((ctx.galaxy.dynamic && ctx.galaxy.dynamic.fleets) || []).filter((f) => f.hostile).length,
      mode.kind === 'system' ? JSON.stringify(ctx.galaxy.dyn(mode.id) || {}) : null,
      mode.kind === 'system' ? ctx.galaxy.country(ctx.galaxy.dyn(mode.id)?.owner_country_id)?.name : null,
      systemNames(),
      mode.kind === 'plan' ? [...ctx.galaxy.adjacency].map(([id, neighbors]) => [id, [...neighbors]]) : null,
    ]);
  }

  function renderInspector() {
    if (mode.kind === 'group-new' && groupForm) {
      const taken = fleetsInUse(status());
      const free = new Set(planningFleets().map(fleet => String(fleet.fleet_id)).filter(id => !taken.has(id)));
      const f = groupForm;
      if (f.flagshipFleetId !== null && !free.has(f.flagshipFleetId)) {
        f.flagshipFleetId = null;
        f.selectionRemoved = true;
      }
      if (f.memberFleetIds.some(id => !free.has(id))) {
        f.memberFleetIds = f.memberFleetIds.filter(id => free.has(id));
        f.selectionRemoved = true;
      }
      if (f.operationId && !opById(f.operationId)) {
        f.operationId = null;
        f.selectionRemoved = true;
      }
    }
    const sig = inspectorSignature();
    if (sig === inspectorSig) return;
    inspectorSig = sig;
    disposeInspectorActions();
    plannerInputRefresh = null;
    const head = inspector.querySelector('.console-head h2');
    let body;
    if (mode.kind === 'plan') { head.textContent = draft && draft.editing ? t('mil.edit_operation') : t('mil.new_operation'); body = renderPlanner(); }
    else if (mode.kind === 'group-new') { head.textContent = t('mil.new_group'); body = renderGroupForm(); }
    else if (mode.kind === 'operation' && opById(mode.id)) { head.textContent = t('mil.operation'); body = renderOperation(opById(mode.id)); }
    else if (mode.kind === 'group' && groupById(mode.id)) { head.textContent = t('mil.group'); body = renderGroup(groupById(mode.id)); }
    else if (mode.kind === 'system') { head.textContent = t('mil.system'); body = renderSystem(mode.id); }
    else { head.textContent = t('mil.inspector'); body = renderTheatreSummary(); }
    mount(inspector.bodyEl, body);
  }

  function honesty() {
    const ls = linkState();
    if (ls === 'live') return h('div', { class: 'notice-line info' }, t('mil.live_note'));
    return h('div', { class: 'notice-line' }, t('mil.planning_note'));
  }

  function renderTheatreSummary() {
    const fl = planningFleets();
    const power = fl.reduce((a, f) => a + (Number(f.power) || 0), 0);
    const hostile = ((ctx.galaxy.dynamic && ctx.galaxy.dynamic.fleets) || []).filter((f) => f.hostile);
    return h('div', { class: 'stack' },
      honesty(),
      h('div', { class: 'stat-row' },
        h('div', { class: 'stat' }, h('span', { class: 'label' }, t('overview.fleets')), h('span', { class: 'v' }, fmtNumber(fl.length))),
        h('div', { class: 'stat' }, h('span', { class: 'label' }, t('overview.mil_power')), h('span', { class: 'v' }, fmtNumber(power))),
        h('div', { class: 'stat' }, h('span', { class: 'label' }, t('mil.hostile_contacts')), h('span', { class: `v${hostile.length ? ' refused' : ''}` }, fmtNumber(hostile.length)))),
      h('p', { class: 'small dim' }, t('mil.howto')),
      h('div', { class: 'ladder-legend' }, LADDER.map((k) => tierChip(t, k)), h('p', { class: 'tiny dim' }, t('mil.ladder_truth'))),
      h('p', { class: 'tiny dim' }, t('mil.direction_note')));
  }

  function renderOperation(op) {
    const lad = operationLadder(op);
    const sys = operationSystems(op);
    const ready = executionReadiness(op, { linkState: linkState() });
    const plan = op.plan || {};
    const groupsArr = Object.values(op.groups || {});
    return h('div', { class: 'stack' },
      h('div', null, h('div', { class: 'op-title' }, op.name || op.operation_id), h('div', { class: 'tiny dim mono' }, `${op.operation_id} · ${t('command.revision')} ${op.revision ?? plan.revision ?? '—'}`)),
      h('div', { class: 'row wrap-row' }, h('span', { class: 'badge-s' }, t(`mil.status.${op.status}`, { default: humanize(op.status) })),
        op.direction ? h('span', { class: `badge-s${op.direction.supported === false ? ' warn' : ''}` }, t(`mil.dir.${op.direction.value}`, { default: op.direction.value }), op.direction.state === 'unsupported_paused' ? ` · ${t('mil.paused')}` : '') : null,
        lad.planningOnly ? provenance(t('mil.planning_only')) : null),
      honesty(),
      section(t('mil.progress'), h('div', null, ladderMini(lad),
        h('div', { class: 'tiny dim' }, t('mil.progress_line', { done: lad.tasksDone, total: lad.tasksTotal, controlled: lad.controlledOnTrunk, trunk: lad.trunkLength })),
        h('div', { class: 'flagset' }, ['assaultDone', 'flankDone', 'operationDone'].map((k) => h('span', { class: `flag ${lad[k] ? 'on' : 'off'}` }, t(`mil.${k}`)))))),
      section(t('mil.spearhead'), h('div', { class: 'chips' }, sys.trunk.map((s, i) => h('button', { type: 'button', class: `sys-tag st-${trunkStatus(op).get(s) || 'planned'}`, on: { click: () => map.focusSystems([s]) } }, i === 0 ? '◉ ' : i === sys.trunk.length - 1 ? '◎ ' : '', sysName(s))))),
      sys.left.length || sys.right.length || sys.flank.length ? section(t('mil.flanks'), defList([
        sys.left.length ? [t('mil.left'), sys.left.map(sysName).join(', ')] : null,
        sys.right.length ? [t('mil.right'), sys.right.map(sysName).join(', ')] : null,
        sys.flank.length ? [t('mil.flank'), sys.flank.map(sysName).join(', ')] : null])) : null,
      (plan.tasks || []).length ? section(t('mil.tasks'), h('table', { class: 'data' }, h('thead', null, h('tr', null, [t('mil.th.system'), t('mil.th.role'), t('mil.th.power'), t('mil.th.group')].map((x) => h('th', null, x)))),
        h('tbody', null, plan.tasks.map((tk) => h('tr', null, h('td', null, sysName(tk.system_id)), h('td', null, t(`mil.task.${tk.role}`, { default: tk.role })), h('td', { class: 'num' }, fmtNumber(tk.required_power)), h('td', { class: 'tiny' }, tk.group_id || '—')))))) : null,
      groupsArr.length ? section(t('mil.groups_in_op'), groupsArr.map((g) => h('div', { class: 'grp-mini' },
        h('div', { class: 'row' }, lamp(statusLamp(g.status)), h('span', { class: 'grow' }, g.name || g.group_id), h('span', { class: 'badge-s' }, t(`mil.role.${g.role}`, { default: g.role }))),
        Object.entries(g.controls || {}).map(([fid, c]) => h('div', { class: 'tiny dim' }, `${fleetName(fid)} · ${t(`mil.owner.${c.owner}`, { default: c.owner })} · ${humanize(c.state)}${c.manual_override ? ` · ${t('mil.manual')}` : ''}`))))) : null,
      section(t('mil.commands'), (op.commands || []).length ? (op.commands || []).map((c) => h('div', { class: 'cmd-row' },
        tierChip(t, commandTier(c.state)), h('span', { class: 'grow small' }, `${t(`mil.kind.${c.kind}`, { default: c.kind })} · ${fleetName(c.fleet_id)} → ${sysName(c.destination_system_id)}`),
        h('span', { class: 'tiny dim mono' }, humanize(c.state)))) : h('div', { class: 'tiny dim' }, t('mil.no_commands'))),
      section(t('mil.readiness'), h('div', { class: 'readiness' }, ready.items.map((i) => h('div', { class: 'row' }, lamp(i.ok ? 'ok' : 'off'), h('span', { class: 'small' }, t(`mil.ready.${i.key}`)))),
        eligibilityPanel(Object.entries(plan.fleet_eligibility || {}).map(([id, eligibility]) => ({ ...(ownFleets().find((f) => String(f.fleet_id) === id) || { fleet_id: id }), combat_group_eligibility: eligibility }))),
        op.native_follow && op.native_follow.supported === false ? h('div', { class: 'tiny dim' }, t('mil.native_follow', { reason: op.native_follow.reason || '—' })) : null)),
      (op.warnings || []).length || (op.limitations || []).length ? section(t('mil.warnings'), [...(op.warnings || []), ...(op.limitations || [])].map((w) => h('div', { class: 'notice-line' }, String(w)))) : null,
      h('div', { class: 'row wrap-row' },
        h('button', { type: 'button', class: 'btn', disabled: !recordGate().ok, title: recordGate().reason || '', on: { click: () => startPlan(op) } }, t('mil.edit')),
        releaseControls({ operationId: op.operation_id })),
      ctx.prefs.get().developer.enabled ? h('details', { class: 'more' }, h('summary', null, t('dev.raw')), jsonBlock(op)) : null);
  }

  function renderGroup(g) {
    return h('div', { class: 'stack' },
      h('div', null, h('div', { class: 'op-title' }, g.name || g.group_id), h('div', { class: 'tiny dim mono' }, g.group_id)),
      defList([
        [t('mil.role_label'), t(`mil.role.${g.role}`, { default: g.role })],
        [t('mil.status_label'), t(`mil.status.${g.status}`, { default: humanize(g.status) })],
        [t('mil.opstate_label'), g.operational_state ? t(`mil.opstate.${g.operational_state}`, { default: humanize(g.operational_state) }) : '—'],
        [t('mil.flagship'), `${fleetName(g.flagship_fleet_id)}${g.flagship_alive === false ? ` · ${t('mil.flagship_lost')}` : ''}`],
        [t('mil.members'), (g.member_fleet_ids || []).map(fleetName).join(', ') || '—'],
        [t('mil.formation'), String(g.formation_level ?? '—')],
        [t('mil.anchor'), g.anchor_system_id != null ? sysName(g.anchor_system_id) : t('mil.anchor_derived')],
        [t('mil.operation'), g.operation_id ? ((opById(g.operation_id) || {}).name || g.operation_id) : '—'],
      ]),
      eligibilityPanel(groupFleets(g)),
      (g.warnings || []).map((w) => h('div', { class: 'notice-line' }, String(w))),
      releaseControls({ groupId: g.group_id }));
  }

  function systemForces(rows, unnamed) {
    return Array.from(Map.groupBy(rows, fleetSavedLabel), ([source, group]) =>
      h('div', null, group.map(f => f.name || unnamed).join(', '),
        source ? h('div', { class: 'tiny dim' }, source) : null));
  }

  function renderSystem(id) {
    const s = ctx.galaxy.system(id);
    const d = ctx.galaxy.dyn(id) || {};
    const gate = recordGate();
    const { fleets: here, stations } = splitForces(ownFleets().filter((f) => f.system_id != null && Number(f.system_id) === Number(id)));
    return h('div', { class: 'stack' },
      h('div', { class: 'op-title' }, s?.name || t('map.unnamed_system')),
      h('div', { class: 'tiny dim' }, surveyLabel(t, d.survey_status)),
      defList([
        [t('map.owner'), d.owned_by_player ? t('map.you') : d.owner_country_id != null ? (ctx.galaxy.country(d.owner_country_id)?.name || t('game.unnamed_empire')) : t('map.owner_unknown')],
        [t('mil.your_fleets_here'), here.length ? systemForces(here, t('map.unnamed_fleet')) : '—'],
        stations.length ? [t('map.stations'), systemForces(stations, t('map.unnamed_station'))] : null,
      ]),
      h('div', { class: 'row wrap-row' },
        h('button', { type: 'button', class: 'btn', disabled: !gate.ok, on: { click: () => { startPlan(); draft = setStart(draft, id, ctx.galaxy.adjacency); pick = 'endpoint'; afterDraft(); } } }, t('mil.start_here')),
        h('button', { type: 'button', class: 'btn ghost', disabled: !gate.ok, on: { click: () => { startPlan(); draft = setEndpoint(draft, id, ctx.galaxy.adjacency); afterDraft(); } } }, t('mil.target_here'))));
  }

  function section(title, body) { return h('section', { class: 'mil-sec' }, h('div', { class: 'label' }, title), body); }

  function releaseControls({ operationId = null, groupId = null }) {
    const key = JSON.stringify([operationId, groupId]);
    const input = h('input', { type: 'text', value: releaseReasons.get(key) || '', placeholder: t('mil.reason_ph'), 'aria-label': t('mil.reason'), on: { input: (e) => { releaseReasons.set(key, e.target.value); } } });
    const mk = (kind) => {
      let action;
      action = actionButton(ctx, {
      label: t(`mil.${kind}`), confirmLabel: t('mil.confirm_release'), kind: 'platform', cls: 'btn small danger',
      disabled: formGateReason,
      run: async () => {
        const { payload, errors } = buildRelease(kind, { operationId, groupId, reason: releaseReasons.get(key) || '' });
        if (errors.length) return { ok: false, error: { message: errors.map((e) => t(e)).join(' ') } };
        return postForm(payload, action);
      },
      });
      return action;
    };
    return h('details', { class: 'more release' }, h('summary', null, t('mil.release')),
      h('p', { class: 'tiny dim' }, t('mil.release_note')), field(t('mil.reason'), input), h('div', { class: 'row wrap-row' }, mk('release_task'), mk('release_control')));
  }

  // ---------------------------------------------------------------- planner
  function startPlan(op = null) {
    groupForm = null;
    draft = op ? recomputeAttackLine(editDraft(op), ctx.galaxy.adjacency) : createOperationDraft({ name: '' });
    mode = { kind: 'plan', opId: op ? op.operation_id : null };
    pick = op ? null : 'start';
    ctx.sound.play('open');
    renderOrder();
    afterDraft();
  }
  function clearForms() { clearTimeout(completionTimer); completionTimer = null; draft = null; groupForm = null; pick = null; map.setPickMode(false); renderPickBar(); }
  function disposeInspectorActions() { inspector.bodyEl.querySelectorAll('.act').forEach((action) => action.dispose()); }
  function cancelPlan() { clearForms(); mode = { kind: 'theatre' }; renderAll(); ctx.sound.play('close'); }
  async function postForm(payload, owner, complete) {
    const submittedMode = mode;
    const actionIndex = [...inspector.bodyEl.querySelectorAll('.act')].indexOf(owner);
    pendingForms.add(submittedMode);
    try {
      const res = await ctx.api.post(`military/${countryId}`, payload, { timeoutMs: 60000 });
      if (res.ok) {
        ctx.data.refresh('military');
        if (complete && mode === submittedMode) completionTimer = setTimeout(() => { completionTimer = null; if (mode === submittedMode) complete(res); }, 1400);
      }
      if (mode === submittedMode) {
        const current = inspector.bodyEl.querySelectorAll('.act')[actionIndex];
        if (current && current !== owner) current.show(res);
      }
      return res;
    } finally {
      pendingForms.delete(submittedMode);
      inspector.bodyEl.querySelectorAll('.act').forEach((action) => action.refresh());
    }
  }
  function afterDraft() {
    map.setPickMode(!!pick);
    renderPickBar();
    renderInspector();
    map.redraw();
  }
  function setPick(p) { pick = pick === p ? null : p; ctx.sound.play('tap'); afterDraft(); }

  // Inputs already own their DOM value. Acknowledge edits after updating derived
  // state in place, so the next unchanged poll cannot remount the input.
  function formInput(update) {
    update();
    if (plannerInputRefresh) plannerInputRefresh();
    inspectorSig = inspectorSignature();
  }
  function plannerState() {
    const current = recomputeAttackLine(draft, ctx.galaxy.adjacency);
    const editing = mode.opId ? opById(mode.opId) : null;
    const errors = validateOperationDraft(current, ctx.galaxy.adjacency);
    if (mode.opId && !editing) errors.push('mil.unavailable');
    if (draft.groupId) {
      const group = groupById(draft.groupId);
      if (!group || group.operation_id || groupFleets(group).some((f) => !combatGroupEligibility(f).planning_allowed)) errors.push('mil.unavailable');
    }
    const payload = editing ? editPayload(editing, current) : mode.opId ? { operation: 'edit_operation', operation_id: mode.opId } : toCreateOperationPayload(current);
    return { editing, errors, payload };
  }
  function formGateReason() {
    const gate = recordGate();
    if (!gate.ok) return gate.reason;
    return pendingForms.has(mode) ? t('act.submitting') : null;
  }
  function plannerDisabled() {
    const gate = formGateReason();
    if (gate) return gate;
    const { errors, payload } = plannerState();
    return errors.length ? t('mil.fix_errors') : mode.opId && !hasEditChanges(payload) ? t('mil.no_changes') : null;
  }

  function renderPickBar() {
    if (!pick) { pickBar.hidden = true; return; }
    pickBar.hidden = false;
    mount(pickBar, h('span', { class: 'lamp working' }), h('span', null, t(`mil.pick.${pick}`)),
      h('button', { type: 'button', class: 'btn small ghost', on: { click: () => setPick(null) } }, t('mil.pick_done')));
  }

  function renderPlanner() {
    const d = draft;
    const { errors, payload } = plannerState();
    const editing = !!mode.opId;
    const errorList = h('ul', { class: 'tiny refused', hidden: !errors.length }, errors.map((e) => h('li', null, t(e))));
    const noChanges = editing ? h('div', { class: 'tiny dim', hidden: hasEditChanges(payload) }, t('mil.no_changes')) : null;
    const raw = ctx.prefs.get().developer.enabled ? jsonBlock(payload) : null;
    let submit;
    const step = (n, title, done, active, body) => h('div', { class: `step${done ? ' done' : ''}${active ? ' active' : ''}`, 'data-n': n }, h('h4', null, title), body);
    const pickBtn = (p, label) => h('button', { type: 'button', class: 'btn small', 'aria-pressed': String(pick === p), on: { click: () => setPick(p) } }, label);
    const tag = (id, onRemove) => h('span', { class: 'sys-tag' }, sysName(id), onRemove ? h('button', { type: 'button', 'aria-label': t('form.remove'), on: { click: onRemove } }, '×') : null);
    const freeGroups = groups().filter((g) => !g.operation_id && groupFleets(g).every((f) => combatGroupEligibility(f).planning_allowed));
    const unavailableGroup = d.groupId && !freeGroups.some((g) => g.group_id === d.groupId);
    const selectedFleets = () => draft.groupId && groupById(draft.groupId) ? groupFleets(groupById(draft.groupId)) : [];
    const groupDetails = h('div', { class: 'stack' }, eligibilityPanel(selectedFleets()));
    let groupDetailsSig = JSON.stringify(selectedFleets());
    const power = planningFleets().reduce((a, f) => a + (Number(f.power) || 0), 0);
    const targets = draftFormalTargets(d);
    const form = h('div', { class: 'stepper' },
      honesty(),
      step(1, t('mil.step.name'), !!String(d.name).trim(), true,
        h('input', { type: 'text', value: d.name, placeholder: t('mil.name_ph'), 'aria-label': t('mil.step.name'), on: { input: (e) => formInput(() => { draft.name = e.target.value; }) } })),
      step(2, t('mil.step.start'), d.start !== null, pick === 'start', h('div', { class: 'row wrap-row' }, d.start !== null ? tag(d.start) : h('span', { class: 'tiny dim' }, t('mil.none_yet')), editing ? null : pickBtn('start', t('mil.pick_on_map')))),
      step(3, t('mil.step.endpoint'), d.endpoint !== null, pick === 'endpoint', h('div', { class: 'row wrap-row' }, d.endpoint !== null ? tag(d.endpoint) : h('span', { class: 'tiny dim' }, t('mil.none_yet')), pickBtn('endpoint', t('mil.pick_on_map')))),
      step(4, t('mil.step.route'), d.attackLine.length > 1 && !d.routeError, pick === 'waypoint',
        h('div', { class: 'stack' },
          d.routeError ? h('div', { class: 'refused small' }, t(d.routeError)) : d.attackLine.length > 1 ? h('div', { class: 'tiny dim' }, t('mil.route_line', { n: d.attackLine.length, list: d.attackLine.map(sysName).join(' → ') })) : h('div', { class: 'tiny dim' }, t('mil.route_auto')),
          d.waypoints.length ? h('div', { class: 'chips' }, d.waypoints.map((w) => tag(w, () => { draft = removeWaypoint(draft, w, ctx.galaxy.adjacency); afterDraft(); }))) : null,
          h('div', null, pickBtn('waypoint', t('mil.add_waypoint'))))),
      step(5, t('mil.step.flanks'), d.left.length + d.right.length + d.flank.length > 0, ['left', 'right', 'flank'].includes(pick),
        h('div', { class: 'stack' },
          h('div', { class: 'row wrap-row' }, pickBtn('left', t('mil.left')), pickBtn('right', t('mil.right')), pickBtn('flank', t('mil.flank'))),
          d.flankError ? h('div', { class: 'refused tiny' }, t(d.flankError)) : h('div', { class: 'tiny dim' }, t('mil.flank_rule')),
          ['left', 'right', 'flank'].map((side) => d[side].length ? h('div', { class: 'row wrap-row' }, h('span', { class: 'tiny dim' }, t(`mil.${side}`)), d[side].map((s) => tag(s, () => { draft = toggleFlank(draft, s, side, ctx.galaxy.adjacency); afterDraft(); }))) : null))),
      step(6, t('mil.step.power'), Number(d.requiredPower) > 0, false,
        h('div', { class: 'stack' },
          h('div', { class: 'form-grid' },
            field(t('mil.required_power'), h('input', { type: 'number', min: 1, value: d.requiredPower, on: { input: (e) => formInput(() => { draft.requiredPower = e.target.value; }) } }), { help: t('mil.power_hint', { n: fmtNumber(power) }) }),
            field(t('mil.flank_power'), h('input', { type: 'number', min: 1, value: d.flankRequiredPower, on: { input: (e) => formInput(() => { draft.flankRequiredPower = e.target.value; }) } }), { help: t('mil.optional') })),
          targets.length ? h('details', { class: 'more' }, h('summary', null, t('mil.weights')), targets.map((s) => h('div', { class: 'row' }, h('span', { class: 'grow small' }, sysName(s)),
            h('input', { type: 'number', min: 0, step: 0.1, style: { width: '6rem' }, value: d.weights[s] ?? '', placeholder: s === d.endpoint ? '2' : '1', on: { input: (e) => formInput(() => { draft = setWeight(draft, s, e.target.value); }), change: (e) => formInput(() => { draft = setWeight(draft, s, e.target.value); }) } })))) : null)),
      editing ? null : step(7, t('mil.step.group'), !!d.groupId, false,
        h('div', { class: 'stack' }, freeGroups.length || d.groupId ? h('select', { on: { change: (e) => formInput(() => { draft.groupId = e.target.value || null; }) } }, h('option', { value: '', selected: !d.groupId }, t('mil.no_group')), unavailableGroup ? h('option', { value: '__unavailable_group__', selected: true, disabled: true }, `${d.groupId} · ${t('state.unavailable')}`) : null, freeGroups.map((g) => h('option', { value: g.group_id, selected: d.groupId === g.group_id }, `${g.name || g.group_id} · ${t(`mil.role.${g.role}`, { default: g.role })}`))) :
          h('div', { class: 'tiny dim' }, t('mil.no_free_groups')), groupDetails)),
      step(editing ? 7 : 8, t('mil.step.confirm'), false, false,
        h('div', { class: 'stack' },
          errorList, noChanges,
          h('div', { class: 'row wrap-row' },
            (submit = actionButton(ctx, {
              label: editing ? t('mil.save_changes') : t('mil.create_operation'), cls: 'btn primary', kind: 'platform',
              disabled: plannerDisabled,
              run: async () => {
                const { errors, payload, editing } = plannerState();
                if (errors.length) return { ok: false, error: { message: errors.map((e) => t(e)).join(' ') } };
                return postForm(payload, submit, (res) => {
                  const id = (res.data && (res.data.operation_id || (res.data.operation && res.data.operation.operation_id))) || (editing && editing.operation_id);
                  clearForms(); mode = id ? { kind: 'operation', id } : { kind: 'theatre' }; renderAll();
                });
              },
            })),
            h('button', { type: 'button', class: 'btn ghost', on: { click: cancelPlan } }, t('common.cancel'))),
          raw ? h('details', { class: 'more' }, h('summary', null, t('dev.raw')), raw) : null)));
    let errorSig = JSON.stringify(errors);
    plannerInputRefresh = () => {
      const { errors, payload } = plannerState();
      const next = JSON.stringify(errors);
      if (next !== errorSig) { errorSig = next; mount(errorList, errors.map((e) => h('li', null, t(e)))); errorList.hidden = !errors.length; }
      if (noChanges) noChanges.hidden = hasEditChanges(payload);
      const steps = form.querySelectorAll('.step');
      steps[0].classList.toggle('done', !!String(draft.name).trim());
      steps[5].classList.toggle('done', Number(draft.requiredPower) > 0);
      if (!editing) steps[6].classList.toggle('done', !!draft.groupId);
      const nextGroup = JSON.stringify(selectedFleets());
      if (nextGroup !== groupDetailsSig) { groupDetailsSig = nextGroup; mount(groupDetails, eligibilityPanel(selectedFleets())); }
      if (raw) raw.textContent = JSON.stringify(payload, null, 2);
      submit.refresh();
    };
    return form;
  }

  // ---------------------------------------------------------------- group form
  function startGroup() {
    draft = null; pick = null; map.setPickMode(false); renderPickBar();
    groupForm = { name: '', role: 'ASSAULT', flagshipFleetId: null, memberFleetIds: [], formationLevel: 1, anchorSystemId: null, allowEmergencyReserve: false, operationId: null };
    mode = { kind: 'group-new' };
    ctx.sound.play('open');
    renderOrder();
    renderInspector();
  }
  function renderGroupForm() {
    const f = groupForm;
    const inUse = fleetsInUse(status());
    const free = planningFleets().filter((x) => !inUse.has(String(x.fleet_id)));
    const groupId = () => groupForm.groupId || (groupForm.groupId = newGroupId(groupForm.name));
    const preview = () => {
      const result = buildCreateGroup({ ...groupForm, groupId: groupId() }, fleetsInUse(status()));
      if (groupForm.operationId && !opById(groupForm.operationId)) result.errors.push('mil.selection_removed');
      for (const id of [groupForm.flagshipFleetId, ...groupForm.memberFleetIds].filter((id) => id != null)) {
        const fleet = ownFleets().find((f) => String(f.fleet_id) === String(id));
        if (!fleet || !combatGroupEligibility(fleet).planning_allowed) result.errors.push('mil.unavailable');
      }
      return result;
    };
    const opsAvail = ops();
    let submit;
    return h('div', { class: 'stack' },
      h('p', { class: 'tiny dim' }, t('mil.group_note')),
      f.selectionRemoved ? h('p', { class: 'notice-line', role: 'status' }, t('mil.selection_removed')) : null,
      eligibilityPanel(ownFleets()),
      field(t('mil.group_name'), h('input', { type: 'text', value: f.name, placeholder: t('mil.group_name_ph'), on: { input: (e) => formInput(() => { groupForm.name = e.target.value; groupForm.groupId = null; }) } })),
      h('div', { class: 'field' }, h('span', null, t('mil.role_label')), seg([['ASSAULT', t('mil.role.ASSAULT')], ['FOLLOW_ON', t('mil.role.FOLLOW_ON')]], f.role, (v) => { f.role = v; renderInspector(); }, { label: t('mil.role_label') })),
      field(t('mil.flagship'), free.length ? h('select', { on: { change: (e) => { f.flagshipFleetId = e.target.value || null; f.memberFleetIds = f.memberFleetIds.filter((m) => m !== f.flagshipFleetId); renderInspector(); } } },
        h('option', { value: '' }, t('mil.choose_flagship')), free.map((x) => h('option', { value: String(x.fleet_id), selected: String(f.flagshipFleetId) === String(x.fleet_id) }, `${x.name || t('map.unnamed_fleet')} · ${fmtNumber(x.power)}`))) : h('div', { class: 'tiny dim' }, t(planningFleets().length ? 'mil.no_free_fleets' : 'state.unavailable'))),
      field(t('mil.members'), h('div', { class: 'recip' }, free.filter((x) => String(x.fleet_id) !== String(f.flagshipFleetId)).map((x) => check(`${x.name || t('map.unnamed_fleet')} · ${fleetPosition(x)} · ${fmtNumber(x.power)}`, f.memberFleetIds.includes(String(x.fleet_id)), (on) => {
        const id = String(x.fleet_id);
        formInput(() => { groupForm.memberFleetIds = on ? [...groupForm.memberFleetIds, id] : groupForm.memberFleetIds.filter((m) => m !== id); });
      }))), { help: t('mil.whole_fleets') }),
      h('div', { class: 'field' }, h('span', null, t('mil.formation')), seg([[1, t('mil.formation_1')], [2, t('mil.formation_2')]], f.formationLevel, (v) => { f.formationLevel = v; renderInspector(); }, { label: t('mil.formation') })),
      h('div', { class: 'field', role: 'group', 'aria-label': t('mil.anchor') }, h('span', null, t('mil.anchor')),
        h('div', { class: 'row wrap-row' }, f.anchorSystemId !== null ? h('span', { class: 'sys-tag' }, sysName(f.anchorSystemId), h('button', { type: 'button', 'aria-label': t('form.remove'), on: { click: () => { f.anchorSystemId = null; renderInspector(); } } }, '×')) : h('span', { class: 'tiny dim' }, t('mil.anchor_derived')),
          h('button', { type: 'button', class: 'btn small', 'aria-pressed': String(pick === 'anchor'), on: { click: () => { pick = pick === 'anchor' ? null : 'anchor'; map.setPickMode(!!pick); renderPickBar(); renderInspector(); } } }, t('mil.pick_on_map')))),
      check(t('mil.emergency_reserve'), f.allowEmergencyReserve, (v) => formInput(() => { groupForm.allowEmergencyReserve = v; }), { help: t('mil.emergency_reserve_help') }),
      opsAvail.length ? field(t('mil.attach_operation'), h('select', { on: { change: (e) => formInput(() => { groupForm.operationId = e.target.value || null; }) } }, h('option', { value: '', selected: !f.operationId }, t('mil.no_operation')), opsAvail.map((o) => h('option', { value: o.operation_id, selected: f.operationId === o.operation_id }, o.name || o.operation_id)))) : null,
      h('div', { class: 'row wrap-row' },
        (submit = actionButton(ctx, {
          label: t('mil.create_group'), cls: 'btn primary', kind: 'platform',
          disabled: formGateReason,
          run: async () => {
            const { payload, errors } = preview();
            inspectorSig = inspectorSignature();
            if (errors.length) return { ok: false, error: { message: errors.map((e) => t(e)).join(' ') } };
            return postForm(payload, submit, () => { clearForms(); mode = { kind: 'group', id: payload.group_id }; leftTab = 'groups'; renderAll(); });
          },
        })),
        h('button', { type: 'button', class: 'btn ghost', on: { click: cancelPlan } }, t('common.cancel'))));
  }

  // ---------------------------------------------------------------- map
  function onMapSelect(id) {
    if (id === null || id === undefined) { if (mode.kind === 'system') { mode = { kind: 'theatre' }; renderInspector(); } return; }
    if (mode.kind === 'plan' || mode.kind === 'group-new') return;
    const op = ops().find((o) => operationSystems(o).all.includes(Number(id)));
    mode = op && mode.kind !== 'operation' ? { kind: 'operation', id: op.operation_id } : { kind: 'system', id: Number(id) };
    renderAll();
  }
  function onMapPick(id) {
    const adj = ctx.galaxy.adjacency;
    if (pick === 'anchor' && groupForm) { groupForm.anchorSystemId = id; pick = null; map.setPickMode(false); renderPickBar(); renderInspector(); ctx.sound.play('tap'); return; }
    if (!draft) return;
    if (pick === 'start') { draft = setStart(draft, id, adj); pick = draft.endpoint === null ? 'endpoint' : null; }
    else if (pick === 'endpoint') { draft = setEndpoint(draft, id, adj); pick = null; }
    else if (pick === 'waypoint') { draft = draft.waypoints.includes(Number(id)) ? removeWaypoint(draft, id, adj) : addWaypoint(draft, id, adj); }
    else if (['left', 'right', 'flank'].includes(pick)) draft = toggleFlank(draft, id, pick, adj);
    ctx.sound.play('tap');
    afterDraft();
  }

  function drawOverlay(c, screenOf, { colors, dot }) {
    const selected = mode.kind === 'operation' ? mode.id : mode.kind === 'plan' ? mode.opId : null;
    for (const op of ops()) {
      if (mode.kind === 'plan' && op.operation_id === mode.opId) continue;
      drawOperation(c, screenOf, colors, dot, op, op.operation_id === selected ? 1 : 0.42);
    }
    if (draft) drawDraft(c, screenOf, colors, dot);
    if (mode.kind === 'group-new' && groupForm && groupForm.anchorSystemId !== null) ring(c, screenOf(groupForm.anchorSystemId), dot + 8, colors.signal2, 1.4, [2, 3]);
  }

  function polyline(c, pts, color, width, dash = []) {
    if (pts.length < 2) return;
    c.save(); c.strokeStyle = color; c.lineWidth = width; c.setLineDash(dash); c.lineCap = 'round'; c.lineJoin = 'round';
    c.shadowColor = color; c.shadowBlur = 8;
    c.beginPath(); c.moveTo(pts[0].x, pts[0].y); for (const p of pts.slice(1)) c.lineTo(p.x, p.y); c.stroke(); c.restore();
  }
  function arrow(c, pts, color, width, dash) {
    const g = arrowGeometry(pts, { headLength: 13, headWidth: 11 });
    if (!g) return;
    polyline(c, g.line, color, width, dash);
    c.save(); c.fillStyle = color; c.shadowColor = color; c.shadowBlur = 10;
    c.beginPath(); c.moveTo(g.head[0].x, g.head[0].y); c.lineTo(g.head[1].x, g.head[1].y); c.lineTo(g.head[2].x, g.head[2].y); c.closePath(); c.fill(); c.restore();
  }
  function ring(c, p, r, color, w = 1.2, dash = []) { if (!p) return; c.save(); c.strokeStyle = color; c.lineWidth = w; c.setLineDash(dash); c.beginPath(); c.arc(p.x, p.y, r, 0, Math.PI * 2); c.stroke(); c.restore(); }
  function sideMark(c, p, color, letter, dot) {
    if (!p) return;
    ring(c, p, dot + 6, color, 1.4);
    c.save(); c.fillStyle = color; c.font = `600 9px ${getComputedStyle(document.documentElement).getPropertyValue('--font-mono') || 'monospace'}`; c.textAlign = 'center'; c.fillText(letter, p.x, p.y - dot - 9); c.restore();
  }

  function drawOperation(c, screenOf, colors, dot, op, alpha) {
    const sys = operationSystems(op);
    const st = trunkStatus(op);
    const pts = sys.trunk.map(screenOf).filter(Boolean);
    c.save(); c.globalAlpha = alpha;
    arrow(c, pts, colors.signal2, alpha === 1 ? 2.4 : 1.6, operationLadder(op).planningOnly || !(op.commands || []).length ? [7, 5] : []);
    for (const s of sys.trunk) {
      const p = screenOf(s); const state = st.get(s);
      if (state === 'controlled') ring(c, p, dot + 4, colors.ok, 1.8);
      else if (state === 'arrived') ring(c, p, dot + 4, colors.ok, 1.2, [2, 2]);
      else if (state === 'accepted') ring(c, p, dot + 4, colors.signal, 1.2, [1, 3]);
    }
    for (const s of sys.left) sideMark(c, screenOf(s), colors.caution, 'L', dot);
    for (const s of sys.right) sideMark(c, screenOf(s), colors.uncertain, 'R', dot);
    for (const s of sys.flank) sideMark(c, screenOf(s), colors.ink2, 'F', dot);
    for (const a of sys.anchors) { const p = screenOf(a.system_id); if (p) { c.save(); c.strokeStyle = colors.ink; c.lineWidth = 1.2; hexagon(c, p.x, p.y, dot + 9); c.restore(); } }
    c.restore();
  }
  function hexagon(c, x, y, r) { c.beginPath(); for (let i = 0; i < 6; i++) { const a = Math.PI / 3 * i + Math.PI / 6; const px = x + r * Math.cos(a), py = y + r * Math.sin(a); if (i) c.lineTo(px, py); else c.moveTo(px, py); } c.closePath(); c.stroke(); }

  function drawDraft(c, screenOf, colors, dot) {
    const d = draft;
    const light = getComputedStyle(document.documentElement).getPropertyValue('--light').trim() || colors.signal2;
    if (['left', 'right', 'flank'].includes(pick) && d.attackLine.length) {
      for (const s of flankCandidates(ctx.galaxy.adjacency, d.attackLine)) ring(c, screenOf(s), dot + 5, colors.ink3, 1, [1, 3]);
    }
    arrow(c, d.attackLine.map(screenOf).filter(Boolean), light, 2.6, []);
    if (d.start !== null) { const p = screenOf(d.start); if (p) { c.save(); c.fillStyle = light; c.shadowColor = light; c.shadowBlur = 12; c.beginPath(); c.arc(p.x, p.y, dot + 3, 0, Math.PI * 2); c.fill(); c.restore(); } }
    if (d.endpoint !== null) { const p = screenOf(d.endpoint); ring(c, p, dot + 7, light, 1.6); ring(c, p, dot + 12, light, 1, [3, 3]); }
    for (const w of d.waypoints) { const p = screenOf(w); if (p) { c.save(); c.strokeStyle = light; c.lineWidth = 1.4; c.beginPath(); c.moveTo(p.x, p.y - dot - 5); c.lineTo(p.x + dot + 5, p.y); c.lineTo(p.x, p.y + dot + 5); c.lineTo(p.x - dot - 5, p.y); c.closePath(); c.stroke(); c.restore(); } }
    for (const s of d.left) sideMark(c, screenOf(s), colors.caution, 'L', dot);
    for (const s of d.right) sideMark(c, screenOf(s), colors.uncertain, 'R', dot);
    for (const s of d.flank) sideMark(c, screenOf(s), colors.ink2, 'F', dot);
  }

  function renderLadderLegend() {
    if (ladderLocale === ctx.i18n.locale) return;
    ladderLocale = ctx.i18n.locale;
    mount(ladderEl, LADDER.map((k, i) => [i ? h('span', { class: 'sep-arrow' }, '›') : null, tierChip(t, k)]), h('span', { class: 'tiny dim' }, t('mil.ladder_short')));
  }

  // ---------------------------------------------------------------- selection
  function selectOperation(id) { clearForms(); mode = { kind: 'operation', id }; ctx.sound.play('tap'); const op = opById(id); if (op) map.focusSystems(operationSystems(op).all); renderAll(); }
  function selectGroup(id) { clearForms(); mode = { kind: 'group', id }; ctx.sound.play('tap'); renderAll(); }

  function renderAll() { renderOrder(); renderInspector(); renderLadderLegend(); map.redraw(); }

  const unsubs = [
    store.on('military', () => { renderOrder(); renderInspector(); map.redraw(); }),
    store.on('galaxy', () => {
      if (draft) draft = recomputeAttackLine(draft, ctx.galaxy.adjacency);
      renderOrder(); renderInspector(); map.redraw();
    }),
    store.on('overview', () => { renderOrder(); renderInspector(); }),
    store.on('status', () => { renderOrder(); renderInspector(); }),
    store.on('link', () => { renderOrder(); renderInspector(); }),
  ];
  renderAll();

  return {
    el,
    onShow(params) {
      fleetSystem = null;
      if (params?.[0] === 'system' && /^\d+$/.test(params[1] || '') && ctx.galaxy.system(Number(params[1]))) {
        clearForms();
        const id = Number(params[1]);
        mode = { kind: 'system', id };
        if (params[2] === 'fleets') { leftTab = 'fleets'; fleetSystem = id; }
        map.setSelected(id);
        requestAnimationFrame(() => map.focusSystems([id]));
      } else if (params?.[0] && opById(params[0])) {
        clearForms();
        mode = { kind: 'operation', id: params[0] };
      }
      ctx.data.refresh('military');
      renderAll();
    },
    destroy() { clearTimeout(completionTimer); disposeInspectorActions(); unsubs.forEach((u) => u()); map.destroy(); },
  };
}
