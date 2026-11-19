"use strict";
require("./bridge-smoke").run({ locale: "zh-CN", verifyLocaleSwitch: true }).catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
