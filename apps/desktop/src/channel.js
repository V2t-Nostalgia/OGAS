"use strict";

// Release channel identity, decided by the version alone (D-008, 2026-11-20 evening):
// a prerelease version (any "-suffix") installs and runs as the separate test channel,
// so it never shares program files, shortcuts, uninstall entry or data with a stable OGAS.
// Every identity-derived name (installer metadata, userData and everything under it,
// the single-instance lock, the Windows AppUserModelID) comes from here.
const path = require("node:path");

const CHANNELS = Object.freeze({
  stable: Object.freeze({
    id: "stable",
    appId: "org.ogas.platform",
    productName: "OGAS",
    // Electron's default for the package name; the existing stable data directory.
    userDataName: "ogas-desktop",
  }),
  alpha: Object.freeze({
    id: "alpha",
    appId: "org.ogas.platform.alpha",
    productName: "OGAS Alpha",
    userDataName: "ogas-desktop-alpha",
  }),
});

const SEMVER = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?$/;

function channelFor(version) {
  const match = SEMVER.exec(String(version));
  if (!match) throw new Error(`Not a semantic version: ${JSON.stringify(version)}`);
  return match[4] === undefined ? CHANNELS.stable : CHANNELS.alpha;
}

// Where Electron's userData lives: an explicit --user-data-dir wins (isolated runs and tests);
// otherwise <appData>/<channel userDataName>.
function userDataDirectory({ version, appData, override }) {
  return override ? path.resolve(override) : path.join(appData, channelFor(version).userDataName);
}

module.exports = { CHANNELS, channelFor, userDataDirectory };
