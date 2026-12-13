// Overview projection helpers (contract §5.3). DOM-free.

export const RESOURCE_ORDER = ['energy', 'minerals', 'food', 'consumer_goods', 'alloys', 'influence', 'unity',
  'physics_research', 'society_research', 'engineering_research', 'volatile_motes', 'exotic_gases', 'rare_crystals'];
export const PRIMARY_RESOURCES = ['energy', 'minerals', 'food', 'alloys', 'consumer_goods', 'influence', 'unity'];

export const SEVERITY_ORDER = { critical: 0, warning: 1, notice: 2, info: 3 };

// Peace → economy emphasis; war → military emphasis; unknown → balanced.
export function emphasisFor(overview) {
  const posture = overview && overview.posture;
  if (posture === 'war' || (overview && Array.isArray(overview.wars) && overview.wars.length)) return 'military';
  if (posture === 'peace') return 'economy';
  return 'balanced';
}

export function orderResources(resources) {
  const list = Array.isArray(resources) ? resources.filter((r) => r && r.key) : [];
  const rank = (k) => {
    const i = RESOURCE_ORDER.indexOf(k);
    if (i >= 0) return i;
    if (k.startsWith('sr_')) return 100;
    return 200;
  };
  return [...list].sort((a, b) => rank(a.key) - rank(b.key) || a.key.localeCompare(b.key));
}

export function splitResources(resources) {
  const ordered = orderResources(resources);
  return {
    primary: ordered.filter((r) => PRIMARY_RESOURCES.includes(r.key)),
    research: ordered.filter((r) => r.key.endsWith('_research')),
    strategic: ordered.filter((r) => !PRIMARY_RESOURCES.includes(r.key) && !r.key.endsWith('_research')),
  };
}

// Trend class for a monthly net value.
export function trend(net) {
  if (net === null || net === undefined || !Number.isFinite(Number(net))) return 'unknown';
  const n = Number(net);
  if (n > 0.05) return 'up';
  if (n < -0.05) return 'down';
  return 'flat';
}

// Months until a stockpile runs out at a negative net, or null.
export function monthsToDepletion(stockpile, net) {
  const s = Number(stockpile), n = Number(net);
  if (!Number.isFinite(s) || !Number.isFinite(n) || n >= 0) return null;
  return Math.max(0, s / -n);
}

export function sortAttention(items) {
  return [...(Array.isArray(items) ? items : [])].sort((a, b) => (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9));
}

export const DEPT_ORDER = ['supreme_leader', 'economy', 'diplomacy', 'military'];
export function orderDepartments(depts) {
  const list = Array.isArray(depts) ? depts : [];
  return [...list].sort((a, b) => {
    const x = DEPT_ORDER.indexOf(a.role), y = DEPT_ORDER.indexOf(b.role);
    return (x < 0 ? 99 : x) - (y < 0 ? 99 : y);
  });
}

// Is the diplomacy workspace meaningful? (≥1 counterpart identity)
export function managedLocked(session) {
  return !!(session?.autonomy_revocation_reason || session?.multiplayer_guard?.room_state || session?.sticky_locked || session?.multiplayer_guard?.sticky_locked
    || session?.desktop_execution?.reason === 'multiplayer_locked');
}

export function diplomacyVisible(overview, session) {
  return !managedLocked(session) && !!overview?.diplomacy?.available;
}

export function sectionState(section) {
  if (section === undefined || section === null) return 'missing';
  if (section.error) return 'error';
  if (section.available === false) return 'unavailable';
  return 'ok';
}

// Filename of the save currently being observed (follows latest autosave / manual save),
// falling back to the initial login save label only until observation data arrives.
function saveBaseName(value) {
  if (typeof value !== 'string' || !value.trim()) return null;
  const parts = value.replace(/\\/g, '/').split('/').filter(Boolean);
  return parts.length ? parts[parts.length - 1] : null;
}

export function observedSaveLabel(overview, status, fallback = null) {
  const obs = overview && overview.observation;
  const session = status && status.session;
  return (obs && (obs.save_name || saveBaseName(obs.source)))
    || (session && (session.save_name || saveBaseName(session.save_path)))
    || fallback
    || null;
}
