"use strict";

const { execFileSync } = require("node:child_process");

// git archive expands this field so a source build can also run outside a checkout.
const archivedHead = "$Format:%H$";

function desktopBuildId() {
  const candidate = process.env.OGAS_DESKTOP_BUILD_ID;
  if (candidate) {
    if (!/^(?:git-[0-9a-f]{12}|rc[1-9][0-9]*(?:-stellaris-[0-9]+\.[0-9]+\.[0-9]+)?)$/.test(candidate)) {
      throw new Error("Invalid OGAS desktop build identifier");
    }
    return candidate;
  }
  const head = /^[0-9a-f]{40}$/.test(archivedHead) ? archivedHead : execFileSync("git", ["rev-parse", "HEAD"], {
    cwd: __dirname, encoding: "utf8", windowsHide: true,
  });
  return `git-${head.slice(0, 12)}`;
}

module.exports = { desktopBuildId };
