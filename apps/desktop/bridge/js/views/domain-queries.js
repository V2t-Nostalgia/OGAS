import { recordDetails } from './observation-panel.js';
import { h, mount } from '../core/dom.js';
import { detailToggle } from './ui.js';

import { desktopActionLabel } from '../logic/execution.js';

export function domainPanel(ctx, execution) {
  const t = ctx.t;
  const text = key => t(`domain.${key}`);
  const actionLabel = action => desktopActionLabel(t, execution, action, ctx.i18n.locale, action.replaceAll('_', ' '));
  const titleOf = key => t(`domain.field.${key}`, { default: key.replaceAll('_', ' ') });
  const label = (caption, input) => h('label', { class: 'stack' }, h('span', { class: 'small' }, caption), input);
  const query = h('select', { on: { change: reset } });
  const mode = h('select', { on: { change: switchMode } });
  const search = h('input', { type: 'search', maxLength: 120, on: { input: switchMode } });
  const criteria = h('input', { on: { input: switchMode }, placeholder: text('example') + ' ' + JSON.stringify({ planet_id: 3 }) });
  const filters = label(text('filter'), criteria);
  const saved = label(text('search'), search);
  const result = h('section', { 'aria-live': 'polite', class: 'stack' });
  const submit = h('button', { type: 'submit', class: 'btn primary' }, text('inspect'));
  const form = h('form', { class: 'stack', on: { submit: e => { e.preventDefault(); read(0); } } },
    label(text('subject'), query), label(text('mode'), mode), saved, filters, submit);
  const el = h('div', { class: 'stack' }, h('p', { class: 'dim small' }, text('scope')), form, result);
  let directory = [], epoch = 0;
  const note = message => h('div', { class: 'small dim' }, message);
  function reset() {
    const row = directory.find(d => d.key === query.value);
    mount(mode, h('option', { value: '' }, text('saved')),
      ...(row?.actions || []).map(action => h('option', { value: action },
        text('live') + ' · ' + actionLabel(action))));
    mode.value = '';
    search.value = '';
    criteria.value = '';
    switchMode();
  }
  function switchMode() {
    epoch++;
    submit.disabled = false;
    filters.hidden = !mode.value;
    saved.hidden = !!mode.value;
    mount(result);
  }
  async function read(offset) {
    const ticket = ++epoch;
    const req = { key: query.value, limit: 8 };
    if (mode.value) {
      req.action = mode.value;
      if (criteria.value.trim()) {
        try {
          req.where = JSON.parse(criteria.value);
          if (!req.where || typeof req.where !== 'object' || Array.isArray(req.where)) {
            mount(result, note(text('invalid')));
            return;
          }
        }
        catch { mount(result, note(text('invalid'))); return; }
      }
    } else Object.assign(req, { offset, search: search.value.trim() });
    submit.disabled = true;
    mount(result, note(text('loading')));
    const res = await ctx.api.post('bridge/domain-queries', req);
    if (ticket !== epoch) return;
    submit.disabled = false;
    if (!res.ok || String(res.data.country_id) !== String(ctx.identity.country_id)) {
      mount(result, note(res.error?.message || text('unavailable')));
      return;
    }
    const r = res.data;
    const live = r.source === 'engine';
    const page = (key, index) => h('button', { type: 'button', class: 'btn', on: { click: () => read(index) } }, text(key));
    const cards = r.rows.map(({ kind, identity, details }) => {
      const reading = recordDetails(t, {kind,identity,details});
      const title = details.name || details.display_name || details.type || details.government_key || details.component_set;
      const facts = Object.entries(details).filter(([k, v]) =>
        !['eligible', 'native_command_valid', 'reason', 'source', 'stat_basis', 'effective_fee_percent', 'fee_fixed'].includes(k) && v != null && typeof v !== 'object').slice(0, 6);
      return h('article', { class: 'exec-wrap' },
        h('b', null, [typeof title === 'string' ? title : null, live ? actionLabel(kind) : titleOf(kind), identity].filter(x => x != null && x !== '').join(' · ')),
        live && note(text(details.eligible == null ? 'unknown' : details.eligible ? 'allowed' : 'denied')),
        details.eligible !== true && details.reason && note(details.reason === 'template_editor_availability_unknown'
          ? text('templateUnknown') : details.reason === 'native_is_valid_false_unclassified'
          ? text('noReason') : details.reason.replace(/\u0011./g, '').replace(/\u0013trigger_no\u0013/g, '')
            .replace(/[\u0013|]/g, ' ').trim()),
        details.target && note(Object.entries(details.target).map(([k, v]) => titleOf(k) + ' ' + v).join(' · ')),
        details.effective_fee_percent != null && note(text('fee') + ' ' +
          details.effective_fee_percent.toLocaleString(ctx.i18n.locale, { maximumFractionDigits: 5 }) + '%'),
        details.weapon_stats && note(text('baseStats')),
        details.price && note(text('cost') + ' ' + JSON.stringify(details.price)),
        reading,
        !reading && facts.length > 0 && note(facts.map(([k, v]) => titleOf(k) + ' ' + v).join(' · ')),
        detailToggle(t, details));
    });
    const source = live ? 'live' : r.source === 'running_game_and_rules' ? 'running' : 'saved';
    const stamps = Object.entries(r.read_sources || {}).filter(([, stamp]) => stamp?.game_date && stamp.game_date !== r.game_date);
    mount(result, note([r.game_date, text(source), r.coverage?.total].filter(v => v != null).join(' · ')),
      r.refreshed_system_id != null && note(t('obs.refreshedSystem',{id:r.refreshed_system_id})),
      stamps.length > 0 && note(text('otherDates') + ' · ' + stamps.map(([key,s]) => key + ' ' + s.game_date).join(' / ')),
      r.status === 'unavailable' ? note(text('unavailable') + ' · ' + r.reason) :
        !cards.length && note(text('empty')),
      live && note(text('bounded')), ...cards,
      !live && offset > 0 && page('back', Math.max(0, offset - 8)),
      !live && r.coverage?.has_more && page('next', offset + 8));
  }
  async function init() {
    submit.disabled = true;
    const reply = await ctx.api.get('bridge/domain-queries');
    if (!reply.ok) { mount(result, note(reply.error?.message || text('unavailable'))); return; }
    directory = reply.data.queries;
    mount(query, ...directory.map(d => h('option', { value: d.key },
      ctx.i18n.locale.startsWith('zh') ? d.zh : d.en)));
    if (directory.length) query.value = directory[0].key;
    reset();
  }
  init();
  return el;
}
