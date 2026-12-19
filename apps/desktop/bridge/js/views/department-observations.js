// Query evidence is independent of the PlanBook. A read may yield no plan.
import { recordDetails } from './observation-panel.js';
import { h } from '../core/dom.js';
import { detailToggle } from './ui.js';

export function scopedObservations(jobs, identity) {
  return (jobs || []).filter(job => job.session_id === identity.session_id &&
    String(job.country_id) === String(identity.country_id))
    .flatMap(job => job.result?.department_observations || [])
    .filter(row => String(row.country_id) === String(identity.country_id)).reverse();
}

export function departmentObservations(t, records) {
  if (!records.length) return null;
  const label = (key, vars) => t(`observed.${key}`, vars);
  const note = text => h('div', { class: 'small dim' }, text);
  const row = (...contents) => h('div', { class: 'exec-wrap' }, ...contents);
  const text = value => value == null ? label('unknown') : String(value);
  const factKinds = new Set(['government', 'agenda', 'tradition_adoptions', 'edict_state', 'sector',
    'leader', 'anomaly', 'special_project', 'fleet_navigation', 'visible_bypass', 'orbit_target',
    'default_fleet_automation', 'army', 'ship_design', 'ship_component', 'planet_army_settings',
    'family_observation_status', 'species_rights', 'megastructure']);
  const source = value => {
    if (!value || typeof value !== 'object') return label('snapshot');
    const origin = value.source === 'save' ? label('snapshot') : value.source;
    return [origin, value.game_date].filter(Boolean).join(' · ') || label('unknown');
  };

  function menu(r) {
    return [note(label('contact', { id: r.target_country_id })),
      note(label('no_quote')), !r.can_open && note(label('closed')), r.reason_text && note(r.reason_text),
      r.items?.map(item => row(h('b', null, item.action_key),
        note(label(!item.possible ? 'impossible' : item.enabled ? 'enabled' : 'disabled')),
        item.reason_text && h('div', { class: 'verbatim small' }, item.reason_text)))];
  }

  function topbar(r) {
    const attached = r.notifications.some(n => n.widget_attached == null)
      ? label('unknown') : r.notifications.filter(n => n.widget_attached).length;
    return [note(label('counts', { attached, total: r.notifications.length, alerts: r.alerts?.length ?? label('unknown') })),
      ...r.notifications.map(n => row(n.type_key, note(label(n.widget_attached == null ? 'unknown' : n.widget_attached ? 'attached' : 'unattached')))),
      ...(r.alerts || []).map(key => row(t(`obs.${key}`, {default:label('alert')}), note(key)))];
  }

  function saved(r) {
    return [note(label('saved')), r.coverage?.has_more && note(label('partial')),
      r.rows?.length === 0 && note(label('empty')),
      r.rows?.map((values, i) => {
        const fields = Object.fromEntries(r.columns.map((key, j) => [key, values[j]]));
        const d = fields.details || {};
        const mission = ['saved_selected_key', 'saved_text'].includes(d.mission_status);
        const kind = factKinds.has(fields.kind) ? label(fields.kind) : fields.kind;
        const provenance = fields.provenance ?? r.row_sources?.[i];
        const engine = fields.current_engine;
        const display = engine && typeof engine === 'object'
          ? label(Object.values(engine).some(v => v != null) ? 'see_detail' : 'unknown') : text(engine);
        return row(h('b', null, [kind, fields.identity ?? d.fleet_id ?? fields.fleet_id].filter(x => x != null).join(' · ')),
          recordDetails(t, fields),
          'mission_status' in d && note(label('mission', { key: text(mission ? d.mission_key : null) })),
          'timeout_days_left_recorded' in d && note(label('timeout', { days: text(d.timeout_days_left_recorded) })),
          note(label('source', { source: source(provenance) })),
          'current_engine' in fields && note(label('engine', { value: display })),
          detailToggle(t, { ...fields, row_source: r.row_sources?.[i] }));
      }), r.groups && detailToggle(t, { group_by: r.group_by, groups: r.groups })];
  }

  return h('section', { class: 'dept-observations' }, h('h3', null, label('heading')),
    records.map(r => {
      const kind = r.schema === 'ogas.diplomatic_menu.v1' ? 'menu' :
        r.schema === 'ogas.player_topbar.v1' ? 'topbar' : r.dataset;
      return h('details', { class: 'more' },
        h('summary', null, label(kind), ' · ', r.game_date),
        r.status === 'unavailable' ? note(label('unavailable')) :
          kind === 'menu' ? menu(r) : kind === 'topbar' ? topbar(r) : saved(r),
        detailToggle(t, { country_id: r.country_id, snapshot_id: r.snapshot_id, coverage: r.coverage }));
    }));
}
