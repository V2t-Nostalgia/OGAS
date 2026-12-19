"use strict";

// Installer identity follows the release channel of package.json "version" (src/channel.js):
// a prerelease gets its own appId (and so its own uninstall entry), product name, executable,
// default install directory, shortcuts and uninstaller, independent from a stable install.
const { version } = require("./package.json");
const { channelFor } = require("./src/channel");

const channel = channelFor(version);
const release = require("./src/release").desktopRelease(version);
const { desktopBuildId } = require("./src/build-id");
const buildId = desktopBuildId();
const acceptanceCandidate = Boolean(process.env.OGAS_ACCEPTANCE_CANDIDATE);

module.exports = {
  ...(release !== version ? {
    buildVersion: release,
    buildNumber: release.split(".")[3],
    // The packaged npm manifest keeps SemVer. NSIS uses the four-part Windows release.
    afterPack({ packager }) { packager.appInfo.version = release; },
  } : {}),
  appId: channel.appId,
  productName: channel.productName,
  // The packaged package name feeds electron-builder's per-name paths: the installer cache
  // (%LOCALAPPDATA%\<name>-updater) and the uninstaller's --delete-app-data target
  // (%APPDATA%\<name>). It must be the channel's own data directory name, never the stable one.
  extraMetadata: { ogasRelease: release, name: channel.userDataName, ogasChannel: channel.id, ogasAutomaticPause: channel.id === "stable" || acceptanceCandidate,
    ogasBuildId: buildId, ogasAcceptanceCandidate: acceptanceCandidate,
    // NSIS writes the packaged description to FileDescription in Windows properties.
    description: `${channel.productName} ${release} (${buildId})` },
  asar: true,
  electronDist: "node_modules/electron/dist",
  directories: { output: "../../dist/desktop", buildResources: "build" },
  files: ["src/**/*", "bridge/**/*", "!bridge/tests{,/**}", "!bridge/QUESTIONS.md", "package.json"],
  extraResources: [
    { from: "../../dist/platform-backend", to: "backend", filter: ["**/*"] },
    { from: "../../dist/desktop-optional-modules", to: "optional-modules", filter: ["*.zip", "module-archives.json"] },
  ],
  win: {
    target: [{ target: "nsis", arch: ["x64"] }],
    icon: "build/icon.ico",
    artifactName: "OGAS-${version}-" + buildId + "-${arch}-setup.${ext}",
  },
  nsis: {
    oneClick: false,
    perMachine: false,
    allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true,
    createStartMenuShortcut: true,
    shortcutName: channel.productName,
    uninstallDisplayName: `${channel.productName} ${release}`,
    deleteAppDataOnUninstall: false,
    runAfterFinish: true,
  },
};
