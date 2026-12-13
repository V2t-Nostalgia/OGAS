// Overview: the player's own empire. Four groups in a stable grid:
// brief (situation) · assets (economy/research/military/territory) · government · attention.
import { h, mount } from '../core/dom.js';
import { researchDisplay } from '../logic/research.js';
import { formatGameDate } from '../core/gamedate.js';
import { fmtNumber, fmtAgo, humanize } from '../core/format.js';
import { emphasisFor, splitResources, trend, monthsToDepletion, sortAttention, orderDepartments, sectionState } from '../logic/overview.js';
import { consoleEl, defList, sliceState, staleNote, stateBox, lamp, meter, roleLabel } from './ui.js';
import { splitForces } from '../logic/galaxy.js';
import { createGalaxyMap, surveyLabel } from './galaxymap.js';
import { icon } from './icons.js';

export function createOverviewPage(ctx) {
  const { t, store } = ctx;
  // Helm composition: instrument wings curve toward the player around the forward
  // viewport, where the empire's real known space floats above the holotable.
  const assets = consoleEl({ title: t('overview.assets'), cls: 'ov-assets' });
  let selectedSystem = null;
  let expanded = false;
  let useChart = false;
  let contactsSignature;
  let mapDetailSignature;
  let blockedSignature;
  const expansionButton = h('button', { type: 'button', class: 'icon-btn', 'aria-controls': 'overview-map',
    on: { click: () => setExpanded(!expanded) } }, icon('expand'));
  const chartButton = h('button', { type: 'button', class: 'icon-btn', hidden: true, 'aria-pressed': 'false',
    'aria-label': t('map.chart_toggle'), title: t('map.chart_toggle'),
    on: { click: () => { useChart = !useChart; renderProjection(); } } }, icon('globe'));
  const contacts = h('details', { class: 'more ov-chart-contacts', hidden: true },
    h('summary', null, t('map.unlocated_contacts')), h('ul', { class: 'small' }));
  const closeDetails = h('button', { type: 'button', class: 'btn small ghost',
    on: { click: () => { selectSystem(null); map.setSelected(null); map.el.focus(); } } }, t('map.close_details'));
  const detail = consoleEl({ title: t('mil.system'), cls: 'ov-map-detail', actions: closeDetails });
  detail.hidden = true;
  const map = createGalaxyMap(ctx, { onSelect: selectSystem, expansionButton, chartButton, ariaLabel: t('map.aria'),
    summaryHover: true, keepSelection: true, doubleClickZoom: true });
  const attn = consoleEl({ title: t('overview.attention'), cls: 'ov-attn' });
  const gov = consoleEl({ title: t('overview.government'), cls: 'ov-gov', actions: h('a', { href: '#/command', class: 'btn small ghost' }, t('overview.open_command')) });
  const caption = h('section', { class: 'ov-caption', 'aria-label': t('overview.brief') });
  const brief = { bodyEl: caption };
  const viewport = h('section', { class: 'ov-viewport', 'aria-label': t('overview.map') },
    h('div', { class: 'holo-plate', 'aria-hidden': 'true' }, h('div', { class: 'disc' }, h('i', { class: 'rings' }), h('i', { class: 'ticks' }))),
    h('div', { class: 'holo-beam', 'aria-hidden': 'true' }),
    h('div', { id: 'overview-map', class: 'ov-map' }, map.el, detail, contacts),
    caption);
  const grid = h('div', { class: 'helm ov-grid' },
    h('div', { class: 'wing left' }, assets),
    viewport,
    h('div', { class: 'wing right' }, attn, gov));
  const el = h('div', { class: 'page helm-page', id: 'page-overview' }, grid);
  setExpanded(false);

  function setExpanded(value) {
    expanded = value;
    grid.classList.toggle('map-expanded', value);
    const label = t(value ? 'map.collapse' : 'map.expand');
    expansionButton.setAttribute('aria-expanded', String(value));
    expansionButton.setAttribute('aria-label', label);
    expansionButton.title = label;
    mount(expansionButton, icon(value ? 'collapse' : 'expand'));
  }

  function selectSystem(id, event) {
    selectedSystem = id;
    // Leave the pointer on the map for the second click of a double-click.
    if (event) {
      const rect = map.el.getBoundingClientRect();
      detail.classList.toggle('above', event.clientY > rect.top + rect.height / 2);
    }
    renderMapDetail();
  }

  function renderProjection() {
    const chart = ctx.galaxy.chart;
    chartButton.hidden = !chart?.geometry;
    chartButton.setAttribute('aria-pressed', String(useChart && !!chart));
    const mapped = new Set((chart?.dynamic?.systems || []).filter(row => row.owner_country_id != null)
      .map(row => Number(row.owner_country_id)));
    const unlocated = ctx.galaxy.communications.filter(row => !mapped.has(Number(row.country_id)));
    contacts.hidden = !(useChart && chart && unlocated.length);
    const names = unlocated.map(row => row.name || t('game.unnamed_empire'));
    const signature = JSON.stringify(names);
    if (!contacts.hidden && contactsSignature !== signature) {
      contactsSignature = signature;
      mount(contacts.querySelector('ul'), names.map(name => h('li', null, name)));
    }
    map.useProjection(useChart && chart?.geometry ? chart : ctx.galaxy);
    renderMapDetail();
  }

  function renderMapDetail() {
    const galaxy = useChart && ctx.galaxy.chart?.geometry ? ctx.galaxy.chart : ctx.galaxy;
    const system = selectedSystem === null ? null : galaxy.system(selectedSystem);
    detail.hidden = !system;
    if (!system) return;
    if (system.charted_only) {
      const signature = JSON.stringify([ctx.i18n.locale, system]);
      if (signature === mapDetailSignature) return;
      mapDetailSignature = signature;
      mount(detail.bodyEl, system.name ? h('strong', { class: 'ov-map-system' }, system.name) : null,
        h('div', { class: 'small dim' }, t('map.charted_only')));
      return;
    }
    const state = galaxy.dyn(system.id) || {};
    const owner = state.owner_country_id == null ? null : galaxy.country(state.owner_country_id)?.name;
    const { fleets, stations } = splitForces((galaxy.dynamic?.fleets || []).filter((row) =>
      !row.hostile && row.system_id != null && Number(row.system_id) === system.id &&
      row.owner_country_id != null && Number(row.owner_country_id) === Number(ctx.identity.country_id)));
    const militaryHref = `#/military/system/${system.id}`;
    const hasMilitaryFleet = fleets.some(row => row.kind !== 'civilian');
    const signature = JSON.stringify([ctx.i18n.locale, system.id, system.name, owner, state.survey_status, state.colonies, state.starbase,
      fleets.map(row => row.name), stations.map(row => row.name), hasMilitaryFleet]);
    if (signature === mapDetailSignature) return;
    mapDetailSignature = signature;
    mount(detail.bodyEl,
      h('strong', { class: 'ov-map-system' }, system.name || t('map.unnamed_system')),
      h('div', { class: 'tiny dim' }, surveyLabel(t, state.survey_status)),
      defList([[t('map.owner'), owner || t('map.owner_unknown')],
        [t('map.colonies'), state.colonies || '—'], [t('map.starbase'), state.starbase ? t('common.yes') : '—']]),
      fleets.length ? h('p', { class: 'small' }, t('map.own_fleets'), ' · ',
        fleets.map((row) => row.name || t('map.unnamed_fleet')).join(', ')) : null,
      stations.length ? h('p', { class: 'small' }, t('map.stations'), ' · ',
        stations.map((row) => row.name || t('map.unnamed_station')).join(', ')) : null,
      h('div', { class: 'row wrap-row' },
        hasMilitaryFleet ? h('a', { class: 'btn small', href: militaryHref + '/fleets' }, t('map.view_fleets')) : null,
        h('a', { class: 'btn small ghost', href: militaryHref }, t('map.open_military'))));
  }

  function render() {
    const slice = store.get('overview');
    const ov = slice && slice.data;
    if (!ov) {
      const signature = JSON.stringify([ctx.i18n.locale, slice?.loading, slice?.error]);
      if (signature !== blockedSignature) {
        blockedSignature = signature;
        sigs.assets = sigs.gov = sigs.attention = null;
        for (const c of [assets, attn, gov]) mount(c.bodyEl, sliceState(t, slice, { what: t('overview.loading') }));
      }
    } else blockedSignature = null;
    renderBrief(ov, slice);
    if (!ov) return;
    const emph = emphasisFor(ov);
    grid.dataset.emphasis = emph;
    grid.dataset.posture = ov.posture || 'unknown';
    map.setEmphasis(emph === 'military');
    renderAssets(ov, emph, slice);
    renderGov(ov);
    renderAttention(ov);
  }

  // Content signatures per console: the observation timestamps in the overview
  // payload advance on every poll even when nothing visible changed, so a
  // whole-page rebuild per poll is guaranteed unless each block decides for
  // itself. Blocks rebuild only when their own inputs change.
  const sigs = { assets: null, gov: null, attention: null };
  function sigOf(...parts) { return parts.map((p) => JSON.stringify(p ?? null)).join('|'); }

  function renderBrief(ov, slice) {
    const link = store.get('link');
    const posture = ov ? ov.posture || 'unknown' : null;
    const obs = (ov && ov.observation) || {};
    const gv = (ov && ov.governance) || {};
    const wars = (ov && ov.wars) || [];
    // The caption carries the war posture pulse; rebuilding it every 15 s (or
    // on every unrelated store bump) restarts that animation. Rebuild only when
    // content inputs change; the relative-time text refreshes in place.
    const reason = link?.state === 'observing' ? link.reasons?.[0]?.detail || '' : '';
    const sig = sigOf(ctx.i18n.locale, posture, obs.error, obs.game_date, wars, gv,
      link?.state, reason, slice?.error?.message);
    if (sig === briefSig) { refreshBriefClock(obs); return; }
    briefSig = sig;
    const warText = !ov ? '—' : wars.length ? wars.map((w) => (w.opponents || []).map((o) => o.name || t('game.unnamed_empire')).join(', ')).join(' · ') : t('overview.no_wars');
    mount(caption,
      h('div', { class: `cap-posture ${posture || ''}` },
        h('span', { class: 'label' }, t('overview.posture')),
        h('span', { class: 'v' }, posture ? t(`posture.${posture}`) : '—')),
      h('div', { class: 'cap-main' },
        h('div', { class: 'cap-line' },
          h('span', { class: `cap-wars${wars.length ? ' hot' : ''}` }, wars.length ? t('overview.at_war_with', { names: warText }) : warText),
          h('span', { class: 'cap-obs' }, obs.error ? h('span', { class: 'refused' }, obs.error) : obs.observed_at ? t('overview.observed_at', { ago: fmtAgo(obs.observed_at, Date.now(), t), date: obs.game_date || '—' }) : '—')),
        h('div', { class: 'flagset' },
          flag(gv.governed ?? gv.delegated, t('overview.gov_governed'), t('overview.gov_not_governed')),
          flag(gv.autonomy_enabled, t('overview.gov_autonomy'), t('overview.gov_manual')),
          flag(gv.execution_authorized, t('overview.gov_exec'), t('overview.gov_no_exec')),
          link && link.state === 'observing' ? h('span', { class: 'flag warn', title: reason }, t('overview.no_native')) : null)),
      slice && !ov ? null : staleNote(t, slice));
  }
  let briefSig = null;

  // In-place clock refresh: only the relative-time text inside the caption,
  // never a rebuild of the posture or war elements.
  function refreshBriefClock(obs) {
    const span = caption.querySelector('.cap-obs');
    if (!span || obs.error) return;
    const text = obs.observed_at ? t('overview.observed_at', {
      ago: fmtAgo(obs.observed_at, Date.now(), t), date: obs.game_date || '—',
    }) : '—';
    if (span.textContent !== text) span.textContent = text;
  }

  function flag(v, on, off) {
    if (v === undefined || v === null) return h('span', { class: 'flag' }, `${on}: —`);
    return h('span', { class: `flag ${v ? 'on' : 'off'}` }, v ? on : off);
  }

  function sectionGuard(sec) {
    const s = sectionState(sec);
    if (s === 'missing') return stateBox('unavailable', null, t('overview.section_missing'));
    if (s === 'error') return stateBox('error', null, null, sec.error);
    if (s === 'unavailable') return stateBox('unavailable', null, t('overview.section_unavailable'));
    return null;
  }

  function renderAssets(ov, emph, slice) {
    const econ = ov.economy, res = ov.research, mil = ov.military, ter = ov.territory;
    const sig = sigOf(ctx.i18n.locale, econ, res, mil, ter, emph, slice.error && slice.error.message);
    if (sig === sigs.assets) return;
    sigs.assets = sig;
    const econEmph = emph !== 'military';
    const milEmph = emph === 'military';
    const econSec = h('section', { class: `asset-sec economy ${econEmph ? 'emph' : 'compact'}` },
      h('header', null, h('span', { class: 'label' }, t('overview.economy')),
        econ && econ.colonies !== undefined ? h('span', { class: 'tiny dim num' }, `${t('overview.colonies')} ${fmtNumber(econ.colonies)} · ${t('overview.pops')} ${fmtNumber(econ.pops)}`) : null),
      sectionGuard(econ) || economyBody(econ, econEmph));
    const resSec = h('section', { class: 'asset-sec research' },
      h('header', null, h('span', { class: 'label' }, t('overview.research')),
        econ && econ.research_total_monthly !== undefined && econ.research_total_monthly !== null ? h('span', { class: 'tiny dim num' }, `${fmtNumber(econ.research_total_monthly)} / ${t('overview.month')}`) : null),
      sectionGuard(res) || researchBody(res));
    const milSec = h('section', { class: `asset-sec military ${milEmph ? 'emph' : 'compact'}` },
      h('header', null, h('span', { class: 'label' }, t('overview.military')), h('a', { href: '#/military', class: 'tiny' }, t('overview.open_military'))),
      sectionGuard(mil) || militaryBody(mil, econ));
    const terSec = h('section', { class: 'asset-sec territory' },
      h('header', null, h('span', { class: 'label' }, t('overview.territory'))),
      ter ? h('div', { class: 'stat-row' },
        stat(t('overview.systems_owned'), ter.systems_owned), stat(t('overview.systems_known'), ter.systems_known),
        ter.systems_surveyed !== undefined ? stat(t('overview.systems_surveyed'), ter.systems_surveyed) : null,
        stat(t('overview.colonies'), ter.colonies), stat(t('overview.starbases'), ter.starbases)) : stateBox('unavailable', null, t('overview.section_missing')));
    // Stable order; emphasis only expands/compacts sections.
    mount(assets.bodyEl, staleNote(t, slice), econSec, resSec, milSec, terSec);
  }

  function stat(label, v) { return h('div', { class: 'stat' }, h('span', { class: 'label' }, label), h('span', { class: 'v' }, v === null || v === undefined ? '—' : fmtNumber(v))); }

  function economyBody(econ, expanded) {
    const { primary, strategic } = splitResources(econ.resources);
    const rows = (list) => list.map((r) => {
      const tr = trend(r.net_monthly);
      const dep = monthsToDepletion(r.stockpile, r.net_monthly);
      return h('div', { class: 'res', title: dep !== null ? t('overview.depletes', { n: Math.round(dep) }) : null },
        h('span', { class: 'k' }, t(`res.${r.key}`, { default: humanize(r.key) })),
        h('span', { class: 'v s' }, fmtNumber(r.stockpile)),
        h('span', { class: `n ${tr === 'unknown' ? 'dim' : tr}` }, r.net_monthly === null || r.net_monthly === undefined ? t('overview.net_unknown') : `${fmtNumber(r.net_monthly, { sign: true })}/${t('overview.mo')}${dep !== null && dep < 24 ? ` · ${t('overview.depletes_short', { n: Math.round(dep) })}` : ''}`));
    });
    const power = econ.power;
    return h('div', null,
      !primary.length && !strategic.length ? stateBox('empty', null, t('overview.no_resources')) : null,
      h('div', { class: 'res-grid' }, rows(primary)),
      expanded && strategic.length ? h('div', { class: 'res-grid', style: { marginTop: '.4rem' } }, rows(strategic)) : null,
      expanded && power ? h('div', { class: 'stat-row', style: { marginTop: '.5rem' } },
        stat(t('overview.power_eco'), power.economy_power), stat(t('overview.power_tech'), power.tech_power), stat(t('overview.power_mil'), power.military_power)) : null,
      (econ.notes || []).map((n) => h('div', { class: 'notice-line info' }, String(n))));
  }

  function researchBody(res) {
    const fields = res.fields || [];
    if (!fields.length) return stateBox('empty', null, t('overview.no_research'));
    return h('div', null, fields.map((f) => {
      const cur = researchDisplay(f);
      const technologyName = cur.status === 'selected' ? f.current?.technology_name : null;
      return h('div', { class: 'research-row' },
        h('span', { class: 'label' }, t(`area.${f.area}`, { default: humanize(f.area) })),
        h('span', { class: 'ellipsis', title: technologyName || '' },
          `${t(`research.slot.${cur.status}`)}${technologyName ? ` · ${technologyName}` : ''}`),
        // progress_points are raw accumulated points (no total cost in the save): no percentage bar.
        h('span', { class: 'num tiny dim', title: t('overview.points_hint') },
          t('research.amount', { value: cur.progress === null ? t('common.unknown') : fmtNumber(cur.progress) }),
          ` · ${t('research.reserve', { value: cur.reserve === null ? t('common.unknown') : fmtNumber(cur.reserve) })}`,
          ` · ${t('research.started', { value: cur.started ? formatGameDate(cur.started) : t('common.unknown') })}`,
          f.monthly_output !== undefined && f.monthly_output !== null ? ` · +${fmtNumber(f.monthly_output)}/${t('overview.mo')}` : '',
          f.auto_researching ? ` · ${t('overview.auto')}` : ''));
    }));
  }

  function militaryBody(mil, econ) {
    const fleets = (mil.fleets || []).filter((f) => f.kind !== 'civilian');
    return h('div', null,
      h('div', { class: 'stat-row' }, stat(t('overview.fleets'), mil.fleet_count), stat(t('overview.mil_power'), mil.military_power ?? (econ && econ.power && econ.power.military_power))),
      h('div', { class: 'fleet-list', style: { marginTop: '.4rem' } },
        fleets.length ? fleets.slice(0, 12).map((f) => h('div', { class: 'fleet-row' },
          h('span', { class: 'ellipsis' }, f.name || t('map.unnamed_fleet'), h('span', { class: 'dim tiny' }, ` · ${f.system_name || t('map.unnamed_system')}`),
            f.in_combat ? h('span', { class: 'tier t-alert', style: { marginLeft: '.4rem' } }, t('overview.in_combat')) : null,
            f.needs_repair ? h('span', { class: 'tier t-caution', style: { marginLeft: '.4rem' } }, t('overview.needs_repair')) : null),
          h('span', { class: 'num tiny' }, `${fmtNumber(f.ships)} ${t('overview.ships')}`),
          h('span', { class: 'num' }, fmtNumber(f.power)))) : h('div', { class: 'dim small' }, t('overview.no_fleets'))));
  }

  function renderGov(ov) {
    const depts = orderDepartments(ov.departments);
    const sig = sigOf(ctx.i18n.locale, depts);
    if (sig === sigs.gov) { refreshGovClocks(); return; }
    sigs.gov = sig;
    if (!depts.length) { mount(gov.bodyEl, stateBox('empty', null, t('overview.no_departments'))); return; }
    mount(gov.bodyEl, depts.map((d) => {
      const plan = d.active_plan;
      return h('div', { class: 'dept' },
        lamp(d.state, t(`dept.state.${d.state}`, { default: d.state })),
        h('div', { class: 'col', style: { gap: '0' } },
          h('span', { class: 'nm' }, roleLabel(t, d.role)),
          h('span', { class: 'md' }, d.kind === 'deterministic' ? t('dept.deterministic') : d.model || t('dept.no_model'))),
        h('span', { class: 'tiny dim' }, t(`dept.state.${d.state}`, { default: d.state }), d.last_activity_at ? ` · ${fmtAgo(d.last_activity_at, Date.now(), t)}` : ''),
        plan ? h('div', { class: 'plan' }, h('span', { class: 'ellipsis' }, plan.title || plan.plan_id), h('span', { class: 'num' }, `${plan.done ?? 0}/${plan.total ?? 0}`), meter(plan.total ? plan.done / plan.total : 0, plan.total && plan.done === plan.total ? 'ok' : '')) : null,
        d.error ? h('div', { class: 'plan' }, h('span', { style: { color: 'var(--alert)' } }, d.error)) : null);
    }));
  }

  // Department "last activity" ages in place: only the tiny time text changes,
  // never the department row or its lamp.
  function refreshGovClocks() {
    const ov = store.get('overview').data;
    if (!ov) return;
    const depts = orderDepartments(ov.departments);
    const spans = gov.bodyEl.querySelectorAll('.dept .tiny.dim');
    depts.forEach((d, i) => {
      const span = spans[i];
      if (!span) return;
      span.textContent = `${t(`dept.state.${d.state}`, { default: d.state })}${d.last_activity_at ? ` · ${fmtAgo(d.last_activity_at, Date.now(), t)}` : ''}`;
    });
  }

  function renderAttention(ov) {
    const items = sortAttention(ov.attention);
    const sig = sigOf(ctx.i18n.locale, items);
    if (sig === sigs.attention) return;
    sigs.attention = sig;
    if (!items.length) { mount(attn.bodyEl, stateBox('empty', t('overview.attn_clear_head'), t('overview.attn_clear'))); return; }
    mount(attn.bodyEl, items.map((a) => h('button', { type: 'button', class: 'attn-item', on: { click: () => { ctx.sound.play('tap'); ctx.navigate(a.route ? `#/${a.route === 'events' ? 'events' : a.route}` : '#/events'); } } },
      lamp(a.severity), h('span', { class: 'ttl' }, a.title || a.kind), h('span', { class: 'det' }, a.detail || '', a.route ? ` → ${t(`nav.${a.route}`, { default: a.route })}` : ''))));
  }

  grid.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && expanded) { setExpanded(false); expansionButton.focus(); }
  });
  const unsubs = [store.on('overview', render), store.on('galaxy', renderProjection),
    store.on('link', () => renderBrief(store.get('overview').data, store.get('overview')))];
  render();
  renderProjection();
  const timer = setInterval(() => renderBrief(store.get('overview').data, store.get('overview')), 15000);

  return { el, onShow() { map.redraw(); }, destroy() { unsubs.forEach((u) => u()); clearInterval(timer); map.destroy(); } };
}
