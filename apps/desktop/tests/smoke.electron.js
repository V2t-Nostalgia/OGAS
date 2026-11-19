"use strict";
require("./bridge-smoke").run().catch((error) => { console.error(error); process.exitCode = 1; });
