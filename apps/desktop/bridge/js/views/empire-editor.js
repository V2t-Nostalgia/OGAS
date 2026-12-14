// Empire designer. The player edits an empire with the game's own lists (species,
// traits, ethics, authority, civics, origin, homeworld, flag); the backend applies the
// game's rules to every change and writes the design file. No script is typed by hand.

import { h, mount, debounce } from '../core/dom.js';
import { button, chipPicker, confirmButton, field, notice, searchBox, select, textInput } from './start-ui.js';
import { createEmpireDesigns } from './empire-designs.js';

const GENDERS = ['male', 'female', 'indeterminable', 'not_set'];

// Game text carries colour and icon markup that means nothing outside the game.
export function plainText(text) {
  return String(text || '').replace(/§[A-Za-z!]/g, '').replace(/£\w+£?/g, '').replace(/\$[^$\s]*\$/g, '')
    .replace(/\\n/g, ' ').replace(/\s+/g, ' ').trim();
}

// Picking an ethic replaces the other stances on the same axis; gestalt stands alone.
export function toggleEthic(catalog, ethics, id, on) {
  const row = catalog.ethics.find((e) => e.id === id);
  if (!on || !row) return ethics.filter((e) => e !== id);
  if (row.cost >= catalog.ethic_points) return [id];
  const axis = new Map(catalog.ethics.map((e) => [e.id, e.category]));
  const full = new Set(catalog.ethics.filter((e) => e.cost >= catalog.ethic_points).map((e) => e.id));
  return [...ethics.filter((e) => axis.get(e) !== row.category && !full.has(e)), id];
}

// A new species class brings its own built-in trait and drops traits it cannot have.
export function changeClass(catalog, species, id) {
  const kind = catalog.species_classes.find((c) => c.id === id);
  if (!kind) return species;
  const automatic = new Set(catalog.species_classes.map((c) => c.auto_trait).filter(Boolean));
  const allowed = (trait) => {
    const row = catalog.traits.find((t) => t.id === trait);
    return row && row.archetypes.includes(kind.archetype) && (!row.classes.length || row.classes.includes(id));
  };
  const traits = species.traits.filter((trait) => !automatic.has(trait) && allowed(trait));
  return { ...species, class: id, portrait: kind.portraits.includes(species.portrait) ? species.portrait : kind.portraits[0],
    traits: kind.auto_trait ? [kind.auto_trait, ...traits] : traits };
}

export function changeAuthority(catalog, design, id) {
  const forced = Object.values(catalog.authority_traits || {});
  const traits = design.species.traits.filter((trait) => !forced.includes(trait));
  const add = catalog.authority_traits?.[id];
  return { ...design, authority: id, species: { ...design.species, traits: add ? [...traits, add] : traits } };
}

export function createEmpireStudio(ctx, { onSaved } = {}) {
  const { api, t, i18n } = ctx;
  const lang = i18n.locale.startsWith('zh') ? 'zh-CN' : 'en';
  const el = h('section', { class: 'empire-studio' });
  let data = null;
  let catalog = null;
  let error = null;
  let loading = false;
  let stale = true;
  let query = '';
  let message = null;
  let editing = null; // { template, key, owned, draft, report, busy }
  let pendingOpen;
  let spawn = null;

  async function request(action, body = {}) {
    const response = await api.post('launch/single-player',
      { ...body, action, authorize: action, confirm: true, locale: lang, id: crypto.randomUUID().replaceAll('-', '') },
      { timeoutMs: 70000 });
    return response.ok ? { ok: true, data: response.data } : { ok: false, message: response.error.message };
  }
  const friendly = (text) => (/close the game/i.test(text || '') ? t('single.closeGame')
    : /not valid yet/i.test(text || '') ? t('start.empire.invalid') : text);

  async function load() {
    loading = true;
    render();
    const [setup, lists] = await Promise.all([request('setup'), catalog ? null : request('catalog')]);
    loading = false;
    stale = false;
    if (setup.ok) { data = setup.data; error = null; } else error = setup.message;
    if (lists?.ok) catalog = lists.data; else if (lists && !catalog) error = lists.message;
    render();
    if (pendingOpen !== undefined && data && catalog) { const key = pendingOpen; pendingOpen = undefined; open(key); }
  }

  const playable = () => data.empires.filter((e) => e.playable !== false);
  const defaultTemplate = () => playable().find((e) => !e.custom && /^humans/.test(e.key)) || playable().find((e) => !e.custom) || playable()[0];

  async function open(key) {
    if (!data || !catalog) { pendingOpen = key; if (!loading) load(); return; }
    const template = (key && data.empires.find((e) => e.key === key)) || defaultTemplate();
    if (!template) return;
    message = null;
    editing = { template: template.key, label: template.label || template.key, owned: !!template.owned, busy: true, draft: null, report: null };
    render();
    const result = await request('design', { key: template.key });
    if (!editing || editing.template !== template.key) return;
    if (!result.ok) { editing = null; message = { text: friendly(result.message), tone: 'error' }; render(); return; }
    editing.busy = false;
    editing.draft = result.data.draft;
    editing.report = result.data.check;
    if (!editing.owned && !key) editing.draft.name = '';
    render();
  }

  // ------------------------------------------------------------------ list
  const listBox = h('div', { class: 'empire-list' });
  function renderList() {
    const match = (e) => !query || `${e.label || ''} ${e.key}`.toLowerCase().includes(query);
    const row = (e) => h('div', { class: 'empire-row', dataset: { empire: e.key } },
      h('div', null, h('div', null, e.label || e.key), h('div', { class: 'sc-dim' }, e.owned ? t('start.empire.owned') : e.custom ? t('start.empire.from_game') : t('single.preset'))),
      h('div', { class: 'sc-row' },
        e.owned ? confirmButton(t('single.delete'), t('start.empire.delete_confirm'), () => remove(e), { kind: 'quiet', name: 'delete-empire' }) : null,
        button(t(e.owned ? 'start.empire.edit' : 'start.empire.copy'), { name: 'edit-empire', on: () => open(e.key) })));
    const mine = data.empires.filter((e) => e.custom && match(e));
    const preset = data.empires.filter((e) => !e.custom && e.playable !== false && match(e));
    mount(listBox,
      h('h3', null, t('start.empire.mine')),
      mine.length ? mine.map(row) : h('p', { class: 'sc-dim' }, t('start.empire.mine_empty')),
      h('h3', null, t('start.empire.presets')),
      preset.length ? preset.map(row) : h('p', { class: 'sc-dim' }, t('start.continue.no_match')));
  }

  async function remove(e) {
    const result = await request('delete', { key: e.key });
    message = result.ok ? { text: t('start.empire.deleted', { name: e.label || e.key }), tone: 'info' } : { text: friendly(result.message), tone: 'error' };
    if (result.ok) { onSaved?.(); await load(); } else render();
  }

  function listView() {
    renderList();
    if (!spawn) spawn = createEmpireDesigns(ctx);
    return [
      h('h2', null, t('start.empire.title')),
      h('p', { class: 'sc-dim' }, t('start.empire.lead')),
      message ? notice(message.text, message.tone) : null,
      data.running ? notice(t('start.empire.running'), 'warn') : null,
      h('div', { class: 'start-toolbar' },
        searchBox(t('start.new.empire_search'), (q) => { query = q; renderList(); }),
        button(`+ ${t('start.empire.create')}`, { kind: 'primary', name: 'create-empire', on: () => open(null) })),
      listBox,
      h('details', { class: 'empire-spawn', on: { toggle: (e) => { if (e.target.open) spawn.refresh(); } } },
        h('summary', null, t('start.empire.spawn')), spawn.panel),
    ];
  }

  // ------------------------------------------------------------------ editor
  const problemBox = h('div', { class: 'empire-problems' });
  const body = h('div', { class: 'empire-form' });
  const scriptBox = h('pre', { class: 'empire-script' });
  const footer = h('div', { class: 'start-actions' });
  let civicQuery = '';
  let traitQuery = '';
  // The search boxes outlive a re-render of the form, so typing keeps its place.
  const keepFocus = (input) => { renderForm(); input.focus(); };
  const traitSearch = searchBox(t('start.empire.search'), (q) => { traitQuery = q; keepFocus(traitSearch); });
  const civicSearch = searchBox(t('start.empire.search'), (q) => { civicQuery = q; keepFocus(civicSearch); });

  const recheck = debounce(async () => {
    const current = editing;
    if (!current?.draft) return;
    const result = await request('design_check', { template: current.template, draft: current.draft });
    if (editing !== current) return;
    if (result.ok) { current.report = result.data; current.checkError = null; } else current.checkError = friendly(result.message);
    renderRules();
  }, 180);

  function change(mutator) {
    const focused = document.activeElement?.name;
    editing.draft = mutator(editing.draft) || editing.draft;
    renderForm();
    if (focused) body.querySelector(`[name="${focused}"]`)?.focus();
    recheck();
  }
  // Text typed into a field must not rebuild the form (the caret would jump).
  function typed(mutator) {
    mutator(editing.draft);
    recheck();
  }

  function problemText(p) {
    const name = (kind, id) => plainText(catalog[kind]?.find((row) => row.id === id)?.name || id);
    switch (`${p.field}:${p.code}`) {
      case 'ethics:ethic_points': return t('start.empire.problem.ethic_points', { spent: p.spent, total: p.total });
      case 'ethics:ethic_conflict': return t('start.empire.problem.ethic_conflict');
      case 'civics:civic_count': return t('start.empire.problem.civic_count', { total: p.total });
      case 'civics:not_allowed': return t('start.empire.problem.civic', { name: name('civics', p.id) });
      case 'traits:trait_points': return t('start.empire.problem.trait_points', { spent: p.spent, total: p.total });
      case 'traits:trait_count': return t('start.empire.problem.trait_count', { picked: p.picked, max: p.max });
      case 'traits:not_allowed': return t('start.empire.problem.trait', { name: name('traits', p.id) });
      case 'traits:trait_conflict': return t('start.empire.problem.trait_conflict', { name: name('traits', p.id) });
      case 'authority:not_allowed': return t('start.empire.problem.authority');
      case 'origin:not_allowed': return t('start.empire.problem.origin');
      case 'species:not_allowed': return t('start.empire.problem.species');
      case 'portrait:not_allowed': return t('start.empire.problem.portrait');
      default: return p.code === 'required' ? t(`start.empire.problem.required.${p.field}`) : `${p.field}: ${p.code}`;
    }
  }

  function section(title, hint, ...children) {
    return h('fieldset', { class: 'empire-section' }, h('legend', null, title),
      hint ? h('p', { class: 'sc-dim' }, hint) : null, ...children);
  }

  function colorPicker(label, index) {
    const flag = editing.draft.flag;
    const current = (flag.colors || [])[index];
    return h('div', { class: 'sc-field' }, h('span', { class: 'sc-label' }, label),
      h('div', { class: 'empire-colors', role: 'group', 'aria-label': label }, Object.entries(catalog.colors).map(([id, css]) => h('button', {
        type: 'button', class: 'empire-color', 'aria-pressed': String(id === current), title: id, style: { background: css },
        on: { click: () => change((d) => {
          const colors = [...(d.flag.colors || ['null', 'null', 'null', 'null'])];
          colors[index] = id;
          return { ...d, flag: { ...d.flag, colors } };
        }) },
      }))));
  }

  function renderForm() {
    const d = editing.draft;
    const report = editing.report || { blocked: {}, hidden: {}, trait_points: {}, ethic_points: {} };
    const blocked = (kind) => new Set(report.blocked?.[kind] || []);
    const hidden = (kind) => new Set(report.hidden?.[kind] || []);
    const kind = catalog.species_classes.find((c) => c.id === d.species.class);
    const options = (rows, value, extra = (r) => r.name) => {
      const list = rows.map((r) => ({ value: r.id, label: plainText(extra(r)) || r.id, disabled: !!r.disabled }));
      return value && !rows.some((r) => r.id === value) ? [{ value, label: value }, ...list] : list;
    };
    const automatic = new Set([...catalog.species_classes.map((c) => c.auto_trait), ...Object.values(catalog.authority_traits || {})].filter(Boolean));
    const traitBlocked = blocked('traits');
    const traits = catalog.traits.filter((row) => !automatic.has(row.id) && (!kind || !traitBlocked.has(row.id) || d.species.traits.includes(row.id))
      && (!traitQuery || plainText(row.name).toLowerCase().includes(traitQuery)));
    const tp = report.trait_points || {};
    const civicsHidden = hidden('civics');
    const civicsBlocked = blocked('civics');
    const civicsFull = d.civics.length >= catalog.civic_slots;
    const civics = catalog.civics.filter((row) => (!civicsHidden.has(row.id) || d.civics.includes(row.id))
      && (!civicQuery || plainText(row.name).toLowerCase().includes(civicQuery)));
    const flagCategories = Object.keys(catalog.flags).filter((c) => c !== 'backgrounds');
    const icon = d.flag.icon || {};
    const background = d.flag.background || {};
    mount(body,
      section(t('start.empire.identity'), null,
        h('div', { class: 'empire-grid' },
          field(t('start.empire.name'), textInput(d.name, (v) => typed((x) => { x.name = v; }), { name: 'empire-name' })),
          field(t('start.empire.adjective'), textInput(d.adjective, (v) => typed((x) => { x.adjective = v; }), { name: 'empire-adjective' })),
          field(t('start.empire.ruler'), textInput(d.ruler.name, (v) => typed((x) => { x.ruler.name = v; }), { name: 'ruler-name' })),
          field(t('start.empire.ruler_gender'), select(GENDERS.map((g) => ({ value: g, label: t(`start.empire.gender.${g}`) })),
            d.ruler.gender || 'not_set', (v) => change((x) => ({ ...x, ruler: { ...x.ruler, gender: v } })))))),
      section(t('start.empire.species'), null,
        h('div', { class: 'empire-grid' },
          field(t('start.empire.species_class'), select(options(catalog.species_classes.map((c) => ({ ...c, disabled: blocked('species_classes').has(c.id) })), d.species.class),
            d.species.class, (v) => change((x) => ({ ...x, species: changeClass(catalog, x.species, v) })), { name: 'species-class' })),
          field(t('start.empire.portrait'), select((kind?.portraits || [d.species.portrait]).map((p) => ({ value: p, label: p })),
            d.species.portrait, (v) => change((x) => ({ ...x, species: { ...x.species, portrait: v } })), { name: 'species-portrait' })),
          field(t('start.empire.species_name'), textInput(d.species.name, (v) => typed((x) => { x.species.name = v; }), { name: 'species-name' })),
          field(t('start.empire.species_plural'), textInput(d.species.plural, (v) => typed((x) => { x.species.plural = v; }))),
          field(t('start.empire.name_list'), select(options(catalog.name_lists, d.species.name_list), d.species.name_list,
            (v) => change((x) => ({ ...x, species: { ...x.species, name_list: v } }))), t('start.empire.name_list_hint')))),
      section(t('start.empire.traits'), t('start.empire.traits_hint', { spent: tp.spent ?? 0, total: tp.total ?? kind?.trait_points ?? 0, picked: tp.picked ?? 0, max: tp.max ?? kind?.max_traits ?? 0 }),
        traitSearch,
        chipPicker(traits.map((row) => ({ id: row.id, name: plainText(row.name) || row.id, hint: plainText(row.description), cost: row.cost,
          state: traitBlocked.has(row.id) ? 'blocked' : undefined })), d.species.traits,
        (id, on) => change((x) => ({ ...x, species: { ...x.species, traits: on ? [...x.species.traits, id] : x.species.traits.filter((v) => v !== id) } })),
        { name: t('start.empire.traits') })),
      section(t('start.empire.ethics'), t('start.empire.ethics_hint', { spent: report.ethic_points?.spent ?? 0, total: catalog.ethic_points }),
        chipPicker(catalog.ethics.map((row) => ({ id: row.id, name: plainText(row.name) || row.id, hint: plainText(row.description), cost: row.cost })), d.ethics,
          (id, on) => change((x) => ({ ...x, ethics: toggleEthic(catalog, x.ethics, id, on) })), { name: t('start.empire.ethics') })),
      section(t('start.empire.government'), null,
        h('div', { class: 'empire-grid' },
          field(t('start.empire.authority'), select(options(catalog.authorities.filter((a) => !hidden('authorities').has(a.id) || a.id === d.authority)
            .map((a) => ({ ...a, disabled: blocked('authorities').has(a.id) && a.id !== d.authority })), d.authority), d.authority,
          (v) => change((x) => changeAuthority(catalog, x, v)), { name: 'authority' }),
          plainText(catalog.authorities.find((a) => a.id === d.authority)?.description)),
          field(t('start.empire.origin'), select(options(catalog.origins.filter((o) => !hidden('origins').has(o.id) || o.id === d.origin)
            .map((o) => ({ ...o, disabled: blocked('origins').has(o.id) && o.id !== d.origin })), d.origin), d.origin,
          (v) => change((x) => ({ ...x, origin: v })), { name: 'origin' }),
          plainText(catalog.origins.find((o) => o.id === d.origin)?.description))),
        h('div', { class: 'sc-field' }, h('span', { class: 'sc-label' }, t('start.empire.civics', { picked: d.civics.length, total: catalog.civic_slots })),
          civicSearch,
          chipPicker(civics.map((row) => ({ id: row.id, name: plainText(row.name) || row.id, hint: plainText(row.description),
            state: civicsBlocked.has(row.id) || civicsFull ? 'blocked' : undefined })), d.civics,
          (id, on) => change((x) => ({ ...x, civics: on ? [...x.civics, id] : x.civics.filter((v) => v !== id) })), { name: t('start.empire.civics_name') }))),
      section(t('start.empire.homeworld'), null,
        h('div', { class: 'empire-grid' },
          field(t('start.empire.planet_class'), select(options(catalog.planets, d.planet.class), d.planet.class,
            (v) => change((x) => ({ ...x, planet: { ...x.planet, class: v } })), { name: 'planet-class' })),
          field(t('start.empire.planet_name'), textInput(d.planet.name, (v) => typed((x) => { x.planet.name = v; }), { name: 'planet-name' })),
          field(t('start.empire.system_name'), textInput(d.planet.system, (v) => typed((x) => { x.planet.system = v; }))))),
      section(t('start.empire.look'), null,
        h('div', { class: 'empire-grid' },
          field(t('start.empire.ships'), select(options(catalog.ships, d.graphical_culture), d.graphical_culture,
            (v) => change((x) => ({ ...x, graphical_culture: v })), { name: 'ships' })),
          field(t('start.empire.ship_prefix'), textInput(d.ship_prefix, (v) => typed((x) => { x.ship_prefix = v; }), { maxLength: 12 })),
          field(t('start.empire.flag_group'), select(flagCategories.map((c) => ({ value: c, label: c })), icon.category,
            (v) => change((x) => ({ ...x, flag: { ...x.flag, icon: { category: v, file: catalog.flags[v][0] } } })))),
          field(t('start.empire.flag_icon'), select((catalog.flags[icon.category] || [icon.file]).map((f) => ({ value: f, label: f.replace(/\.dds$/, '') })), icon.file,
            (v) => change((x) => ({ ...x, flag: { ...x.flag, icon: { ...x.flag.icon, file: v } } })))),
          field(t('start.empire.flag_background'), select((catalog.flags.backgrounds || [background.file]).map((f) => ({ value: f, label: f.replace(/\.dds$/, '') })), background.file,
            (v) => change((x) => ({ ...x, flag: { ...x.flag, background: { category: 'backgrounds', file: v } } }))))),
        colorPicker(t('start.empire.color_primary'), 0),
        colorPicker(t('start.empire.color_secondary'), 1)));
  }

  function renderRules() {
    const report = editing.report || {};
    const problems = report.problems || [];
    mount(problemBox, editing.checkError ? notice(editing.checkError, 'error') : null,
      problems.length ? h('ul', { class: 'empire-problem-list' }, problems.map((p) => h('li', null, problemText(p))))
        : h('p', { class: 'sc-ok' }, t('start.empire.valid')));
    scriptBox.textContent = report.script || '';
    mount(footer,
      h('div', { class: 'start-chosen' },
        h('div', null, plainText(editing.draft.name) || t('start.empire.unnamed')),
        h('div', { class: problems.length ? 'sc-warn' : 'sc-dim' }, problems.length
          ? t('start.empire.problem_count', { n: problems.length }) : t(editing.owned ? 'start.empire.save_hint_edit' : 'start.empire.save_hint_copy', { name: editing.label }))),
      h('div', { class: 'sc-row' },
        button(t('start.new.cancel'), { kind: 'quiet', name: 'cancel-empire', on: () => { editing = null; render(); } }),
        button(t(editing.owned ? 'start.empire.save' : 'start.empire.save_new'), { kind: 'primary', name: 'save-empire',
          disabled: !!problems.length || editing.busy, on: save })));
  }

  async function save() {
    const current = editing;
    current.busy = true;
    renderRules();
    const result = await request(current.owned ? 'edit' : 'create',
      { ...(current.owned ? { key: current.template } : {}), template: current.template, draft: current.draft });
    current.busy = false;
    if (editing !== current) return;
    if (!result.ok) { current.checkError = friendly(result.message); renderRules(); return; }
    message = { text: t('start.empire.saved', { name: plainText(current.draft.name) }), tone: 'info' };
    editing = null;
    onSaved?.();
    await load();
  }

  function editView() {
    if (editing.busy && !editing.draft) {
      return [h('h2', null, t('start.empire.title')), h('p', { class: 'start-wait' }, t('state.loading'), h('span', { class: 'term-cursor' }))];
    }
    renderForm();
    renderRules();
    return [
      h('h2', null, t(editing.owned ? 'start.empire.edit_title' : 'start.empire.create')),
      h('p', { class: 'sc-dim' }, t(editing.owned ? 'start.empire.edit_lead' : 'start.empire.copy_lead', { name: editing.label })),
      data.running ? notice(t('start.empire.running'), 'warn') : null,
      h('div', { class: 'empire-editor' }, body,
        h('aside', { class: 'empire-side' }, h('h3', null, t('start.empire.rules')), problemBox,
          h('details', null, h('summary', null, t('start.empire.script')), h('p', { class: 'sc-dim' }, t('start.empire.script_hint')), scriptBox))),
      footer,
    ];
  }

  function render() {
    if (loading && !data) return mount(el, h('h2', null, t('start.empire.title')), h('p', { class: 'start-wait' }, t('state.loading'), h('span', { class: 'term-cursor' })));
    if (error && (!data || !catalog)) return mount(el, h('h2', null, t('start.empire.title')), notice(error, 'error', button(t('login.rescan'), { on: load })));
    if (!data || !catalog) return mount(el);
    return mount(el, editing ? editView() : listView());
  }

  return {
    el,
    refresh() { if (stale && !loading) load(); },
    open,
  };
}
