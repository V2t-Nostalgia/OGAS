"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { CHANNELS, channelFor, userDataDirectory } = require("../src/channel");

const root = path.resolve(__dirname, "..");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const APPDATA = path.join("C:", "Users", "someone", "AppData", "Roaming");

test("an archived desktop uses its source commit without invoking Git on the destination", () => {
  const id = "0123456789abcdef0123456789abcdef01234567";
  const code = fs.readFileSync(path.join(root, "src/build-id.js"), "utf8").replace("$Format:%H$", id);
  const env = {};
  const context = { module: {}, process: { env }, require: () => ({ execFileSync: assert.fail }) };
  require("node:vm").runInNewContext(code, context);
  assert.equal(context.module.exports.desktopBuildId(), "git-0123456789ab");
  env.OGAS_DESKTOP_BUILD_ID = "git-abcdef123456";
  assert.equal(context.module.exports.desktopBuildId(), env.OGAS_DESKTOP_BUILD_ID);
  env.OGAS_DESKTOP_BUILD_ID = "rc11-stellaris-4.6.1";
  assert.equal(context.module.exports.desktopBuildId(), env.OGAS_DESKTOP_BUILD_ID);
});

test("a prerelease version selects the test channel, a release the stable channel", () => {
  for (const version of ["0.6.0-alpha.2", "0.6.0-beta.1", "0.6.0-rc.1", "1.0.0-alpha"]) assert.equal(channelFor(version).id, "alpha", version);
  for (const version of ["0.6.0", "1.2.3", "0.6.0+build.7"]) assert.equal(channelFor(version).id, "stable", version);
  for (const version of ["0.6", "v0.6.0", "0.6.0a2", "", null]) assert.throws(() => channelFor(version), /Not a semantic version/);
});

test("the two channels share no identity and no data directory", () => {
  const { stable, alpha } = CHANNELS;
  for (const key of ["appId", "productName", "userDataName"]) assert.notEqual(stable[key], alpha[key], key);
  assert.equal(stable.userDataName, "ogas-desktop", "the stable channel keeps the existing data directory");
  const stableDir = userDataDirectory({ version: "0.6.0", appData: APPDATA });
  const alphaDir = userDataDirectory({ version: "0.6.0-alpha.2", appData: APPDATA });
  assert.equal(stableDir, path.join(APPDATA, "ogas-desktop"));
  assert.equal(alphaDir, path.join(APPDATA, "ogas-desktop-alpha"));
  for (const [a, b] of [[stableDir, alphaDir], [alphaDir, stableDir]]) assert.ok(!(a + path.sep).startsWith(b + path.sep), `${a} inside ${b}`);
  assert.equal(userDataDirectory({ version: "0.6.0-alpha.2", appData: APPDATA, override: "isolated" }), path.resolve("isolated"));
});

test("installer identity is derived from package.json version", () => {
  const builder = require(path.join(root, "electron-builder.config.cjs"));
  const channel = channelFor(manifest.version);
  assert.equal(builder.appId, channel.appId);
  assert.equal(builder.productName, channel.productName);
  assert.equal(builder.nsis.shortcutName, channel.productName);
  assert.equal(builder.nsis.uninstallDisplayName, `${channel.productName} ${builder.extraMetadata.ogasRelease}`);
  if (builder.extraMetadata.ogasRelease !== manifest.version) {
    assert.equal(builder.buildVersion, builder.extraMetadata.ogasRelease);
    const packager = { appInfo: { version: manifest.version } };
    builder.afterPack({ packager });
    assert.equal(packager.appInfo.version, builder.buildVersion);
    assert.equal(builder.buildNumber, builder.buildVersion.split(".")[3]);
  }
  assert.equal(builder.extraMetadata.ogasChannel, channel.id);
  // electron-builder derives the installer cache and the uninstaller's --delete-app-data target from it.
  assert.equal(builder.extraMetadata.name, channel.userDataName);
  assert.equal(builder.nsis.deleteAppDataOnUninstall, false);
});

test("stable releases and acceptance candidates expose automatic turn controls", () => {
  const config = require.resolve("../electron-builder.config.cjs");
  const original = process.env.OGAS_ACCEPTANCE_CANDIDATE;
  try {
    delete process.env.OGAS_ACCEPTANCE_CANDIDATE;
    delete require.cache[config];
    const release = require(config).extraMetadata;
    assert.equal(release.ogasAutomaticPause, channelFor(manifest.version).id === "stable");
    assert.equal(release.ogasAcceptanceCandidate, false);
    process.env.OGAS_ACCEPTANCE_CANDIDATE = "batch-03";
    delete require.cache[config];
    assert.equal(require(config).extraMetadata.ogasAutomaticPause, true);
  } finally {
    if (original === undefined) delete process.env.OGAS_ACCEPTANCE_CANDIDATE;
    else process.env.OGAS_ACCEPTANCE_CANDIDATE = original;
    delete require.cache[config];
  }
});

test("an unnumbered build uses the same commit in the app, setup name and file description", () => {
  const config = require.resolve("../electron-builder.config.cjs");
  const original = process.env.OGAS_DESKTOP_BUILD_ID;
  delete process.env.OGAS_DESKTOP_BUILD_ID;
  delete require.cache[config];
  try {
    const builder = require(config);
    const head = require("node:child_process").execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8", windowsHide: true });
    const id = `git-${head.slice(0, 12)}`;
    assert.equal(builder.extraMetadata.ogasBuildId, id);
    assert.ok(builder.extraMetadata.description.includes(id));
    assert.ok(builder.win.artifactName.includes(id));
    assert.equal(builder.extraMetadata.version, undefined);
  } finally {
    if (original !== undefined) process.env.OGAS_DESKTOP_BUILD_ID = original;
    delete require.cache[config];
  }
});

test("a targeted candidate labels the artifact without changing its upgrade identity", () => {
  const config = require.resolve(path.join(root, "electron-builder.config.cjs"));
  const original = process.env.OGAS_DESKTOP_BUILD_ID;
  process.env.OGAS_DESKTOP_BUILD_ID = "rc11-stellaris-4.6.1";
  delete require.cache[config];
  try {
    const builder = require(config);
    assert.equal(builder.extraMetadata.ogasBuildId, "rc11-stellaris-4.6.1");
    assert.ok(builder.extraMetadata.description.includes("rc11-stellaris-4.6.1"));
    assert.equal(builder.win.artifactName, "OGAS-${version}-rc11-stellaris-4.6.1-${arch}-setup.${ext}");
    assert.equal(builder.appId, channelFor(manifest.version).appId);
    assert.equal(builder.extraMetadata.name, channelFor(manifest.version).userDataName);
  } finally {
    if (original === undefined) delete process.env.OGAS_DESKTOP_BUILD_ID;
    else process.env.OGAS_DESKTOP_BUILD_ID = original;
    delete require.cache[config];
  }
});

test("the main process takes userData and the AppUserModelID from the channel", () => {
  const main = fs.readFileSync(path.join(root, "src/main.js"), "utf8");
  assert.match(main, /const CHANNEL = channelFor\(app\.getVersion\(\)\);/);
  assert.match(main, /CHANNEL_USER_DATA = USER_DATA_OVERRIDE \? null : userDataDirectory\(\{ version: app\.getVersion\(\), appData: app\.getPath\("appData"\) \}\)/);
  assert.match(main, /app\.setPath\("userData", USER_DATA_OVERRIDE \? path\.resolve\(USER_DATA_OVERRIDE\) : CHANNEL_USER_DATA\)/);
  // Reading appData before userData is set broke the single-instance lock in isolated runs (T-039).
  assert.equal((main.match(/app\.getPath\("appData"\)/g) || []).length, 1);
  assert.match(main, /app\.setAppUserModelId\(CHANNEL\.appId\)/);
  assert.ok(main.indexOf('app.setPath("userData"') < main.indexOf("requestSingleInstanceLock"), "the instance lock follows userData");
});

test("desktop version is the npm form of the single release version iag.__version__", () => {
  const lock = JSON.parse(fs.readFileSync(path.join(root, "package-lock.json"), "utf8"));
  const python = /^__version__ = "([^"]+)"$/m.exec(fs.readFileSync(path.join(root, "../../src/iag/__init__.py"), "utf8"))[1];
  const [, core, label, number] = /^(\d+\.\d+\.\d+(?:\+hotfix\.\d+)?)(?:(a|b|rc)(\d+))?$/.exec(python.replace(/^(\d+\.\d+\.\d+)\.(\d+)$/, (_, base, n) => Number(n) ? base + "+hotfix." + n : base));
  const expected = label ? `${core}-${{ a: "alpha", b: "beta", rc: "rc" }[label]}.${number}` : core;
  assert.equal(require("../electron-builder.config.cjs").extraMetadata.ogasRelease, label ? expected : python);
  assert.equal(manifest.version, expected);
  assert.equal(lock.version, expected);
  assert.equal(lock.packages[""].version, expected);
});
