"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const asar = require("@electron/asar");
const { channelFor } = require("../src/channel");

function verify(archive) {
  const entries = asar.listPackage(archive).map((name) => name.replaceAll("\\", "/").replace(/^\//, ""));
  for (const required of ["src/main.js", "src/preload.js", "bridge/index.html", "bridge/overlay.html", "bridge/js/main.js", "bridge/js/overlay.js", "bridge/js/locales/en.js", "bridge/packs/themes/blue-white-star/theme.json"]) {
    assert.ok(entries.includes(required), `Missing Bridge resource: ${required}`);
  }
  assert.ok(!entries.some((name) => /^(renderer|tests|tools)(\/|$)|^bridge\/tests(\/|$)/.test(name)), "Development/retired files leaked into package");
  const manifest = JSON.parse(asar.extractFile(archive, "package.json"));
  assert.equal(manifest.main, "src/main.js");
  assert.equal(manifest.ogasChannel, channelFor(manifest.version).id, "packaged channel does not follow the version");
  assert.equal(manifest.name, channelFor(manifest.version).userDataName, "packaged name must be the channel's own data directory name");
  console.log(JSON.stringify({ archive, entries: entries.length, frontend: "bridge", version: manifest.version, channel: manifest.ogasChannel, verified: true }));
}
if (require.main === module) verify(path.resolve(process.argv[2] || path.join(__dirname, "../../../dist/desktop/win-unpacked/resources/app.asar")));
module.exports = { verify };
