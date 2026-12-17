// Shared bridge components: consoles, honest states, tier chips, form widgets.
import { h, mount } from '../core/dom.js';
import { TIER_GLYPH } from '../logic/execution.js';
import { parseGameDate, DAYS_PER_MONTH, MONTHS_PER_YEAR } from '../core/gamedate.js';

export function consoleEl({ title, aside, cls = '', actions = null, body, bodyCls = '', id = null, headExtra = null }) {
  const bodyEl = h('div', { class: `console-body ${bodyCls}` }, body || null);
  const el = h('section', { class: `console ${cls}`, id, 'aria-label': typeof title === 'string' ? title : null },
    title ? h('header', { class: 'console-head' }, h('h2', null, title), headExtra, h('span', { class: 'spacer' }), aside ? h('span', { class: 'aside' }, aside) : null, actions) : null,
    bodyEl);
  el.bodyEl = bodyEl;
  return el;
}

export function stateBox(kind, head, text, verbatim = null, actions = null) {
  return h('div', { class: `state ${kind}`, role: kind === 'error' ? 'alert' : 'status' },
    head ? h('div', { class: 'head' }, head) : null,
    text ? h('div', null, text) : null,
    verbatim ? h('div', { class: 'verbatim' }, verbatim) : null,
    actions);
}

// Honest state for a data slice. Returns an element when the slice cannot be shown, else null.
export function sliceState(t, slice, { emptyCheck = null, emptyText = null, what = '' } = {}) {
  if (!slice) return stateBox('loading', t('state.loading'), what);
  if (!slice.data) {
    if (slice.error) return errorState(t, slice.error, what);
    return stateBox('loading', t('state.loading'), what || t('state.loading_hint'));
  }
  if (emptyCheck && emptyCheck(slice.data)) return stateBox('empty', null, emptyText || t('state.empty'));
  return null;
}

export function errorState(t, error, what = '') {
  if (!error) return null;
  if (error.kind === 'unavailable') return stateBox('unavailable', t('state.unavailable'), what || t('state.unavailable_hint'), error.message);
  if (error.kind === 'transport' || error.kind === 'no_bridge') return stateBox('warn', t('state.unreachable'), what, error.message);
  return stateBox('error', t('state.error'), what, error.message);
}

// A staleness note when a slice has data but the latest refresh failed.
export function staleNote(t, slice) {
  if (!slice || !slice.data || !slice.error) return null;
  return h('div', { class: 'notice-line' }, `${t('state.stale')}: ${slice.error.message}`);
}

export function tierChip(t, tier, labelKey = null, extra = null) {
  return h('span', { class: `tier t-${tier}` }, h('span', { class: 'g' }, TIER_GLYPH[tier] || '·'), t(labelKey || `tier.${tier}`), extra ? ` ${extra}` : null);
}

export function lamp(cls, title = null) { return h('span', { class: `lamp ${cls || ''}`, title, role: title ? 'img' : null, 'aria-label': title }); }

export function meter(frac, cls = '') {
  const pct = Math.max(0, Math.min(1, Number(frac) || 0)) * 100;
  return h('div', { class: `meter ${cls}`, role: 'progressbar', 'aria-valuenow': Math.round(pct), 'aria-valuemin': 0, 'aria-valuemax': 100 }, h('i', { style: { width: `${pct}%` } }));
}

export function field(label, control, { help = null, err = null, cls = '' } = {}) {
  return h('label', { class: `field ${cls}` }, h('span', null, label), control, help ? h('span', { class: 'help' }, help) : null, err ? h('span', { class: 'err' }, err) : null);
}

export function select(options, value, onChange, attrs = {}) {
  const el = h('select', { ...attrs, on: { change: (e) => onChange(e.target.value) } },
    options.map(([v, label]) => h('option', { value: v, selected: String(v) === String(value) }, label)));
  return el;
}

export function check(label, checked, onChange, { disabled = false, help = null, name = null } = {}) {
  return h('label', { class: `check${disabled ? ' disabled' : ''}` },
    h('input', { type: 'checkbox', name, checked: !!checked, disabled, on: { change: (e) => onChange(e.target.checked) } }),
    h('span', null, label, help ? h('span', { class: 'dim small' }, ` — ${help}`) : null));
}

export function seg(options, value, onChange, { label = null } = {}) {
  return h('div', { class: 'seg', role: 'group', 'aria-label': label },
    options.map(([v, l]) => h('button', { type: 'button', 'aria-pressed': String(v === value), on: { click: () => onChange(v) } }, l)));
}

// GameDate picker → calls onChange({year, month, day}|null)
export function gameDatePicker(t, value, onChange, { minYear = 2200 } = {}) {
  const p = parseGameDate(value) || null;
  const state = p ? { ...p } : { year: '', month: 1, day: 1 };
  const emit = () => onChange(Number.isInteger(Number(state.year)) && String(state.year) !== '' ? { year: Number(state.year), month: Number(state.month), day: Number(state.day) } : null);
  const y = h('input', { type: 'number', min: minYear - 1000, max: 99999, value: state.year, placeholder: t('date.year'), 'aria-label': t('date.year'), on: { input: (e) => { state.year = e.target.value; emit(); } } });
  const m = h('select', { 'aria-label': t('date.month'), on: { change: (e) => { state.month = Number(e.target.value); emit(); } } },
    Array.from({ length: MONTHS_PER_YEAR }, (_, i) => h('option', { value: i + 1, selected: state.month === i + 1 }, String(i + 1).padStart(2, '0'))));
  const d = h('select', { 'aria-label': t('date.day'), on: { change: (e) => { state.day = Number(e.target.value); emit(); } } },
    Array.from({ length: DAYS_PER_MONTH }, (_, i) => h('option', { value: i + 1, selected: state.day === i + 1 }, String(i + 1).padStart(2, '0'))));
  return h('div', { class: 'date-pick' }, y, m, d);
}

// Editable key/value rows. rows: [{key, value}] (mutated in place) ; onChange() after edits.
export function kvRows(t, rows, onChange) {
  const wrap = h('div', { class: 'kv-rows' });
  function render() {
    wrap.replaceChildren(...rows.map((r, i) => h('div', { class: 'kv-row' },
      h('input', { value: r.key, placeholder: t('form.key'), 'aria-label': t('form.key'), on: { input: (e) => { r.key = e.target.value; onChange(); } } }),
      h('input', { value: r.value, placeholder: t('form.value'), 'aria-label': t('form.value'), on: { input: (e) => { r.value = e.target.value; onChange(); } } }),
      h('button', { type: 'button', class: 'icon-btn', title: t('form.remove'), 'aria-label': t('form.remove'), on: { click: () => { rows.splice(i, 1); render(); onChange(); } } }, '×'))),
    h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { rows.push({ key: '', value: '' }); render(); onChange(); } } }, `+ ${t('form.add_row')}`));
  }
  render();
  return wrap;
}

// Editable ordered string list.
export function listRows(t, list, onChange, { placeholder = '' } = {}) {
  const wrap = h('div', { class: 'list-rows' });
  function render() {
    wrap.replaceChildren(...list.map((v, i) => h('div', { class: 'list-row' },
      h('span', { class: 'dim mono small' }, `${i + 1}.`),
      h('input', { value: v, placeholder, on: { input: (e) => { list[i] = e.target.value; onChange(); } } }),
      h('button', { type: 'button', class: 'icon-btn', title: t('form.remove'), 'aria-label': t('form.remove'), on: { click: () => { list.splice(i, 1); render(); onChange(); } } }, '×'))),
    h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { list.push(''); render(); onChange(); } } }, `+ ${t('form.add_item')}`));
  }
  render();
  return wrap;
}

export function jsonBlock(obj) { return h('pre', { class: 'json' }, safeJson(obj)); }
export function safeJson(obj) { try { return JSON.stringify(obj, null, 2); } catch { return String(obj); } }

// Two-step inline confirmation button.
export function confirmButton(label, confirmLabel, onConfirm, { cls = 'btn', disabled = false, title = null } = {}) {
  let armed = false;
  let timer = null;
  const btn = h('button', { type: 'button', class: cls, disabled, title, on: { click: async () => {
    if (!armed) { armed = true; btn.textContent = confirmLabel; btn.classList.add('danger'); timer = setTimeout(() => { armed = false; btn.textContent = label; btn.classList.remove('danger'); }, 4000); return; }
    clearTimeout(timer); armed = false; btn.disabled = true;
    try { await onConfirm(); } finally { btn.disabled = false; btn.textContent = label; btn.classList.remove('danger'); }
  } } }, label);
  return btn;
}

// Result line for a mutation: {ok, error}
export function resultLine(t, res, okText) {
  if (!res) return null;
  if (res.ok) return h('div', { class: 'notice-line info', role: 'status' }, okText || t('state.done'));
  return h('div', { class: 'notice-line alert', role: 'alert' }, `${t('state.refused')}: ${res.error ? res.error.message : '—'}`);
}

export function emblem(name, hueSeed) {
  const s = String(name || '?');
  const initials = s.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase() || '?';
  let hsh = 0; for (const c of String(hueSeed ?? s)) hsh = (hsh * 31 + c.charCodeAt(0)) >>> 0;
  return h('span', { class: 'emblem', style: { background: `hsl(${hsh % 360} 55% 62%)` }, 'aria-hidden': 'true' }, initials);
}

// The head of government is the Prime Minister in the player's own empire and the
// Supreme Leader of an empire a model runs by itself (`managed`).
export function roleLabel(t, role, managed = false) {
  const label = role === 'supreme' ? 'supreme_leader' : role;
  if (label === 'supreme_leader' && managed) return t('role.supreme_leader_managed');
  return ['supreme_leader', 'economy', 'military', 'diplomacy'].includes(label) ? t(`role.${label}`) : String(label || '');
}

// ---------------------------------------------------------------------------
// Page scaffolding
export function pageHead(title, { hint = null, actions = null } = {}) {
  return h('header', { class: 'page-head' }, h('h1', null, title), hint ? h('span', { class: 'hint' }, hint) : null, h('span', { class: 'spacer' }), actions);
}

// Tabs: items [[id, label, count?]] → element; onChange(id).
export function tabs(items, current, onChange, { label = null } = {}) {
  return h('div', { class: 'tabs', role: 'tablist', 'aria-label': label },
    items.map(([id, text, count]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(id === current), on: { click: () => onChange(id) } },
      text, count ? h('span', { class: 'count' }, String(count)) : null)));
}

// Why a control is unavailable — always shown next to the disabled control.
export function gateNote(reason, { cls = '' } = {}) {
  if (!reason) return null;
  return h('div', { class: `gate-note ${cls}`, role: 'note' }, h('span', { class: 'lamp off' }), h('span', null, reason));
}

// ---------------------------------------------------------------------------
// Compact action feedback (brief §11). A button plus a small status line beside it:
//   working  → "Submitting…" scanning hairline
//   success  → tier chip chosen by `classify(data)` (default: 'recorded' — an
//              OGAS-internal record, never an in-game effect) that recedes after a while
//   refused  → the backend's own message, kept until the next attempt
// The full response stays expandable for receipts and audit detail.
//
// opts: {label, run: async () => {ok, data|error}, kind: 'platform'|'game'|null,
//        cls, classify(data) → {tier, labelKey, note?}, confirmLabel (two-step), title,
//        onDone(res), detail: bool (default true), disabled: reason|null}
export function actionButton(ctx, opts) {
  const { t } = ctx;
  const status = h('div', { class: 'act-status', 'aria-live': 'polite' });
  let armed = false;
  let armTimer = null;
  let fadeTimer = null;
  let busy = false;
  const btn = h('button', { type: 'button', class: opts.cls || 'btn', title: opts.title || null, on: { click: onClick } }, opts.label);
  const wrap = h('div', { class: `act ${opts.wrapCls || ''}` }, btn, status);

  function gateReason() {
    const disabled = typeof opts.disabled === 'function' ? opts.disabled() : opts.disabled;
    if (disabled) return disabled;
    if (opts.kind) { const g = ctx.can(opts.kind); if (!g.ok) return g.reason; }
    return null;
  }
  function refresh() {
    const reason = gateReason();
    btn.disabled = busy || !!reason;
    btn.title = reason || opts.title || '';
    wrap.dataset.blocked = reason ? 'true' : 'false';
  }
  async function onClick() {
    if (busy) return;
    const reason = gateReason();
    if (reason) { refresh(); return; }
    if (opts.confirmLabel && !armed) {
      armed = true;
      btn.textContent = opts.confirmLabel;
      btn.classList.add('armed');
      ctx.sound.play('tap');
      armTimer = setTimeout(() => { armed = false; btn.textContent = opts.label; btn.classList.remove('armed'); }, 4000);
      return;
    }
    clearTimeout(armTimer); armed = false; btn.classList.remove('armed'); btn.textContent = opts.label;
    busy = true; refresh();
    clearTimeout(fadeTimer);
    status.className = 'act-status working';
    status.replaceChildren(h('span', { class: 'tier t-submitted' }, h('span', { class: 'g' }, '↗'), t('act.submitting')));
    let res;
    try { res = await opts.run(); } catch (e) { res = { ok: false, error: { message: String((e && e.message) || e) } }; }
    busy = false; refresh();
    show(res);
    if (opts.onDone) opts.onDone(res);
  }
  function show(res) {
    if (!res) { status.replaceChildren(); return; }
    if (res.ok) {
      const c = (opts.classify && opts.classify(res.data)) || { tier: 'recorded', labelKey: 'tier.recorded' };
      ctx.sound.play('confirm');
      status.className = `act-status done t-${c.tier}`;
      mount(status,
        tierChip(t, c.tier, c.labelKey),
        c.note ? h('span', { class: 'tiny dim' }, c.note) : null,
        opts.detail === false || res.data === undefined ? null : detailToggle(t, res.data));
      fadeTimer = setTimeout(() => status.classList.add('receded'), 9000);
    } else {
      ctx.sound.play('deny');
      status.className = 'act-status refused';
      status.replaceChildren(h('span', { class: 'tier t-failed' }, h('span', { class: 'g' }, '✕'), t('state.refused')),
        h('span', { class: 'msg' }, (res.error && res.error.message) || '—'));
    }
  }
  refresh();
  const unsub = ctx.store.on('link', refresh);
  wrap.refresh = refresh;
  wrap.button = btn;
  wrap.dispose = unsub;
  wrap.show = show;
  return wrap;
}

export function detailToggle(t, data) {
  const d = h('details', { class: 'more inline' }, h('summary', null, t('act.details')), jsonBlock(data));
  return d;
}

// ---------------------------------------------------------------------------
// Modal dialog on <dialog> (native focus handling; Esc closes).
// Returns {el, close}. actions: element(s) placed in the footer.
export function modal(ctx, { title, body, actions = null, wide = false, onClose = null }) {
  const close = () => { try { dlg.close(); } catch { /* already closed */ } };
  const dlg = h('dialog', { class: `modal${wide ? ' wide' : ''}`, 'aria-label': title },
    h('header', { class: 'modal-head' }, h('h2', null, title), h('button', { type: 'button', class: 'icon-btn', 'aria-label': ctx.t('common.close'), on: { click: close } }, '×')),
    h('div', { class: 'modal-body' }, body),
    actions ? h('footer', { class: 'modal-foot' }, actions) : null);
  dlg.addEventListener('close', () => { dlg.remove(); ctx.sound.play('close'); if (onClose) onClose(); });
  document.body.appendChild(dlg);
  dlg.showModal();
  ctx.sound.play('open');
  return { el: dlg, close };
}

// Inline key/value definition list.
export function defList(rows) {
  return h('dl', { class: 'deflist' }, rows.filter(Boolean).flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v === null || v === undefined || v === '' ? '—' : v)]));
}

// A small honest badge for data provenance (e.g. "synthetic fixture", "planning only").
export function provenance(text, cls = '') { return h('span', { class: `prov ${cls}` }, text); }
