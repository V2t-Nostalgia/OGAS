#!/usr/bin/env node
// Headless-Chromium capture over the DevTools protocol (no npm packages).
//
//   node tools/capture.mjs --url http://127.0.0.1:8765/ --out shot.png [--width 1366 --height 768 --dpr 1 --wait 2500]
//   node tools/capture.mjs --script steps.json [--width ... --dpr ...]
//
// A script is a JSON array executed in one browser session:
//   {"goto": url} {"wait": ms} {"waitFor": "js expression"} {"eval": "js"}
//   {"click": "css selector"} {"type": "text"} {"key": "Escape"}
//   {"viewport": {"width", "height", "dpr"}} {"shot": "out.png"} {"emulate": {"reducedMotion": true}}
// Console messages and uncaught exceptions are printed to stdout as JSON lines.
// Environment: CHROME_BIN (see /dev/shm/ogas-tools/env.sh).

import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

function argument(name, fallback) {
  const index = process.argv.indexOf(`--${name}`);
  return index > 0 && process.argv[index + 1] !== undefined ? process.argv[index + 1] : fallback;
}

const chrome = process.env.CHROME_BIN;
if (!chrome) {
  console.error("CHROME_BIN is not set");
  process.exit(2);
}
let steps;
if (argument("script")) {
  steps = JSON.parse(fs.readFileSync(argument("script"), "utf8"));
} else {
  steps = [{ goto: argument("url") }, { wait: Number(argument("wait", 2500)) }, { shot: argument("out", "capture.png") }];
}
const viewport = { width: Number(argument("width", 1366)), height: Number(argument("height", 768)), dpr: Number(argument("dpr", 1)) };
const profile = fs.mkdtempSync(path.join(process.env.OGAS_CAPTURE_TMP || os.tmpdir(), "ogas-capture-"));

const browser = spawn(chrome, [
  "--headless", "--no-sandbox", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--disable-dev-shm-usage", "--hide-scrollbars", "--mute-audio",
  "--autoplay-policy=no-user-gesture-required", "--remote-debugging-port=0",
  `--user-data-dir=${profile}`, "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });

const endpoint = await new Promise((resolve, reject) => {
  let buffer = "";
  const timer = setTimeout(() => reject(new Error("Chromium did not expose DevTools")), 30_000);
  browser.stderr.on("data", (chunk) => {
    buffer += chunk;
    const match = buffer.match(/DevTools listening on (ws:\/\/\S+)/);
    if (match) {
      clearTimeout(timer);
      resolve(match[1]);
    }
  });
  browser.on("exit", (code) => reject(new Error(`Chromium exited (${code})`)));
});

const port = new URL(endpoint).port;
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const page = targets.find((target) => target.type === "page");
const socket = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.onopen = resolve;
  socket.onerror = reject;
});

let nextId = 0;
const pending = new Map();
const waiters = new Set();
socket.onmessage = (message) => {
  const data = JSON.parse(message.data);
  if (data.id && pending.has(data.id)) {
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) reject(new Error(data.error.message));
    else resolve(data.result);
    return;
  }
  if (data.method === "Runtime.consoleAPICalled") {
    const text = data.params.args.map((item) => item.value ?? item.description ?? item.type).join(" ");
    console.log(JSON.stringify({ console: data.params.type, text }));
  } else if (data.method === "Runtime.exceptionThrown") {
    const detail = data.params.exceptionDetails;
    console.log(JSON.stringify({ exception: detail.exception?.description || detail.text, url: detail.url, line: detail.lineNumber }));
  } else if (data.method === "Log.entryAdded") {
    console.log(JSON.stringify({ log: data.params.entry.level, text: data.params.entry.text, url: data.params.entry.url }));
  }
  for (const waiter of waiters) waiter(data);
};
function send(method, params = {}) {
  const id = ++nextId;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
async function evaluate(expression) {
  const result = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}
async function setViewport(value) {
  Object.assign(viewport, value);
  await send("Emulation.setDeviceMetricsOverride", {
    width: viewport.width, height: viewport.height, deviceScaleFactor: viewport.dpr, mobile: false,
  });
}

await send("Page.enable");
await send("Runtime.enable");
await send("Log.enable");
await setViewport({});
let failed = false;
try {
  for (const step of steps) {
    if (step.goto) {
      const loaded = new Promise((resolve) => {
        const waiter = (data) => {
          if (data.method === "Page.loadEventFired") {
            waiters.delete(waiter);
            resolve();
          }
        };
        waiters.add(waiter);
      });
      await send("Page.navigate", { url: step.goto });
      await loaded;
    } else if (step.wait) {
      await new Promise((resolve) => setTimeout(resolve, step.wait));
    } else if (step.waitFor) {
      const deadline = Date.now() + (step.timeout || 30_000);
      while (!(await evaluate(`Boolean(${step.waitFor})`))) {
        if (Date.now() > deadline) throw new Error(`Timed out waiting for ${step.waitFor}`);
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    } else if (step.eval) {
      const value = await evaluate(step.eval);
      if (value !== undefined) console.log(JSON.stringify({ eval: step.eval.slice(0, 80), value }));
    } else if (step.click) {
      const box = await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(step.click)}); if (!el) return null; el.scrollIntoView({block: "center"}); const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
      if (!box) throw new Error(`No element matches ${step.click}`);
      for (const type of ["mousePressed", "mouseReleased"]) {
        await send("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
      }
    } else if (step.type) {
      await send("Input.insertText", { text: step.type });
    } else if (step.key) {
      for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: step.key, code: step.key });
    } else if (step.viewport) {
      await setViewport(step.viewport);
    } else if (step.emulate) {
      const features = [];
      if (step.emulate.reducedMotion !== undefined) features.push({ name: "prefers-reduced-motion", value: step.emulate.reducedMotion ? "reduce" : "no-preference" });
      await send("Emulation.setEmulatedMedia", { features });
    } else if (step.shot) {
      const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
      fs.mkdirSync(path.dirname(path.resolve(step.shot)), { recursive: true });
      fs.writeFileSync(step.shot, Buffer.from(shot.data, "base64"));
      console.log(JSON.stringify({ shot: step.shot, viewport }));
    }
  }
} catch (error) {
  failed = true;
  console.log(JSON.stringify({ error: error.message }));
} finally {
  socket.close();
  browser.kill("SIGKILL");
  // Windows keeps the profile locked until Chromium has fully exited.
  await new Promise((resolve) => (browser.exitCode !== null ? resolve() : browser.once("exit", resolve)));
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); }
  catch (error) { console.log(JSON.stringify({ warning: `profile not removed: ${error.code}`, profile })); }
}
process.exit(failed ? 1 : 0);
