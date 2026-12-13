"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");

test("Bridge is the only desktop web root and packaging surface", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(root, "package.json")));
  const lock = JSON.parse(fs.readFileSync(path.join(root, "package-lock.json")));
  assert.deepEqual(manifest.devDependencies, lock.packages[""].devDependencies);
  assert.equal(manifest.build, undefined, "packaging configuration lives in electron-builder.config.cjs");
  const builder = require(path.join(root, "electron-builder.config.cjs"));
  assert.ok(builder.files.includes("bridge/**/*"));
  assert.ok(!builder.files.some((entry) => entry.includes("renderer")));
  const main = fs.readFileSync(path.join(root, "src/main.js"), "utf8");
  assert.match(main, /BRIDGE_ROOT = path.join\(DESKTOP_ROOT, "bridge"\)/);
  assert.match(main, /webRoot: BRIDGE_ROOT/);
  for (const folder of ["src", "bridge", "tests", "tools"]) {
    for (const name of fs.readdirSync(path.join(root, folder), { recursive: true })) {
      if (!/\.(?:[cm]?js|html|json)$/.test(name)) continue;
      if (name.includes(`output${path.sep}`) || name === "frontend-baseline.test.js") continue;
      const text = fs.readFileSync(path.join(root, folder, name), "utf8");
      assert.doesNotMatch(text, /(?:\.\.\/|\.\.\\|apps\/desktop\/)renderer[\/\\]/, `${folder}/${name}`);
    }
  }
  const retired = path.join(root, "renderer");
  assert.ok(!fs.existsSync(retired) || fs.readdirSync(retired, { recursive: true }).every((name) => !fs.statSync(path.join(retired, name)).isFile()));
});
