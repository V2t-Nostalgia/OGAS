"use strict";

// Serves the bridge web root and community packs from the privileged
// ogas://app/ origin. Only known static file types are served; HTML carries the
// bridge CSP and user pack files can never execute script.

const fs = require("node:fs");
const path = require("node:path");
const { MIME_TYPES } = require("./packs");
const { CONTENT_SECURITY_POLICY } = require("./security");

const SCHEME = "ogas";
const HOST = "app";
const WEB_TYPES = Object.freeze({
  ...MIME_TYPES,
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
});

function resolveRequest(url, { webRoot, packs }) {
  const parsed = new URL(url);
  if (parsed.protocol !== `${SCHEME}:` || parsed.host !== HOST) return null;
  let pathname;
  try {
    pathname = decodeURIComponent(parsed.pathname);
  } catch {
    return null;
  }
  const relative = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
  if (relative.startsWith(packs.userUrl)) {
    const pack = packs.resolve(relative);
    if (!pack) return null;
    return { file: pack.file, type: pack.type, headers: { "Content-Security-Policy": "script-src 'none'" } };
  }
  const root = path.resolve(webRoot);
  const file = path.resolve(root, relative);
  if (file !== root && !file.startsWith(root + path.sep)) return null;
  const type = WEB_TYPES[path.extname(file).toLowerCase()];
  if (!type) return null;
  const headers = type.startsWith("text/html") ? { "Content-Security-Policy": CONTENT_SECURITY_POLICY } : {};
  return { file, type, headers };
}

function createProtocolHandler(options) {
  return async (request) => {
    const target = resolveRequest(request.url, options);
    if (!target) return new Response("Not found", { status: 404 });
    try {
      const body = await fs.promises.readFile(target.file);
      return new Response(body, {
        status: 200,
        headers: { "Content-Type": target.type, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff", ...target.headers },
      });
    } catch {
      return new Response("Not found", { status: 404 });
    }
  };
}

module.exports = { HOST, SCHEME, WEB_TYPES, createProtocolHandler, resolveRequest };
