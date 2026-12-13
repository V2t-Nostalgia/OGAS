// Pre-game terminal. Only a click on a different spawn mode or Restore writes a file.
import { h, mount } from '../core/dom.js';

export function createEmpireDesigns({ api, t, i18n }) {
  const path = 'launch/empire-designs?locale=' + encodeURIComponent(i18n.locale);
  const modes = [
    ['yes', t('launch.designs.allow')],
    ['no', t('launch.designs.forbid')],
    ['always', t('launch.designs.force')],
  ];
  const list = h('ul', { class: 'term-menu term-design-list' });
  const status = h('div', { class: 'term-line', role: 'status' });
  const backup = h('div', { class: 'term-design-backup' });
  const panel = h('div', { class: 'term-designs' },
    h('div', { class: 'term-section' }, t('launch.designs.title')),
    h('div', { class: 'term-line' }, t('launch.designs.persist')),
    h('div', { class: 'term-line dim' }, t('launch.designs.slots')),
    h('div', { class: 'term-line dim' }, t('launch.designs.close')),
    list, status, backup);
  let busy = false;

  function row(design, locked) {
    const { key, name, spawn_enabled } = design;
    return h('li', { class: 'term-design-row' },
      h('span', { class: 'term-design-name', title: key }, name),
      h('div', { role: 'group', 'aria-label': name }, modes.map(([value, label]) =>
        h('button', {
          type: 'button', disabled: locked, 'aria-pressed': String(value === spawn_enabled),
          on: { click: () => {
            if (value !== spawn_enabled) request({ key, spawn_enabled: value }, name);
          } },
        }, label))));
  }

  async function request(body, name) {
    if (busy) return;
    busy = true;
    for (const button of panel.querySelectorAll('button')) button.disabled = true;
    status.className = 'term-line';
    status.textContent = t(body ? 'launch.designs.saving' : 'state.loading');
    const result = body ? await api.post(path, body) : await api.get(path);
    busy = false;
    if (!result.ok) {
      const code = result.error.payload?.code;
      status.className = 'term-line alert';
      status.textContent = code === 'game_already_running' ? t('launch.designs.running')
        : code === 'designs_missing' ? t('launch.designs.missing') : result.error.message;
      return;
    }
    const { designs, game_running, file_exists, backup_available } = result.data;
    const scroll = list.scrollTop;
    mount(list, designs.map((d) => row(d, game_running)));
    list.scrollTop = scroll;
    mount(backup, backup_available
      ? h('button', { type: 'button', disabled: game_running, on: { click: () => request({ restore: true }) } },
        t('launch.designs.restore')) : null);
    const notices = [];
    if (!file_exists) notices.push(t('launch.designs.missing'));
    else if (!designs.length) notices.push(t('launch.designs.empty'));
    if (game_running) notices.push(t('launch.designs.running'));
    if (notices.length) status.className = 'term-line alert';
    else if (body?.restore) notices.push(t('launch.designs.restored'));
    else if (body) notices.push(t('launch.designs.saved', { name }));
    status.textContent = notices.join(' ');
  }

  return { panel, refresh: () => request() };
}
