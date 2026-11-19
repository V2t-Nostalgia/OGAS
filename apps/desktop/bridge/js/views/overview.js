// Overview: the player's own empire. Four groups in a stable grid:
// brief (situation) · assets (economy/research/military/territory) · government · attention.
import { h, mount } from '../core/dom.js';
import { researchDisplay } from '../logic/research.js';
import { formatGameDate } from '../core/gamedate.js';
import { fmtNumber, fmtAgo, humanize } from '../core/format.js';
import { emphasisFor, splitResources, trend, monthsToDepletion, sortAttention, orderDepartments, sectionState } from '../logic/overview.js';
import { consoleEl, sliceState, staleNote, stateBox, lamp, meter, roleLabel } from './ui.js';
import { createGalaxyMap } from './galaxymap.js';

export function createOverviewPage(ctx) {
  const { t, store } = ctx;
  // Helm composition: instrument wings curve toward the player around the forward
  // viewport, where the empire's real known space floats above the holotable.
  const assets = consoleEl({ title: t('overview.assets'), cls: 'ov-assets' });
  const map = createGalaxyMap(ctx, { onSelect: () => {}, ariaLabel: t('map.aria') });
  const attn = consoleEl({ title: t('overview.attention'), cls: 'ov-attn' });
  const gov = consoleEl({ title: t('overview.government'), cls: 'ov-gov', actions: h('a', { href: '#/command', class: 'btn small ghost' }, t('overview.open_command')) });
  const caption = h('section', { class: 'ov-caption', 'aria-label': t('overview.brief') });
  const brief = { bodyEl: caption };
  const viewport = h('section', { class: 'ov-viewport', 'aria-label': t('overview.map') },
    h('div', { class: 'holo-plate', 'aria-hidden': 'true' }, h('div', { class: 'disc' }, h('i', { class: 'rings' }), h('i', { class: 'ticks' }))),
    h('div', { class: 'holo-beam', 'aria-hidden': 'true' }),
    h('div', { class: 'ov-map' }, map.el),
    caption);
  const grid = h('div', { class: 'helm ov-grid' },
    h('div', { class: 'wing left' }, assets),
    viewport,
    h('div', { class: 'wing right' }, attn, gov));
  const el = h('div', { class: 'page helm-page', id: 'page-overview' }, grid);

  function render() {
    const slice = store.get('overview');
    const ov = slice && slice.data;
    const blocked = sliceState(t, slice, { what: t('overview.loading') });
    for (const c of [assets, attn, gov]) if (blocked) mount(c.bodyEl, blocked);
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

  function renderBrief(ov, slice) {
    const link = store.get('link');
    const posture = ov ? ov.posture || 'unknown' : null;
    const obs = (ov && ov.observation) || {};
    const gv = (ov && ov.governance) || {};
    const wars = (ov && ov.wars) || [];
    const warText = !ov ? '—' : wars.length ? wars.map((w) => (w.opponents || []).map((o) => o.name || `#${o.country_id}`).join(', ')).join(' · ') : t('overview.no_wars');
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
          link && link.state === 'observing' ? h('span', { class: 'flag warn', title: (link.reasons[0] && link.reasons[0].detail) || '' }, t('overview.no_native')) : null)),
      slice && !ov ? null : staleNote(t, slice));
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
      return h('div', { class: 'research-row' },
        h('span', { class: 'label' }, t(`area.${f.area}`, { default: humanize(f.area) })),
        h('span', { class: 'ellipsis', title: cur.technology || '' },
          `${t(`research.slot.${cur.status}`)}${cur.technology ? ` · ${humanize(cur.technology.replace(/^tech_/, ''))}` : ''}`),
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
          h('span', { class: 'ellipsis' }, f.name || `#${f.fleet_id}`, h('span', { class: 'dim tiny' }, ` · ${f.system_name || (f.system_id !== null && f.system_id !== undefined ? '#' + f.system_id : '—')}`),
            f.in_combat ? h('span', { class: 'tier t-alert', style: { marginLeft: '.4rem' } }, t('overview.in_combat')) : null,
            f.needs_repair ? h('span', { class: 'tier t-caution', style: { marginLeft: '.4rem' } }, t('overview.needs_repair')) : null),
          h('span', { class: 'num tiny' }, `${fmtNumber(f.ships)} ${t('overview.ships')}`),
          h('span', { class: 'num' }, fmtNumber(f.power)))) : h('div', { class: 'dim small' }, t('overview.no_fleets'))));
  }

  function renderGov(ov) {
    const depts = orderDepartments(ov.departments);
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

  function renderAttention(ov) {
    const items = sortAttention(ov.attention);
    if (!items.length) { mount(attn.bodyEl, stateBox('empty', t('overview.attn_clear_head'), t('overview.attn_clear'))); return; }
    mount(attn.bodyEl, items.map((a) => h('button', { type: 'button', class: 'attn-item', on: { click: () => { ctx.sound.play('tap'); ctx.navigate(a.route ? `#/${a.route === 'events' ? 'events' : a.route}` : '#/events'); } } },
      lamp(a.severity), h('span', { class: 'ttl' }, a.title || a.kind), h('span', { class: 'det' }, a.detail || '', a.route ? ` → ${t(`nav.${a.route}`, { default: a.route })}` : ''))));
  }

  const unsubs = [store.on('overview', render), store.on('link', () => renderBrief(store.get('overview').data, store.get('overview')))];
  render();
  const timer = setInterval(() => renderBrief(store.get('overview').data, store.get('overview')), 15000);

  return { el, onShow() { map.redraw(); }, destroy() { unsubs.forEach((u) => u()); clearInterval(timer); map.destroy(); } };
}
