"use strict";
const { t } = require("./localization");

// Theme and startup-cinematic packs: data-only directories with an
// "ogas-pack/1" manifest. Builtin packs ship inside the bridge web root and use
// exactly the same loader as community packs installed into user data.

const fs = require("node:fs");
const path = require("node:path");
const zlib = require("node:zlib");

const PACK_FORMAT = "ogas-pack/1";
const KINDS = Object.freeze({ theme: "themes", cinematic: "cinematics" });
const ID_PATTERN = /^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$/;
const MAX_PACK_BYTES = 64 * 1024 * 1024;
const MAX_ENTRIES = 2000;
const MIME_TYPES = Object.freeze({
  ".json": "application/json; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".svg": "image/svg+xml",
  ".ogg": "audio/ogg",
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ttf": "font/ttf",
  ".otf": "font/otf",
  ".txt": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
});

class PackError extends Error {
  constructor(message) {
    super(message);
    this.name = "PackError";
  }
}

function kindDirectory(kind) {
  const directory = KINDS[kind];
  if (!directory) throw new PackError(t("desktop.pack_kind", { kind }));
  return directory;
}

function allowedFile(name) {
  return Object.hasOwn(MIME_TYPES, path.extname(name).toLowerCase());
}

function safeRelative(name) {
  const normalized = String(name).replace(/\\/g, "/");
  if (!normalized || normalized.startsWith("/") || /^[a-zA-Z]:/.test(normalized)) return null;
  const parts = normalized.split("/").filter((part) => part && part !== ".");
  if (parts.some((part) => part === ".." || /[\u0000-\u001f]/.test(part))) return null;
  return parts.join("/");
}

function validateManifest(manifest, expectedKind) {
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new PackError(t("desktop.manifest_object"));
  }
  if (manifest.format !== PACK_FORMAT) throw new PackError(t("desktop.manifest_format", { format: PACK_FORMAT }));
  if (!Object.hasOwn(KINDS, manifest.kind)) throw new PackError(t("desktop.manifest_kind"));
  if (expectedKind && manifest.kind !== expectedKind) {
    throw new PackError(t("desktop.manifest_kind_mismatch", { expected: expectedKind, actual: manifest.kind }));
  }
  if (typeof manifest.id !== "string" || !ID_PATTERN.test(manifest.id)) {
    throw new PackError(t("desktop.manifest_id"));
  }
  for (const key of ["name", "version"]) {
    if (typeof manifest[key] !== "string" || !manifest[key].trim() || manifest[key].length > 200) {
      throw new PackError(t("desktop.manifest_required", { key }));
    }
  }
  for (const key of ["author", "description"]) {
    if (manifest[key] !== undefined && (typeof manifest[key] !== "string" || manifest[key].length > 2000)) {
      throw new PackError(t("desktop.manifest_string", { key }));
    }
  }
  const entry = safeRelative(manifest.entry || "");
  if (!entry || path.extname(entry).toLowerCase() !== ".json") {
    throw new PackError(t("desktop.manifest_entry"));
  }
  return { ...manifest, entry };
}

function walkFiles(root) {
  const files = [];
  const pending = [""];
  while (pending.length) {
    const relative = pending.pop();
    for (const item of fs.readdirSync(path.join(root, relative), { withFileTypes: true })) {
      const child = relative ? `${relative}/${item.name}` : item.name;
      if (item.isSymbolicLink()) throw new PackError(t("desktop.pack_symlink", { path: child }));
      if (item.isDirectory()) pending.push(child);
      else if (item.isFile()) files.push(child);
      if (files.length > MAX_ENTRIES) throw new PackError(t("desktop.pack_files"));
    }
  }
  return files;
}

function readPackDirectory(directory, expectedKind) {
  const manifestPath = path.join(directory, "manifest.json");
  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  } catch (error) {
    throw new PackError(t("desktop.manifest_read", { detail: error.message }));
  }
  manifest = validateManifest(manifest, expectedKind);
  if (!fs.existsSync(path.join(directory, manifest.entry))) {
    throw new PackError(t("desktop.entry_missing", { entry: manifest.entry }));
  }
  return manifest;
}

// Minimal ZIP reader (stored + deflate, no ZIP64, no encryption).
function readZip(buffer) {
  const minimum = Math.max(0, buffer.length - 65_557);
  let end = -1;
  for (let offset = buffer.length - 22; offset >= minimum; offset -= 1) {
    if (buffer.readUInt32LE(offset) === 0x06054b50) {
      end = offset;
      break;
    }
  }
  if (end < 0) throw new PackError(t("desktop.not_zip"));
  const count = buffer.readUInt16LE(end + 10);
  const directoryOffset = buffer.readUInt32LE(end + 16);
  if (count === 0xffff || directoryOffset === 0xffffffff) throw new PackError(t("desktop.zip64"));
  if (count > MAX_ENTRIES) throw new PackError(t("desktop.pack_files"));
  const entries = [];
  let cursor = directoryOffset;
  let total = 0;
  for (let index = 0; index < count; index += 1) {
    if (buffer.readUInt32LE(cursor) !== 0x02014b50) throw new PackError(t("desktop.zip_directory"));
    const flags = buffer.readUInt16LE(cursor + 8);
    const method = buffer.readUInt16LE(cursor + 10);
    const compressedSize = buffer.readUInt32LE(cursor + 20);
    const size = buffer.readUInt32LE(cursor + 24);
    const nameLength = buffer.readUInt16LE(cursor + 28);
    const extraLength = buffer.readUInt16LE(cursor + 30);
    const commentLength = buffer.readUInt16LE(cursor + 32);
    const localOffset = buffer.readUInt32LE(cursor + 42);
    const name = buffer.toString("utf8", cursor + 46, cursor + 46 + nameLength);
    cursor += 46 + nameLength + extraLength + commentLength;
    if (name.endsWith("/")) continue;
    if (flags & 0x1) throw new PackError(t("desktop.zip_encrypted"));
    total += size;
    if (total > MAX_PACK_BYTES) throw new PackError(t("desktop.pack_size"));
    if (buffer.readUInt32LE(localOffset) !== 0x04034b50) throw new PackError(t("desktop.zip_header"));
    const dataOffset = localOffset + 30 + buffer.readUInt16LE(localOffset + 26) + buffer.readUInt16LE(localOffset + 28);
    const raw = buffer.subarray(dataOffset, dataOffset + compressedSize);
    let data;
    if (method === 0) data = Buffer.from(raw);
    else if (method === 8) data = zlib.inflateRawSync(raw, { maxOutputLength: Math.max(size, 1) });
    else throw new PackError(t("desktop.zip_method", { method }));
    if (data.length !== size) throw new PackError(t("desktop.zip_size", { name }));
    entries.push({ name, data });
  }
  return entries;
}

class PackManager {
  constructor({ builtinRoot, userRoot, builtinUrl = "packs/", userUrl = "user-packs/" }) {
    this.builtinRoot = builtinRoot;
    this.userRoot = userRoot;
    this.builtinUrl = builtinUrl;
    this.userUrl = userUrl;
  }

  _describe(kind, source, directory, id) {
    const base = `${source === "builtin" ? this.builtinUrl : this.userUrl}${kindDirectory(kind)}/${id}/`;
    try {
      const manifest = readPackDirectory(directory, kind);
      if (manifest.id !== id) throw new PackError(t("desktop.manifest_directory"));
      return {
        kind,
        id,
        name: manifest.name,
        version: manifest.version,
        author: manifest.author || "",
        description: manifest.description || "",
        source,
        base_url: base,
        manifest,
      };
    } catch (error) {
      return { kind, id, name: id, version: "", author: "", description: "", source, base_url: base, manifest: null, error: error.message };
    }
  }

  list() {
    const result = { themes: [], cinematics: [] };
    for (const [kind, directory] of Object.entries(KINDS)) {
      const seen = new Set();
      for (const [source, root] of [["builtin", this.builtinRoot], ["user", this.userRoot]]) {
        const parent = path.join(root, directory);
        if (!fs.existsSync(parent)) continue;
        for (const item of fs.readdirSync(parent, { withFileTypes: true })) {
          if (!item.isDirectory() || !ID_PATTERN.test(item.name)) continue;
          if (source === "user" && seen.has(item.name)) continue;
          seen.add(item.name);
          result[directory].push(this._describe(kind, source, path.join(parent, item.name), item.name));
        }
      }
      result[directory].sort((a, b) => (a.source === b.source ? a.name.localeCompare(b.name) : a.source === "builtin" ? -1 : 1));
    }
    return result;
  }

  // Map a request path below a pack URL prefix to a file on disk, or null.
  resolve(urlPath) {
    const clean = safeRelative(decodeURIComponent(urlPath));
    if (!clean) return null;
    for (const [prefix, root] of [[this.builtinUrl, this.builtinRoot], [this.userUrl, this.userRoot]]) {
      if (!clean.startsWith(prefix)) continue;
      const rest = clean.slice(prefix.length).split("/");
      if (rest.length < 3 || !Object.values(KINDS).includes(rest[0]) || !ID_PATTERN.test(rest[1])) return null;
      const relative = rest.slice(2).join("/");
      if (!allowedFile(relative)) return null;
      return { file: path.join(root, rest[0], rest[1], relative), type: MIME_TYPES[path.extname(relative).toLowerCase()] };
    }
    return null;
  }

  install(kind, sourcePath) {
    kindDirectory(kind);
    const source = path.resolve(String(sourcePath || ""));
    const info = fs.statSync(source);
    fs.mkdirSync(this.userRoot, { recursive: true });
    const staging = fs.mkdtempSync(path.join(this.userRoot, ".staging-"));
    try {
      if (info.isDirectory()) {
        let total = 0;
        for (const relative of walkFiles(source)) {
          if (relative !== "manifest.json" && !allowedFile(relative)) continue;
          const from = path.join(source, relative);
          total += fs.statSync(from).size;
          if (total > MAX_PACK_BYTES) throw new PackError(t("desktop.pack_size"));
          fs.mkdirSync(path.dirname(path.join(staging, relative)), { recursive: true });
          fs.copyFileSync(from, path.join(staging, relative));
        }
      } else if (info.isFile() && info.size <= MAX_PACK_BYTES * 2) {
        const entries = readZip(fs.readFileSync(source));
        const names = entries.map((entry) => safeRelative(entry.name));
        if (names.some((name) => !name)) throw new PackError(t("desktop.zip_path"));
        // Accept both a flat archive and one wrapping a single top-level folder.
        let strip = "";
        if (!names.includes("manifest.json")) {
          const roots = new Set(names.map((name) => name.split("/")[0]));
          if (roots.size === 1 && names.includes(`${[...roots][0]}/manifest.json`)) strip = `${[...roots][0]}/`;
        }
        entries.forEach((entry, index) => {
          const relative = names[index].startsWith(strip) ? names[index].slice(strip.length) : null;
          if (!relative || (relative !== "manifest.json" && !allowedFile(relative))) return;
          fs.mkdirSync(path.dirname(path.join(staging, relative)), { recursive: true });
          fs.writeFileSync(path.join(staging, relative), entry.data);
        });
      } else {
        throw new PackError(t("desktop.pack_choose"));
      }
      const manifest = readPackDirectory(staging, kind);
      const builtin = path.join(this.builtinRoot, kindDirectory(kind), manifest.id);
      if (fs.existsSync(builtin)) throw new PackError(t("desktop.pack_builtin", { id: manifest.id }));
      const target = path.join(this.userRoot, kindDirectory(kind), manifest.id);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.rmSync(target, { recursive: true, force: true });
      fs.renameSync(staging, target);
      return this._describe(kind, "user", target, manifest.id);
    } finally {
      fs.rmSync(staging, { recursive: true, force: true });
    }
  }

  remove(kind, id) {
    if (!ID_PATTERN.test(String(id))) throw new PackError(t("desktop.pack_id"));
    const target = path.join(this.userRoot, kindDirectory(kind), String(id));
    if (!fs.existsSync(target)) throw new PackError(t("desktop.pack_remove"));
    fs.rmSync(target, { recursive: true, force: true });
    return { kind, id: String(id), removed: true };
  }
}

module.exports = { KINDS, MIME_TYPES, PACK_FORMAT, PackError, PackManager, readZip, safeRelative, validateManifest };
