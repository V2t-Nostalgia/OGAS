"use strict";
const path = require("node:path");
require("./bridge-smoke").run({
  executablePath: path.resolve(process.argv[2] || path.join(__dirname, "../../../dist/desktop/win-unpacked/OGAS.exe")),
}).catch((error) => { console.error(error); process.exitCode = 1; });
