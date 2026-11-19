// Message catalogs with locale fallback, plural rules and locale-aware number
// formatting. DOM-free.
//
// Lookup order: exact locale → base language (e.g. pt-BR → pt) → fallback (en) → key.
// Catalogs are flat objects of stable dotted keys → message strings with {named}
// placeholders. Plural messages use CLDR categories as key suffixes:
//   'events.unread.one': '{n} unread event', 'events.unread.other': '{n} unread events'
// and are looked up with plural('events.unread', count). See docs/I18N.md.

export function createI18n({ catalogs = {}, locale = 'en', fallback = 'en', meta = {} } = {}) {
  const cats = new Map(Object.entries(catalogs));
  const metas = new Map(Object.entries(meta));
  let current = locale;
  const listeners = new Set();
  const missing = new Set();
  let pluralRules = null;
  let numberFormats = new Map();

  function chain(loc) {
    const out = [];
    if (loc) {
      out.push(loc);
      const base = String(loc).split('-')[0];
      if (base !== loc) out.push(base);
    }
    if (!out.includes(fallback)) out.push(fallback);
    return out;
  }

  function lookup(key) {
    for (const loc of chain(current)) {
      const cat = cats.get(loc);
      if (cat && Object.prototype.hasOwnProperty.call(cat, key)) return cat[key];
    }
    return undefined;
  }

  function format(str, params) {
    if (!params) return str;
    return str.replace(/\{(\w+)\}/g, (m, name) =>
      Object.prototype.hasOwnProperty.call(params, name) && params[name] !== undefined && params[name] !== null
        ? String(params[name]) : m);
  }

  function t(key, params) {
    const v = lookup(key);
    if (v === undefined) {
      missing.add(key);
      return params && params.default !== undefined ? format(String(params.default), params) : key;
    }
    return format(String(v), params);
  }

  function rules() {
    if (!pluralRules) {
      try { pluralRules = new Intl.PluralRules(current); } catch { pluralRules = new Intl.PluralRules(fallback); }
    }
    return pluralRules;
  }

  // Plural-aware lookup: `${key}.${category}` → `${key}.other` → key.
  // `n` is provided to the message already formatted for the locale.
  function plural(key, count, params = {}) {
    const n = Number(count);
    const cat = Number.isFinite(n) ? rules().select(n) : 'other';
    const p = { ...params, n: Number.isFinite(n) ? number(n) : String(count) };
    for (const k of [`${key}.${cat}`, `${key}.other`]) {
      const v = lookup(k);
      if (v !== undefined) return format(String(v), p);
    }
    return t(key, p);
  }

  function number(v, opts = {}) {
    const n = Number(v);
    if (v === null || v === undefined || !Number.isFinite(n)) return '—';
    const id = JSON.stringify(opts);
    let f = numberFormats.get(id);
    if (!f) {
      try { f = new Intl.NumberFormat(current, opts); } catch { f = new Intl.NumberFormat(fallback, opts); }
      numberFormats.set(id, f);
    }
    return f.format(n);
  }

  return {
    t,
    plural,
    number,
    has: (key) => lookup(key) !== undefined,
    get locale() { return current; },
    get fallback() { return fallback; },
    get dir() { return (metas.get(current) && metas.get(current).dir) || (metas.get(String(current).split('-')[0]) || {}).dir || 'ltr'; },
    setLocale(loc) {
      const next = resolveLocale(loc, [...cats.keys()], fallback);
      if (next !== current) {
        current = next;
        pluralRules = null;
        numberFormats = new Map();
        listeners.forEach((fn) => fn(current));
      }
      return current;
    },
    register(loc, messages, m = null) {
      cats.set(loc, { ...(cats.get(loc) || {}), ...messages });
      if (m) metas.set(loc, { ...(metas.get(loc) || {}), ...m });
    },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    locales: () => [...cats.keys()],
    // Keys looked up without any catalog entry (Developer Mode / tests).
    missing: () => [...missing].sort(),
  };
}

// 'auto' / a system locale (or a list of them, most preferred first) → best supported locale.
export function resolveLocale(requested, supported, fallback = 'en') {
  const list = Array.isArray(requested) ? requested : [requested];
  for (const r of list) {
    if (!r || r === 'auto') continue;
    if (supported.includes(r)) return r;
    const lower = String(r).toLowerCase();
    const exact = supported.find((s) => s.toLowerCase() === lower);
    if (exact) return exact;
    const base = lower.split('-')[0];
    const sameBase = supported.find((s) => s.toLowerCase().split('-')[0] === base);
    if (sameBase) return sameBase;
  }
  return supported.includes(fallback) ? fallback : (supported[0] || fallback);
}

// Placeholder names used by a message ("{n} of {total}" → ['n', 'total']).
export function placeholders(message) {
  return [...new Set([...String(message).matchAll(/\{(\w+)\}/g)].map((m) => m[1]))].sort();
}

// Consistency report of a translated catalog against the English reference.
// Returns {unknown: keys not in reference, placeholderMismatch: [{key, expected, actual}],
//          untranslated: reference keys absent from the catalog}.
export function compareCatalog(reference, catalog) {
  const ref = reference || {};
  const cat = catalog || {};
  const baseKey = (k) => k.replace(/\.(zero|one|two|few|many|other)$/, '');
  const refBases = new Set(Object.keys(ref).map(baseKey));
  const unknown = Object.keys(cat).filter((k) => !(k in ref) && !refBases.has(baseKey(k)));
  const placeholderMismatch = [];
  for (const [k, v] of Object.entries(cat)) {
    const r = ref[k] ?? ref[`${baseKey(k)}.other`];
    if (r === undefined) continue;
    const want = placeholders(r);
    const have = placeholders(v);
    // A translation may omit {n} in a plural category (e.g. "one" → "an event"), nothing else.
    const missingP = want.filter((p) => !have.includes(p) && !(p === 'n' && /\.(zero|one|two|few|many|other)$/.test(k)));
    const extra = have.filter((p) => !want.includes(p));
    if (missingP.length || extra.length) placeholderMismatch.push({ key: k, expected: want, actual: have });
  }
  const untranslated = Object.keys(ref).filter((k) => !(k in cat));
  return { unknown, placeholderMismatch, untranslated };
}
