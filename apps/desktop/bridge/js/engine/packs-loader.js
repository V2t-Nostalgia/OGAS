// Loads theme and cinematic packs through ogasDesktop.packs (community + builtin
// share one mechanism) and validates every entry with js/logic/packs.js.

import { validateManifest, validateTheme, validateCinematic, resolvePackUrl } from '../logic/packs.js';

// ASSUMPTION(Q1): when ogasDesktop.packs is absent, builtin packs are read by relative URL.
const BUILTIN = { themes: ['blue-white-star', 'yellow-star', 'black-hole'], cinematics: ['ogas-official'] };

export function createPackLoader(desktop, t = (key, params) => params.default) {
  const api = desktop && desktop.packs;
  const cache = new Map(); // `${kind}:${id}:${version}` → validated content
  let lastList = { themes: [], cinematics: [], managed: !!(api && api.list), error: null };

  async function fetchJson(url) {
    const res = await fetch(url, { cache: 'no-cache' });
    if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
    return res.json();
  }

  async function builtinList() {
    const out = { themes: [], cinematics: [] };
    for (const kind of ['themes', 'cinematics']) {
      for (const id of BUILTIN[kind]) {
        const base_url = `packs/${kind}/${id}/`;
        try {
          const manifest = await fetchJson(`${base_url}manifest.json`);
          out[kind].push({ kind: manifest.kind, id: manifest.id, name: manifest.name, version: manifest.version, author: manifest.author, description: manifest.description, source: 'builtin', base_url, manifest });
        } catch (e) {
          out[kind].push({ kind: kind.slice(0, -1), id, name: id, source: 'builtin', base_url, manifest: null, error: String(e.message || e) });
        }
      }
    }
    return out;
  }

  async function list() {
    let data;
    let error = null;
    if (api && typeof api.list === 'function') {
      try {
        const res = await api.list();
        if (res && res.ok) data = res.data;
        else error = (res && res.error && res.error.message) || 'packs.list failed';
      } catch (e) { error = String(e.message || e); }
    }
    if (!data) data = await builtinList();
    const norm = (p, kind) => {
      const v = p.manifest ? validateManifest(p.manifest, { kind }) : { ok: false, errors: [p.error || 'manifest.missing'] };
      const translated = p.source === 'builtin' ? {
        name: t(`builtin.${p.id}.name`, { default: p.name }),
        description: t(`builtin.${p.id}.description`, { default: p.description || '' }),
      } : {};
      return { ...p, ...translated, valid: v.ok && !p.error, problems: p.error ? [p.error] : v.errors };
    };
    lastList = {
      themes: (data.themes || []).map((p) => norm(p, 'theme')),
      cinematics: (data.cinematics || []).map((p) => norm(p, 'cinematic')),
      managed: !!(api && api.list) && !error,
      error,
    };
    return lastList;
  }

  async function loadEntry(pack, kind) {
    const key = `${kind}:${pack.id}:${pack.version}:${pack.base_url}`;
    if (cache.has(key)) return cache.get(key);
    let out;
    try {
      if (!pack.valid) throw new Error((pack.problems || []).join(', ') || 'invalid manifest');
      const url = resolvePackUrl(pack.base_url, pack.manifest.entry);
      if (!url) throw new Error('manifest.entry');
      const json = await fetchJson(url);
      const v = kind === 'theme' ? validateTheme(json) : validateCinematic(json);
      out = v.ok ? { ok: true, pack, content: kind === 'theme' ? v.theme : v.cinematic, warnings: v.warnings } : { ok: false, pack, errors: v.errors, warnings: v.warnings };
    } catch (e) {
      out = { ok: false, pack, errors: [String(e.message || e)] };
    }
    cache.set(key, out);
    return out;
  }

  return {
    list,
    get current() { return lastList; },
    loadTheme: (pack) => loadEntry(pack, 'theme'),
    loadCinematic: (pack) => loadEntry(pack, 'cinematic'),
    find(kind, id) { return (lastList[`${kind}s`] || []).find((p) => p.id === id) || null; },
    canInstall: !!(api && typeof api.install === 'function'),
    async install(kind) {
      if (!api || typeof api.install !== 'function') return { ok: false, error: { message: 'packs.install unavailable in this build' } };
      try { const r = await api.install(kind); cache.clear(); return r || { ok: false, error: { message: 'cancelled' } }; } catch (e) { return { ok: false, error: { message: String(e.message || e) } }; }
    },
    async remove(kind, id) {
      if (!api || typeof api.remove !== 'function') return { ok: false, error: { message: 'packs.remove unavailable in this build' } };
      try { const r = await api.remove(kind, id); cache.clear(); return r || { ok: true }; } catch (e) { return { ok: false, error: { message: String(e.message || e) } }; }
    },
    onChanged(fn) { if (api && typeof api.onChanged === 'function') return api.onChanged(() => { cache.clear(); fn(); }); return () => {}; },
  };
}
