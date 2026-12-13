"use strict";
const path = require("node:path");
const { version } = require("../package.json");
const { channelFor } = require("../src/channel");
// electron-builder names the executable after the channel's product name.
const unpacked = path.join(__dirname, "../../../dist/desktop/win-unpacked", `${channelFor(version).productName}.exe`);
require("./bridge-smoke").run({
  executablePath: path.resolve(process.argv[2] || unpacked),
}).catch((error) => { console.error(error); process.exitCode = 1; });
