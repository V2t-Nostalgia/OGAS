// Release channel shown next to the version (desktop app:info.channel, T-039).
// A prerelease desktop runs as the separate test channel; its version lines say so.
export const CHANNEL_VERSION_KEYS = Object.freeze(['login.version', 'set.desktop_version_value']);

export function channelVersionKey(base, info) {
  return info && info.channel === 'alpha' ? `${base}.alpha` : base;
}
