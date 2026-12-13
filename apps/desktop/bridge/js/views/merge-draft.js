import { h, mount } from '../core/dom.js';

// Names come from the player's map. This is a message draft, not an executable quote.
function own(ctx) {
  return (ctx.galaxy?.dynamic?.fleets || []).filter(f => !f.hostile && f.owner_country_id === ctx.identity.country_id);
}

function label(f, id) {
  return f?.name ? `${f.name} (#${id})` : `#${id}`;
}

export function mergeResult(ctx, save) {
  const id = save?.surviving_fleet_id;
  const pair = [save?.expected?.fleet_id, save?.expected?.other_fleet_id];
  if (save?.verified !== true || !pair.every(Number.isInteger) || !pair.includes(id)) return null;
  const fleets = own(ctx);
  const describe = key => {
    const f = fleets.find(row => row.fleet_id === key);
    const counts = ['before', 'after'].map(stage => save.participant_ship_counts?.[key]?.[stage]
      ?? save.observed?.[stage]?.fleets?.[key]?.ships?.length);
    return counts.every(Number.isInteger)
      ? ctx.t('merge.ships', { fleet: label(f, key), before: counts[0], after: counts[1] })
      : label(f, key);
  };
  return ctx.t('merge.result', { survivor: label(fleets.find(f => f.fleet_id === id), id),
    first: describe(pair[0]), second: describe(pair[1]) });
}

export function createMergeDraft(ctx, insert) {
  const { t, store } = ctx;
  const choices = () => own(ctx).filter(f => ['shipclass_military', 'shipclass_transport'].includes(f.ship_class)
    && f.movement === 'move_idle' && f.ships > 0 && f.system_id != null);
  const field = key => h('select', { 'aria-label': t(key), on: { change: refresh } });
  const first = field('merge.first');
  const second = field('merge.second');
  const note = h('span', { class: 'tiny dim', role: 'status' });
  const add = h('button', { type: 'button', class: 'btn small', on: { click: () => {
    const message = refresh();
    if (!message) return;
    insert(message);
    el.open = false;
  } } }, t('merge.insert'));
  const el = h('details', { class: 'more' }, h('summary', null, t('merge.title')),
    h('div', { class: 'row wrap-row' }, first, second, add), note);
  const signatures = new Map();
  function options(select, rows, key) {
    const items = rows.map(f => [String(f.fleet_id), label(f, f.fleet_id)]);
    const signature = JSON.stringify(items);
    if (signatures.get(select) !== signature) {
      const previous = select.value;
      mount(select, h('option', { value: '' }, t(key)), items.map(([value, text]) => h('option', { value }, text)));
      select.value = items.some(([id]) => id === previous) ? previous : '';
      signatures.set(select, signature);
    }
    return rows.find(f => String(f.fleet_id) === select.value);
  }
  function refresh() {
    const available = store.get('status').data?.session?.desktop_execution?.actions?.some(a => a.action_type === 'merge_fleets');
    el.hidden = !active || !available;
    if (el.hidden) return null;
    const rows = choices();
    const a = options(first, rows, 'merge.first');
    const others = a ? rows.filter(b => b.fleet_id !== a.fleet_id && b.system_id === a.system_id
      && b.ship_class === a.ship_class) : [];
    const b = options(second, others, 'merge.second');
    const message = a && b && t('merge.message', { first: label(a, a.fleet_id), second: label(b, b.fleet_id) });
    const tooLong = message && message.length > remaining;
    const reason = !rows.length ? 'merge.empty' : a && !others.length ? 'merge.no_peer'
      : !ready ? 'merge.check_chat' : tooLong ? 'merge.long' : 'merge.help';
    if (note.textContent !== t(reason)) note.textContent = t(reason);
    second.disabled = !others.length;
    add.disabled = !ready || !message || !!tooLong;
    return add.disabled ? null : message;
  }
  let active = false;
  let ready = false;
  let remaining = 0;
  return { el, update(show, enabled, draft, limit) {
    active = show;
    ready = enabled;
    remaining = limit - draft.length - (draft ? 1 : 0);
    refresh();
  } };
}
