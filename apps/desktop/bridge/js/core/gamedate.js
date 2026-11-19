// Stellaris GameDate helpers: "YYYY.MM.DD", 12 months × 30 days. DOM-free.

export const DAYS_PER_MONTH = 30;
export const MONTHS_PER_YEAR = 12;
export const DAYS_PER_YEAR = DAYS_PER_MONTH * MONTHS_PER_YEAR;

export function parseGameDate(value) {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'object') {
    const y = Number(value.year ?? value.y), m = Number(value.month ?? value.m), d = Number(value.day ?? value.d);
    return valid(y, m, d) ? { year: y, month: m, day: d } : null;
  }
  const match = /^\s*(-?\d{1,5})\.(\d{1,2})\.(\d{1,2})\s*$/.exec(String(value));
  if (!match) return null;
  const y = Number(match[1]), m = Number(match[2]), d = Number(match[3]);
  return valid(y, m, d) ? { year: y, month: m, day: d } : null;
}

function valid(y, m, d) {
  return Number.isInteger(y) && Number.isInteger(m) && Number.isInteger(d)
    && m >= 1 && m <= MONTHS_PER_YEAR && d >= 1 && d <= DAYS_PER_MONTH;
}

export function formatGameDate(date) {
  const p = parseGameDate(date);
  if (!p) return null;
  return `${p.year}.${String(p.month).padStart(2, '0')}.${String(p.day).padStart(2, '0')}`;
}

export function toDayIndex(date) {
  const p = parseGameDate(date);
  if (!p) return null;
  return p.year * DAYS_PER_YEAR + (p.month - 1) * DAYS_PER_MONTH + (p.day - 1);
}

export function fromDayIndex(idx) {
  const year = Math.floor(idx / DAYS_PER_YEAR);
  const rem = idx - year * DAYS_PER_YEAR;
  return { year, month: Math.floor(rem / DAYS_PER_MONTH) + 1, day: (rem % DAYS_PER_MONTH) + 1 };
}

export function compareGameDates(a, b) {
  const x = toDayIndex(a), y = toDayIndex(b);
  if (x === null && y === null) return 0;
  if (x === null) return 1;
  if (y === null) return -1;
  return x - y;
}

export function addDays(date, days) {
  const idx = toDayIndex(date);
  return idx === null ? null : fromDayIndex(idx + days);
}

export function diffDays(a, b) {
  const x = toDayIndex(a), y = toDayIndex(b);
  return x === null || y === null ? null : x - y;
}

// Human-ish span between two dates: {years, months, days} of |a-b|.
export function spanParts(days) {
  const sign = days < 0 ? -1 : 1;
  let n = Math.abs(days);
  const years = Math.floor(n / DAYS_PER_YEAR); n -= years * DAYS_PER_YEAR;
  const months = Math.floor(n / DAYS_PER_MONTH); n -= months * DAYS_PER_MONTH;
  return { sign, years, months, days: n };
}
