// Link state + dimming state machine (contract §6). DOM-free.
//
// States:
//   boot       — before the first healthy classification
//   live       — backend ready, observation healthy, identity verified, native authority for the player
//   observing  — as live but without native write authority (read + OGAS-internal actions work)
//   lost       — backend not ready / observation failing / identity not verified → read-only bridge
//   verifying  — inputs look healthy again after `lost`; waiting for a fresh GET identity check
//   mismatch   — reconnection found a different session/empire → route to the identity flow

export const LINK = Object.freeze({
  BOOT: 'boot', LIVE: 'live', OBSERVING: 'observing', LOST: 'lost', VERIFYING: 'verifying', MISMATCH: 'mismatch',
});

export const ILLUMINATION = Object.freeze({ boot: 1, live: 1, observing: 1, verifying: 0.55, lost: 0.38, mismatch: 0.38 });
export const DIM_MS = 3000;       // lost: dim over ~3 s (contract asks 2–4 s)
export const RESTORE_MS = 2400;   // restore gradually

// Pure classification of the current inputs.
// inputs: { backendPhase, status, statusError, observation, overviewError, identity, expected }
//   status       — GET status data (may be null)
//   observation  — bridge/overview.observation (may be null when the route is unavailable)
//   identity     — latest GET identity .identity (may be null)
//   expected     — {session_id, country_id} confirmed at login
export function classifyLink(inputs) {
  const reasons = [];
  const { backendPhase, status, statusError, observation, identity, expected } = inputs || {};
  if (backendPhase !== 'ready') reasons.push({ code: 'backend_not_ready', detail: backendPhase || 'unknown' });
  if (statusError) reasons.push({ code: 'status_unreachable', detail: statusError });
  const obsError = (status && status.errors && status.errors.observation) || (observation && observation.error) || null;
  if (obsError) reasons.push({ code: 'observation_failing', detail: obsError });
  if (!identity) reasons.push({ code: 'identity_missing', detail: null });
  else if (!identity.verified) reasons.push({ code: 'identity_unverified', detail: identity.reason || null });
  else if (expected && !sameIdentity(identity, expected)) reasons.push({ code: 'identity_changed', detail: identity.name || null });

  if (reasons.length) return { state: LINK.LOST, reasons, writeAllowed: false };

  const session = (status && status.session) || {};
  const playerId = expected ? expected.country_id : identity.country_id;
  const authorized = Array.isArray(session.authorized_country_ids) && session.authorized_country_ids.map(Number).includes(Number(playerId));
  if (session.write_allowed && authorized) return { state: LINK.LIVE, reasons: [], writeAllowed: true };
  return {
    state: LINK.OBSERVING,
    reasons: [{ code: 'no_native_authority', detail: session.reason || null }],
    writeAllowed: false,
  };
}

export function sameIdentity(identity, expected) {
  if (!identity || !expected) return false;
  return String(identity.session_id) === String(expected.session_id) && Number(identity.country_id) === Number(expected.country_id);
}

export function createLinkMachine({ now = () => Date.now(), expected = null } = {}) {
  let state = LINK.BOOT;
  let reasons = [];
  let writeAllowed = false;
  let lastSync = { wall: null, gameDate: null };
  let lostAt = null;
  let pendingVerify = false;
  let afterVerify = null;
  let exp = expected;
  const listeners = new Set();

  function snapshot() {
    return { state, reasons, writeAllowed, lastSync: { ...lastSync }, lostAt, illumination: ILLUMINATION[state], readOnly: isReadOnly(state), pendingVerify };
  }
  function set(next) {
    const prev = state;
    state = next;
    if (prev !== next) listeners.forEach((fn) => fn(snapshot(), prev));
    return prev !== next;
  }

  return {
    get state() { return state; },
    snapshot,
    setExpected(e) { exp = e; },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },

    // Feed the latest inputs. Returns {state, changed, needsVerify}.
    feed(inputs) {
      const c = classifyLink({ ...inputs, expected: exp });
      reasons = c.reasons;
      const healthy = c.state !== LINK.LOST;
      if (healthy) {
        const gd = (inputs.observation && inputs.observation.game_date) || (inputs.status && inputs.status.session && inputs.status.session.game_date) || lastSync.gameDate;
        lastSync = { wall: now(), gameDate: gd || null };
      }
      let changed = false;
      let needsVerify = false;
      if (state === LINK.MISMATCH) return { state, changed: false, needsVerify: false };
      if (!healthy) {
        writeAllowed = false;
        if (state !== LINK.LOST) { lostAt = now(); changed = set(LINK.LOST); }
        pendingVerify = false;
      } else if (state === LINK.LOST || state === LINK.VERIFYING) {
        // Healthy inputs after loss: require an explicit fresh identity verification.
        if (state === LINK.LOST) changed = set(LINK.VERIFYING);
        pendingVerify = true;
        needsVerify = true;
        writeAllowed = false;
        afterVerify = c;
      } else {
        writeAllowed = c.writeAllowed;
        changed = set(c.state);
      }
      return { state, changed, needsVerify };
    },

    // Result of the fresh GET identity performed because of needsVerify.
    resolveVerification(identity) {
      if (state !== LINK.VERIFYING) return { state, restored: false };
      pendingVerify = false;
      if (identity && identity.verified && sameIdentity(identity, exp)) {
        const c = afterVerify || { state: LINK.OBSERVING, writeAllowed: false };
        writeAllowed = c.writeAllowed;
        lostAt = null;
        set(c.state);
        return { state, restored: true };
      }
      if (identity && identity.verified === false) {
        // Same identity but not verifiable right now → remain lost.
        set(LINK.LOST);
        return { state, restored: false };
      }
      set(LINK.MISMATCH);
      return { state, restored: false, mismatch: true };
    },
  };
}

export function isReadOnly(state) {
  return state === LINK.LOST || state === LINK.VERIFYING || state === LINK.MISMATCH || state === LINK.BOOT;
}

// Which classes of action are allowed in a link state.
//  'game'     — native game writes (need live authority)
//  'platform' — OGAS-internal mutations (chat, diplomacy notes, planning) — need a healthy link
//  'read'     — always
export function canPerform(state, kind) {
  if (kind === 'read') return true;
  if (kind === 'game') return state === LINK.LIVE;
  if (kind === 'platform') return state === LINK.LIVE || state === LINK.OBSERVING;
  return false;
}

// Smooth dimming curve: value at time t (ms) of a tween from→to over duration.
export function dimLevel(from, to, elapsedMs, durationMs) {
  if (durationMs <= 0) return to;
  const x = Math.min(1, Math.max(0, elapsedMs / durationMs));
  const e = x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; // easeInOutCubic
  return from + (to - from) * e;
}

export function transitionDuration(fromState, toState) {
  const a = ILLUMINATION[fromState] ?? 1, b = ILLUMINATION[toState] ?? 1;
  if (b < a) return DIM_MS;
  if (b > a) return RESTORE_MS;
  return 0;
}
