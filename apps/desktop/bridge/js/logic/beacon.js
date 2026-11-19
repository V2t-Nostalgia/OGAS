// In-game overlay: link and beacon state, notice selection. DOM-free.
//
// Beacon states (in order of precedence):
//   offline — no live link to a confirmed empire (platform down, observation failing, no identity)
//   alert   — a major development arrived moments ago; momentary, then settles to pending
//   pending — something waits for the player: unacknowledged notices, unread important events,
//             or a department exchange still running
//   quiet   — nothing waits
//
// Nothing here changes read/acknowledged state; the overlay only marks an event read
// when the player deliberately opens it (same rule as the bridge event center).

import { classifyLink, LINK } from './linkstate.js';
import { SEVERITY_RANK } from './notifications.js';

export const BEACON = Object.freeze({ OFFLINE: 'offline', ALERT: 'alert', PENDING: 'pending', QUIET: 'quiet' });
export const ALERT_MS = 9000;

const rank = (s) => SEVERITY_RANK[s] ?? 0;
const needsAck = (e) => !!(e && e.requires_attention && !e.acknowledged);

// The overlay follows whichever empire is confirmed right now (it has no login of its own).
// Returns {state, bound, reasons}: state is a LINK value, or 'unbound' when no empire is confirmed.
export function overlayLink({ backendPhase, status, statusError, identity, primed = true }) {
  if (!primed) return { state: LINK.BOOT, bound: false, reasons: [] };
  const r = classifyLink({ backendPhase, status, statusError, identity, expected: null });
  const bound = !!(identity && identity.country_id !== undefined && identity.country_id !== null);
  if (!bound && backendPhase === 'ready' && !statusError) return { state: 'unbound', bound: false, reasons: r.reasons };
  return { state: r.state, bound, reasons: r.reasons };
}

// A development worth a perceptible (momentary) beacon alert.
export function isMajor(ev) {
  if (!ev || ev.read || ev.acknowledged) return false;
  return !!ev.requires_attention || rank(ev.severity) >= SEVERITY_RANK.warning;
}

// An event the player still has to look at.
export function isPendingNotice(ev, minSeverity = 'notice') {
  if (!ev) return false;
  if (needsAck(ev)) return true;
  return !ev.read && rank(ev.severity) >= (SEVERITY_RANK[minSeverity] ?? 1);
}

export function pendingCount(events, { minSeverity = 'notice' } = {}) {
  let n = 0;
  for (const e of events || []) if (isPendingNotice(e, minSeverity)) n++;
  return n;
}

// Notices shown in the overlay: important events, read or not (an opened notice stays
// listed), with unacknowledged attention items first, then newest.
export function noticeList(events, { minSeverity = 'notice', limit = 30 } = {}) {
  const min = SEVERITY_RANK[minSeverity] ?? 1;
  return (events || [])
    .filter((e) => e && (needsAck(e) || rank(e.severity) >= min))
    .sort((a, b) => (Number(needsAck(b)) - Number(needsAck(a))) || ((b.seq ?? 0) - (a.seq ?? 0)))
    .slice(0, limit);
}

export function beaconState({ link, pending = 0, jobRunning = false, alertUntil = 0, now = Date.now() }) {
  if (link === 'unbound' || link === LINK.LOST || link === LINK.MISMATCH || link === LINK.VERIFYING) return BEACON.OFFLINE;
  if (alertUntil && now < alertUntil) return BEACON.ALERT;
  if (pending > 0 || jobRunning) return BEACON.PENDING;
  return BEACON.QUIET;
}

// Electron accelerators read better with spaced separators: "Alt+Shift+O" → "Alt + Shift + O".
export function shortcutLabel(accelerator) {
  return typeof accelerator === 'string' && accelerator ? accelerator.split('+').map((s) => s.trim()).filter(Boolean).join(' + ') : '';
}
