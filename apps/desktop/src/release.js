"use strict";

const fs = require("node:fs");
const path = require("node:path");

// SemVer drops a zero fourth component. Read the public Windows version before packaging.
function desktopRelease(version) {
  const source = fs.readFileSync(path.join(__dirname, "../../../src/iag/__init__.py"), "utf8");
  const [, release] = /^__version__ = "([^"]+)"$/m.exec(source);
  return /^\d+\.\d+\.\d+\.\d+$/.test(release) ? release : version;
}

module.exports = { desktopRelease };
