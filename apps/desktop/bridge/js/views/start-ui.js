// Shared controls of the start console (continue / new game / empire designer).
// One vocabulary for the whole pre-game flow: a primary action is the inverted block,
// anything that discards work asks once more in place, and every wait shows its steps.

import { h, mount } from '../core/dom.js';

export function button(label, { kind = 'plain', on, disabled = false, title, name, pressed } = {}) {
  return h('button', {
    type: 'button', class: `sc-btn sc-${kind}`, disabled, title, name,
    'aria-pressed': pressed === undefined ? null : String(pressed), on: { click: on },
  }, label);
}

// A destructive or lossy action: the first click arms the button and says what will
// happen, the second one within a few seconds runs it. No modal, no checkbox.
export function confirmButton(label, confirmLabel, run, { kind = 'plain', disabled = false, title, name } = {}) {
  let armed = null;
  const el = button(label, { kind, disabled, title, name, on: () => {
    if (armed) { disarm(); run(); return; }
    el.textContent = confirmLabel;
    el.classList.add('sc-armed');
    armed = setTimeout(disarm, 4500);
  } });
  function disarm() {
    clearTimeout(armed);
    armed = null;
    el.textContent = label;
    el.classList.remove('sc-armed');
  }
  el.addEventListener('blur', disarm);
  return el;
}

export function field(label, control, hint) {
  return h('label', { class: 'sc-field' }, h('span', { class: 'sc-label' }, label), control,
    hint ? h('span', { class: 'sc-hint' }, hint) : null);
}

export function textInput(value, onInput, { placeholder, maxLength = 80, name } = {}) {
  return h('input', { type: 'text', class: 'sc-input', value: value || '', placeholder, maxLength, name, spellcheck: false,
    on: { input: (e) => onInput(e.target.value) } });
}

export function select(options, value, onChange, { name, disabled = false } = {}) {
  return h('select', { class: 'sc-input', name, disabled, on: { change: (e) => onChange(e.target.value) } },
    options.map((o) => h('option', { value: o.value, selected: o.value === value, disabled: !!o.disabled, title: o.title }, o.label)));
}

// A lamp plus its sentence. state: ok | wait | warn | off
export function lamp(state, text, title) {
  return h('span', { class: `sc-lamp sc-lamp-${state}`, title }, h('i', { 'aria-hidden': 'true' }), text);
}

export function notice(text, tone = 'info', ...actions) {
  return h('div', { class: `sc-notice sc-notice-${tone}`, role: tone === 'error' ? 'alert' : 'status' },
    h('span', null, text), ...actions);
}

// Real progress of a multi-step wait. items: [{ state: 'done' | 'active' | 'todo' | 'failed', label, detail }]
export function stepList(items) {
  const glyph = { done: '✓', active: '▸', todo: '·', failed: '✕' };
  return h('ol', { class: 'sc-steps' }, items.map((item) => h('li', { class: `sc-step sc-step-${item.state}`,
    'aria-current': item.state === 'active' ? 'step' : null },
  h('span', { class: 'sc-step-glyph', 'aria-hidden': 'true' }, glyph[item.state] || '·'),
  h('span', { class: 'sc-step-label' }, item.label),
  item.detail ? h('span', { class: 'sc-step-detail' }, item.detail) : null)));
}

// Chips for choosing several of many (traits, civics, ethics). `rows`: [{id, name, hint, cost, state}]
// state: undefined | 'blocked'. Picked chips stay clickable so the player can always undo.
export function chipPicker(rows, picked, onToggle, { name } = {}) {
  const chosen = new Set(picked);
  return h('div', { class: 'sc-chips', role: 'group', 'aria-label': name }, rows.map((row) => {
    const on = chosen.has(row.id);
    return h('button', {
      type: 'button', class: 'sc-chip', 'aria-pressed': String(on), title: row.hint || null,
      disabled: row.state === 'blocked' && !on, dataset: { id: row.id },
      on: { click: () => onToggle(row.id, !on) },
    }, row.name, row.cost ? h('b', { class: row.cost > 0 ? 'sc-cost' : 'sc-gain' }, row.cost > 0 ? `−${row.cost}` : `+${-row.cost}`) : null);
  }));
}

// Search box that filters by text without rebuilding the list on every key.
export function searchBox(placeholder, onQuery) {
  return h('input', { type: 'search', class: 'sc-input sc-search', placeholder, spellcheck: false,
    on: { input: (e) => onQuery(e.target.value.trim().toLowerCase()) } });
}

export function replace(el, ...children) { return mount(el, ...children); }
