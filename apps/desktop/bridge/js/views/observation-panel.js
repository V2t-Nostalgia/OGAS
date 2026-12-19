// Structured game observations in a minister's tool result. No new requests or authority.
import { h } from '../core/dom.js';
import { classifyExecution } from '../logic/execution.js';

const stages = new Set(['sent','awaiting_reply','established','declined','outcome_unknown','ended']);
const list = value => Array.isArray(value) ? value : [];
const present = x => x != null && x !== '';
const ids = values => list(values).map(n => '#' + n).join(', ');
const pairs = record => Object.entries(record || {}).filter(([,v]) => present(v))
  .map(([key,value]) => key + ' · ' + String(value)).join(' / ');
const ratio = (n, end) => present(n) ? String(n) + (present(end) ? ' / ' + end : '') : '';
const known = new Set(('corvette destroyer science constructor colonizer colony_ship ship_upgrade ship_reinforcement ' +
  'unknown waiting no_progress has_progress launch_observed ambiguous left_queue completed active assigned partial blocked ' +
  'reported accepted cancelled improve_relations spy_network harm_relations approach_revolt_do_nothing ' +
  'approach_revolt_distribute_amenities approach_revolt_crackdown survey_planet_order move_to_system_point_order ' +
  'upgrade_design_at_orbitable_fleet_order repair_fleet_order').split(' '));

function detailObject(value) {
  if (typeof value !== 'string') return value;
  try { return JSON.parse(value); } catch { return null; }
}

export function readings(t, name, result) {
  const rows = [];
  const label = (key, args) => t(`obs.${key}`, args);
  const term = key => known.has(key) ? label(key) : key;
  const ref = (key, id) => present(id) ? label(key) + ' #' + id : '';
  const join = (...values) => values.filter(present).join(' · ');
  const field = (key, value) => present(value) ? label(key) + ' ' + value : '';
  const add = (title, state, body, tone = '') => rows.push({title, state, body, tone});
  const data = name === 'run_python' ? result?.result : result;
  function occupation(d, date) {
    add(join(ref('colony',d.colony_id), ref('planet',d.planet_id)), label('occupied'),
      join(d.observed_game_date ?? date, ref('owner',d.owner_id), ref('controller',d.controller_id), label('constructionPaused')), 'danger');
  }
  function proposal(d) {
    if (!stages.has(d?.stage)) return;
    const name = d.target?.proposal;
    add(join(ref('country',d.target?.target_country_id), name && t(`gdip.operation.${name}`, {default:name})), label(d.stage),
      join(d.observed ?? d.witness?.date ?? d.submitted, ids(d.witness?.ids), d.run_id));
  }
  function revolt(d, date) {
    const remaining = d.estimated_months_at_last_rate;
    const change = d.last_month_progress;
    add(join(label('revolt'), ref('colony', d.colony_id), ref('planet', d.planet_id)),
      present(remaining) ? label(remaining === 1 ? 'month' : 'months', { n: remaining }) : term(d.approach),
      join(date, ref('situation', d.situation_id), field('progress',ratio(d.progress,d.final_stage_end)),
        field('lastMonth',change), present(remaining) ? term(d.approach) : '',
        field('options',list(d.approaches).map(term).join(' / '))), 'danger');
    const colony = d.colony;
    if (colony) add(label('staffing'), colony.jobs_complete === false ? label('partialJobs') : '',
      pairs(colony.workforce_raw));
    for (const [key, jobs] of Object.entries(d.no_current_stability_bonus || {})) {
      add(term(key), label('noBonus'), list(jobs).join(', '), 'danger');
    }
    for (const rule of list(d.progress_conditions)) {
      if (rule.condition === 'planet_garrison_strength' && rule.monthly_progress === 'subtract')
        add(label('relief'),label('garrison'),join(rule.operator ?? rule.comparator,rule.threshold));
    }
    for (const [key,rules] of Object.entries(d.approach_rules || {})) {
      if (list(rules).length) add(term(key),label('effects'),rules.join(' / '));
    }
  }
  function work(item, date) {
    const kind = item?.event_name ?? item?.name;
    date = item?.game_date ?? date;
    const d = detailObject(item?.detail);
    if (!d) return;
    if (kind === 'occupied_colony') return occupation(d, date);
    if (kind === 'review_proposal') return proposal(d);
    if (kind === 'resource_deficit') return add(join(label('deficit'), d.type),
      present(d.estimated_months_at_last_rate) ? label('months',{n:d.estimated_months_at_last_rate}) : date,
      join(date,field('progress',ratio(d.progress,d.final_stage_end)),label('defaultRisk')), 'danger');
    if (kind === 'front_blocked') return add(join(label('frontBlocked'),d.id),date,
      join(field('fleet',ids(d.fleets)),typeof d.blocked === 'string' ? d.blocked : '',label('relief')), 'danger');
    if (kind === 'planetary_revolt') return revolt(d, date);
    if (d.expire_date) return add(join(kind,ref('order',d.pending_action_id ?? d.resolution_id)),
      label('deadline',{date:d.expire_date}),date);

    if (!['civilian_under_attack','civilian_missing_after_battle','civilian_out_of_combat'].includes(kind)) return;
    const hulls = Object.entries(d.hitpoints || {}).map(([ship,hp]) =>
      '#' + ship + ' ' + hp + (hp < 0 ? ' (' + label('negative') + ')' : '')).join(' / ');
    const survivors = Object.entries(d.current_fleets || {}).map(([ship,fleet]) => '#' + ship + ' → #' + fleet).join(', ');
    add(join(ref('fleet', d.fleet_id), ref('system',d.system_id)), label(kind),
      join(item.game_date ?? date, field('missing',ids(d.missing_ship_ids)), field('survivors',survivors),
        field('hull',hulls), field('enemies',ids(d.hostile_fleet_ids)), d.evading ? label(kind === 'civilian_under_attack' ? 'evading' : 'evaded') : ''),
      kind === 'civilian_out_of_combat' ? '' : 'danger');
  }
  for (const item of list(result?.event_update?.new_work)) work(item, result.event_update.as_of);
  if (data?.event_update && data !== result) for (const item of list(data.event_update.new_work)) work(item, data.event_update.as_of);
  for (const item of list(data?.items)) work(item, data.game_date);
  if (name === 'cabinet_order') {
    for (const order of Array.isArray(data) ? data : [data]) {
      if (order?.id == null || !order.to) continue;
      const latest = order.latest ?? order.history?.at(-1);
      add(join(ref('directive',order.id), t(`role.${order.to}`)), term(order.state),
        join(latest?.date, latest?.text ?? order.text,field('replaces',ids(order.replaces))), order.state === 'blocked' ? 'danger' : '');
    }
  }
  if (!data || typeof data !== 'object') return rows;
  function missingFleet(fleet) {
    add(ref('fleet', fleet.fleet_id), label('mia'),
      join(ref('system',fleet.mia_from?.system_id),field('returnDate',fleet.return_date)), 'danger');
  }
  for (const fleet of list(data.fleets)) if (fleet.mia === true) missingFleet(fleet);
  for (const c of list(data.colonies)) if (c.occupied === true) occupation(c, data.game_date ?? data.date);
  for (const c of list(data.occupied_colonies)) occupation(c, data.game_date);
  if (data.coverage?.colony_id != null || data.coverage?.reused_rejections) {
    add(join(label('construction'),ref('colony',data.coverage.colony_id)),field('quoteTime',data.native_game_date),
      join(field('reused',data.coverage.reused_rejections),field('oldest',data.coverage.oldest_rejection_date)));
  }
  for (const ex of list(data.native_shortfalls?.examples))
    add(join(ref('colony',ex.colony),ex.building),label('shortfall'),pairs(ex.missing),'danger');
  if (data.refreshed_system_id != null) add(label('refreshedSystem',{id:data.refreshed_system_id}), data.game_date, '');
  if (data.status === 'capability_gap') for (const check of list(data.movement_checks)) {
    const target = check.arguments?.target;
    add(join(ref('fleet',target?.fleet_id),'→',ref('system',target?.destination_system_id)),
      label('routeUnknown'),join(label('checkMove'),check.tool));
  }
  if (data.proposal?.stage) proposal(data.proposal);
  if (data.status === 'archived' && data.external_reply_sent === false) add(label('diplomatic_mail_archived'),'',data.event_id);
  if (data.error === 'event_post_blocked_before_submission') add(label('notPosted'),'',data.run_id,'danger');
  if (data.schema === 'ogas.player_topbar.v1') {
    add(join(label('topbar'),ref('country',data.country_id)),data.game_date,
      join(field('alerts',data.alerts?.length),field('notifications',data.notifications?.length),
        list(data.alerts).map(key => label(key, {default:key})).join(' / ')));
  }
  function yard(y) {
    const title = join(label('yard'),ref('system',y.system_id),ref('base',y.starbase_index));
    if (y.pending_items?.length === 0) add(title, label('empty'), '');
    for (const ship of list(y.pending_items)) {
      add(join(title, term(ship.ship_size || ship.kind)), term(ship.queue_status ?? ship.stage),
        join(ref('order', ship.item_id),ref('design',ship.design_id),ref('ship',ship.ship_id),
          field('slot',ship.queue_position),field('parallel',ship.simultaneous),
          field('progress',ratio(ship.progress, ship.progress_needed))));
    }
  }
  for (const y of list(data.shipyards)) yard(y);
  for (const row of list(data.rows)) {
    const d = row?.details;
    if (!d) continue;
    if (present(d.native_game_date)) add(row.kind,field('quoteTime',d.native_game_date),ref('target',row.identity));
    switch (row.kind) {
      case 'shipyard_build_queue': yard(d); break;
      case 'shipyard_departure':
        add(join(ref('order',d.item_id),term(d.ship_size),ref('design',d.design_id)),term(d.stage),
          join(d.observed_on,ref('ship',d.ship_id),ref('fleet',d.fleet_id),field('possible',ids(d.new_ship_ids))));
        break;
      case 'fleet_order': {
        if (d.mia === true) { missingFleet(d); break; }
        const title = ref('fleet',d.fleet_id);
        const disabled = Object.keys(d.disabled_ships || {});
        if (disabled.length || d.disabled) {
          const reasons = disabled.map(id => join(ref('ship',id), d.disabled_ships[id] === 'disabled_by_event'
            ? label('disabledEvent') : d.disabled_ships[id]));
          add(title,label('disabled'),reasons.join(' / '),'danger');
        }
        for (const o of list(d.orders)) {
          const targets = Object.entries(o.references || {}).map(([key,id]) =>
            ['system','planet','ship','fleet','colony'].includes(key) ? ref(key,id) : key + ' #' + id);
          add(join(title,ref('order',o.order_id)),o.token === 'repair_fleet_order' ? label('repair') :
            o.token === 'upgrade_design_at_orbitable_fleet_order' ? label('ship_upgrade') : term(o.token),join(...targets,
            ref('system',o.coordinate?.system_id),o.station_class,field('progress',o.progress),
            o.can_reach === 'no' || o.can_reach === false ? label('unreachable') : ''));
        }
        for (const ship of list(d.ships)) if (ship.upgrade) {
          const u = ship.upgrade;
          add(join(title,ref('ship',ship.ship_id),label('ship_upgrade')),term(u.queue_status),
            join(ref('design',u.design_id),field('progress',ratio(u.progress,u.progress_needed))));
        }
        break;
      }
      case 'special_project': {
        const ship = d.affected_ship, rule = d.project_rule;
        add(join(ref('project',d.special_project_id),d.project_key),term(d.status),
          join(ref('ship',ship?.ship_id),ship?.disabled ? label('disabled') : '',ref('fleet',ship?.fleet_id),
            ref('system',ship?.system_id),ref('planet',ship?.origin_planet_id),
            field('requires',pairs(rule?.requirements)),field('days',rule?.days)));
        break;
      }
      case 'last_completed_special_project': add(label('lastProject'),d.key,''); break;
      case 'situation':
        if (d.type?.includes('revolt')) revolt({...d,situation_id:row.identity,planet_id:d.target?.id,colony_id:d.target?.colony_id});
        break;
      case 'set_situation_approach':
        add(ref('situation',d.target?.situation_id),term(d.target?.approach_key),
          d.eligible === true ? label('eligible') : d.eligible === false ? label('ineligible') : d.reason);
        break;
      case 'first_contact':
        add(ref('contact',row.identity),d.stage,join(field('clues',d.clues),field('nextRoll',d.days_left),ref('envoy',d.leader)));
        break;
      case 'system':
        for (const body of list(d.bodies)) if (body.terraforming) {
          const p = body.terraforming;
          add(ref('planet',body.planet_id),label(p.scripted ? 'scripted' : 'terraform'),join(p.planet_class,ratio(p.progress,p.total)));
        }
        break;
    }
  }
  for (const e of list(data.envoys)) {
    const loc = e.location;
    add(join(ref('envoy',e.leader_id),e.name),term(loc?.assignment ?? loc?.type),ref(loc?.type === 'empire' ? 'country' : loc?.type === 'spy_network' ? 'network' : 'target',loc?.object_id));
  }
  for (const net of list(data.spy_networks)) {
    add(join(ref('network',net.spy_network_id),ref('country',net.target_country_id)),
      net.staffed === true ? label('staffed') : net.staffed === false ? label('vacant') : '',
      join(ref('envoy',net.leader_id),field('posted',ids(net.posted_envoy_ids))));
  }
  for (const fed of list(data.federations)) {
    const title = ref('federation',fed.federation_id);
    add(title,label('laws'),pairs(fed.laws));
    if (fed.proposed_law || Object.keys(fed.proposed_law_votes || {}).length) {
      add(title,label('proposed'),join(fed.proposed_law,pairs(fed.proposed_law_votes)));
    }
    for (const delay of list(fed.vote_cooldowns)) add(title,label('cooldown'),pairs(delay));
  }
  for (const resolution of list(data.resolutions)) for (const f of list(resolution.favors)) {
    add(join(ref('resolution',resolution.resolution_id),ref('country',f.country_id)),label('favors'),
      join(field('available',f.available),field('borrowed',f.borrowed)));
  }
  for (const c of list(data.contacts)) {
    const borders = join(c.closed_to_us === true ? label('closedUs') : '',
      c.closed_to_them === true ? label('closedThem') : '');
    if (borders) add(join(ref('country',c.country_id),c.name),label('borders'),borders);
  }
  return rows;
}

export function departmentWork(t, items, compose) {
  if (!items?.length) return null;
  const rows = readings(t, 'work_stack', {items});
  const routines = items.filter(item => item.name === 'paused_routine');
  function orderState(order) {
    const result = order.receipt ? classifyExecution({raw_state:order.receipt})
      : classifyExecution({phase:order.status === 'unconfirmed' ? 'uncertain' : order.status});
    return result.phase === 'unknown' ? order.receipt || order.status : t(result.labelKey);
  }
  if (!rows.length && !routines.length) return null;
  return h('details', {class:'obs-report dept-work'},
    h('summary', {class:'small'}, t('obs.attention',{n:items.length})),
    h('div', {class:'dept-scroll'},rows.length ? reportRows(rows) : null,
      routines.map(({detail,game_date}) => h('article', {class:'obs-row danger'},
        h('b',null,detail.name + ' · v' + detail.revision),
        h('span',null,t('obs.routinePaused')),
        h('small',null,[game_date,detail.error].filter(present).join(' · ')),
        list(detail.orders).map(order => h('small',null,[order.action,orderState(order),order.run_id].filter(present).join(' · '))),
        h('button',{type:'button',class:'btn small',on:{click:()=>compose(t('obs.reviseDraft',{name:detail.name,rev:detail.revision}))}},t('obs.revise'))))));
}

function reportRows(rows) {
  return h('div', {class:'obs-list'}, rows.map(row =>
    h('article', {class:'obs-row ' + row.tone},
      h('b',null,row.title),h('span',null,row.state),row.body ? h('small',null,row.body) : null)));
}

export function recordDetails(t, record) {
  const rows = readings(t, '', {rows:[record]});
  return rows.length ? reportRows(rows) : null;
}

export function observationPanel(t, item, result) {
  const data = item.observation_preview ?? result;
  const rows = readings(t, item.name, data);
  if (!rows.length) return null;
  const date = data?.game_date ?? data?.result?.game_date ?? data?.event_update?.as_of;
  return h('section', {class:'obs-report'},
    h('header', null, h('strong', null, t(item.observation_preview ? 'obs.selected' : 'obs.reading')),
      date ? h('span', {class:'num'},date) : null),
    reportRows(rows));
}
