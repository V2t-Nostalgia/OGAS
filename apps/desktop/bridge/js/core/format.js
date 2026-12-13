// Formatting helpers. DOM-free. Locale-aware through Intl; the active UI locale
// is set once by the i18n bootstrap (setFormatLocale) and defaults to English.

let LOCALE = 'en';
const cache = new Map();
function nf(opts) {
  const key = `${LOCALE}|${JSON.stringify(opts)}`;
  let f = cache.get(key);
  if (!f) {
    try { f = new Intl.NumberFormat(LOCALE, opts); } catch { f = new Intl.NumberFormat('en', opts); }
    cache.set(key, f);
  }
  return f;
}

export function setFormatLocale(locale) { if (locale && locale !== LOCALE) { LOCALE = locale; cache.clear(); } }
export function formatLocale() { return LOCALE; }

// Native resource quotes are fixed-point amounts, including values above 100.
export function fmtQuoteAmount(value) {
  return nf({ maximumFractionDigits: 5 }).format(value);
}

// Compact quantities for dense consoles: 1234.5 → "1,235" · 12345 → "12.3K" · 2.5e6 → "2.5M".
export function fmtNumber(v, { digits = 1, compact = true, sign = false } = {}) {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  const a = Math.abs(n);
  const signDisplay = sign ? 'exceptZero' : 'auto';
  if (compact && a >= 1e4) return nf({ notation: 'compact', maximumFractionDigits: digits, signDisplay }).format(n);
  const fraction = Number.isInteger(n) ? 0 : a >= 100 ? 0 : digits;
  return nf({ maximumFractionDigits: fraction, minimumFractionDigits: 0, signDisplay }).format(n);
}

export function fmtPercent(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  return nf({ style: 'percent', maximumFractionDigits: 0 }).format(Number(v));
}

// Relative wall time ("12 s ago"); `t` is a translator.
export function fmtAgo(iso, now = Date.now(), t = defaultT) {
  if (!iso) return '—';
  const ts = typeof iso === 'number' ? iso : Date.parse(iso);
  if (!Number.isFinite(ts)) return '—';
  const s = Math.max(0, Math.round((now - ts) / 1000));
  if (s < 5) return t('time.now');
  if (s < 60) return t('time.seconds', { n: s });
  const m = Math.round(s / 60);
  if (m < 60) return t('time.minutes', { n: m });
  const h = Math.round(m / 60);
  if (h < 48) return t('time.hours', { n: h });
  return t('time.days', { n: Math.round(h / 24) });
}

// Wall clock, 24-hour (a command bridge keeps ship's time).
export function fmtClock(iso) {
  if (!iso && iso !== 0) return '—';
  const d = new Date(typeof iso === 'number' ? iso : Date.parse(iso));
  if (Number.isNaN(d.getTime())) return '—';
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

// Wall date + time for archives and receipts.
export function fmtDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(typeof iso === 'number' ? iso : Date.parse(iso));
  if (Number.isNaN(d.getTime())) return '—';
  try {
    return new Intl.DateTimeFormat(LOCALE, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(d);
  } catch { return d.toISOString(); }
}

export function fmtBytes(n) {
  if (!Number.isFinite(n)) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${nf({ maximumFractionDigits: 1 }).format(n / 1024)} KiB`;
  return `${nf({ maximumFractionDigits: 1 }).format(n / 1048576)} MiB`;
}

// Fallback label for an identifier that has no catalog entry (game keys, ids).
export function humanize(key) {
  if (key === null || key === undefined) return '—';
  return String(key).replace(/^sr_/, '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function shortId(id, n = 8) {
  if (!id) return '—';
  const s = String(id);
  return s.length > n + 2 ? `${s.slice(0, n)}…` : s;
}

function defaultT(key, p) {
  const map = { 'time.now': 'just now', 'time.seconds': `${p?.n}s ago`, 'time.minutes': `${p?.n}m ago`, 'time.hours': `${p?.n}h ago`, 'time.days': `${p?.n}d ago` };
  return map[key] || key;
}
