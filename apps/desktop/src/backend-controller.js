"use strict";
const { t } = require("./localization");

const { EventEmitter } = require("node:events");
const { spawn } = require("node:child_process");
const { StringDecoder } = require("node:string_decoder");

const MAX_LINE_LENGTH = 64 * 1024;
const MAX_LOG_LINES = 240;

class BackendUnavailableError extends Error {
  constructor(message = t("desktop.backend_unavailable")) {
    super(message);
    this.name = "BackendUnavailableError";
    this.code = "BACKEND_UNAVAILABLE";
  }
}

class BackendHttpError extends Error {
  constructor(status, message, payload) {
    super(message);
    this.name = "BackendHttpError";
    this.status = status;
    this.payload = payload;
  }
}

class JsonLineDecoder {
  constructor(limit = MAX_LINE_LENGTH) {
    this.limit = limit;
    this.decoder = new StringDecoder("utf8");
    this.buffer = "";
  }

  push(chunk) {
    this.buffer += this.decoder.write(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    const lines = [];
    let newline = this.buffer.indexOf("\n");
    while (newline !== -1) {
      const line = this.buffer.slice(0, newline).replace(/\r$/, "");
      this.buffer = this.buffer.slice(newline + 1);
      if (line.trim()) lines.push(line);
      newline = this.buffer.indexOf("\n");
    }
    if (this.buffer.length > this.limit) {
      this.buffer = this.buffer.slice(-this.limit);
    }
    return lines;
  }

  flush() {
    this.buffer += this.decoder.end();
    const line = this.buffer.trim();
    this.buffer = "";
    return line ? [line] : [];
  }
}

function parseReadiness(line) {
  let value;
  try {
    value = JSON.parse(line);
  } catch {
    return null;
  }
  if (!value || typeof value !== "object" || value.event !== "ready") return null;
  const port = Number(value.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error(t("desktop.backend_port"));
  }
  if (typeof value.token !== "string" || value.token.length < 8) {
    throw new Error(t("desktop.backend_token"));
  }
  return {
    port,
    token: value.token,
    version: typeof value.version === "string" ? value.version : null,
    ...(typeof value.desktop_build === "string" ? { desktopBuild: value.desktop_build } : {}),
    ...(value.automatic_pause_cleanup === true ? { automaticPauseCleanup: true } : {}),
  };
}

function sanitizeLogLine(line, secrets = []) {
  let result = String(line).replace(/\u001b\[[0-9;]*m/g, "");
  for (const secret of secrets) {
    if (typeof secret === "string" && secret.length >= 4) {
      result = result.split(secret).join("[REDACTED]");
    }
  }
  return result
    .replace(/(authorization\s*[:=]\s*bearer\s+)[^\s,;]+/gi, "$1[REDACTED]")
    .replace(/(["']?(?:api[_-]?key|token|password)["']?\s*[:=]\s*)["']?[^\s,"'{}]+/gi, "$1[REDACTED]");
}

function assertApiPath(path) {
  if (typeof path !== "string" || !path.startsWith("/api/platform/")) {
    throw new Error(t("desktop.path_scope"));
  }
  if (path.length > 2048 || /[\u0000-\u001f\\]/.test(path)) {
    throw new Error(t("desktop.path_invalid"));
  }
  const parsed = new URL(path, "http://127.0.0.1");
  if (parsed.origin !== "http://127.0.0.1" || parsed.hash || !parsed.pathname.startsWith("/api/platform/")) {
    throw new Error(t("desktop.path_local"));
  }
  return parsed.pathname + parsed.search;
}

class BackendController extends EventEmitter {
  constructor(options) {
    super();
    if (typeof options?.commandFactory !== "function") {
      throw new TypeError("BackendController 需要 commandFactory");
    }
    this.commandFactory = options.commandFactory;
    this.startupTimeoutMs = options.startupTimeoutMs ?? 30_000;
    this.stopTimeoutMs = options.stopTimeoutMs ?? 5_000;
    this.requestTimeoutMs = options.requestTimeoutMs ?? 60_000;
    this.maxRestarts = options.maxRestarts ?? 3;
    this.autoRestart = options.autoRestart !== false;
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch;
    this.spawnImpl = options.spawnImpl ?? spawn;
    if (typeof this.fetchImpl !== "function") {
      throw new TypeError("当前运行时缺少 fetch");
    }
    this.child = null;
    this.origin = null;
    this.token = null;
    this.startPromise = null;
    this.readyPromise = null;
    this.readyResolve = null;
    this.readyReject = null;
    this.intentionalStop = false;
    this.restartTimer = null;
    this.restartAttempt = 0;
    this.stopping = false;
    this.logs = [];
    this.state = {
      phase: "stopped",
      message: t("desktop.stopped_initial"),
      version: null,
      restartAttempt: 0,
    };
  }

  publicState() {
    return { ...this.state, byoaBaseUrl: this.state.phase === "ready" ? this.origin : null };
  }

  publicLogs() {
    return [...this.logs];
  }

  _publish(phase, message, extra = {}) {
    this.state = {
      phase,
      message,
      version: extra.version ?? this.state.version ?? null,
      restartAttempt: this.restartAttempt,
      ...extra,
    };
    this.emit("state", this.publicState());
  }

  _appendLog(stream, line) {
    const clean = sanitizeLogLine(line, [this.token]);
    this.logs.push(`[${stream}] ${clean}`);
    if (this.logs.length > MAX_LOG_LINES) {
      this.logs.splice(0, this.logs.length - MAX_LOG_LINES);
    }
    this.emit("log", clean);
  }

  async start() {
    if (this.state.phase === "ready" && this.child) return this.publicState();
    if (this.startPromise) return this.startPromise;
    this.intentionalStop = false;
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    this.startPromise = this._startProcess().finally(() => {
      this.startPromise = null;
    });
    return this.startPromise;
  }

  async _startProcess() {
    this._publish("starting", t("desktop.starting"), { version: null });
    this.readyPromise = new Promise((resolve, reject) => {
      this.readyResolve = resolve;
      this.readyReject = reject;
    });

    let specification;
    try {
      specification = await this.commandFactory();
    } catch (error) {
      this._publish("error", t("desktop.locate_failed", { detail: error.message }));
      throw error;
    }

    const { command, args = [], cwd, env = {} } = specification;
    this._publish("starting", t("desktop.initializing"));
    const child = this.spawnImpl(command, args, {
      cwd,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, ...env, PYTHONUNBUFFERED: "1" },
    });
    this.child = child;
    this.origin = null;
    this.token = null;

    const stdoutDecoder = new JsonLineDecoder();
    const stderrDecoder = new JsonLineDecoder();
    const consume = (stream, decoder, chunk) => {
      for (const line of decoder.push(chunk)) {
        this._appendLog(stream, line);
        let ready;
        try {
          ready = parseReadiness(line);
        } catch (error) {
          this._fail(error);
          continue;
        }
        if (!ready || this.origin) continue;
        this.token = ready.token;
        this.origin = `http://127.0.0.1:${ready.port}`;
        this.automaticPauseCleanup = ready.automaticPauseCleanup === true;
        this.restartAttempt = 0;
        this._publish("ready", t("desktop.ready"), { version: ready.version, desktopBuild: ready.desktopBuild ?? null });
        this.readyResolve?.(this.publicState());
        this.readyResolve = null;
        this.readyReject = null;
      }
    };

    child.stdout?.on("data", (chunk) => consume("stdout", stdoutDecoder, chunk));
    child.stderr?.on("data", (chunk) => consume("stderr", stderrDecoder, chunk));
    child.on("error", (error) => this._fail(error));
    child.on("exit", (code, signal) => {
      for (const line of stdoutDecoder.flush()) this._appendLog("stdout", line);
      for (const line of stderrDecoder.flush()) this._appendLog("stderr", line);
      this._handleExit(code, signal);
    });

    const timeout = setTimeout(() => {
      this._fail(new Error(t("desktop.startup_timeout", { seconds: Math.round(this.startupTimeoutMs / 1000) })));
    }, this.startupTimeoutMs);
    timeout.unref?.();

    try {
      return await this.readyPromise;
    } catch (error) {
      if (this.child === child) await this._terminateChild(child);
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  _fail(error) {
    if (this.readyReject) {
      this.readyReject(error);
      this.readyReject = null;
      this.readyResolve = null;
    }
    this.origin = null;
    this._publish("error", error.message || String(error));
  }

  _handleExit(code, signal) {
    const expected = this.intentionalStop || this.stopping;
    this.child = null;
    this.origin = null;
    this.token = null;
    if (this.readyReject) {
      this.readyReject(new Error(t("desktop.early_exit", { code: String(code), signal: String(signal) })));
      this.readyReject = null;
      this.readyResolve = null;
    }
    if (expected) {
      this._publish("stopped", t("desktop.stopped"));
      return;
    }
    const detail = t("desktop.unexpected_exit", { code: code ?? "null", signal: signal ?? "none" });
    this._publish("error", detail);
    if (this.autoRestart && this.restartAttempt < this.maxRestarts) {
      this.restartAttempt += 1;
      const delay = Math.min(12_000, 750 * 2 ** (this.restartAttempt - 1));
      this._publish("restarting", t("desktop.restarting", { detail, seconds: (delay / 1000).toFixed(1) }));
      this.restartTimer = setTimeout(() => {
        this.restartTimer = null;
        this.start().catch(() => {});
      }, delay);
      this.restartTimer.unref?.();
    }
  }

  async request(path, options = {}) {
    if (!this.child || !this.origin || !this.token || this.state.phase !== "ready") {
      throw new BackendUnavailableError();
    }
    const method = String(options.method || "GET").toUpperCase();
    const safePath = assertApiPath(path);
    const byoaRevocation = method === "DELETE" &&
      /^\/api\/platform\/byoa\/(tokens|registrations)\/[0-9a-f]{32}$/.test(safePath);
    if (!["GET", "POST"].includes(method) && !byoaRevocation) {
      throw new Error(t("desktop.method"));
    }
    const controller = new AbortController();
    const timeoutMs = Math.min(180_000, Math.max(1_000, Number(options.timeoutMs) || this.requestTimeoutMs));
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const headers = { Accept: "application/json", Authorization: `Bearer ${this.token}` };
      let body;
      if (options.body !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(options.body);
        if (Buffer.byteLength(body) > 2 * 1024 * 1024) throw new Error(t("desktop.request_size"));
      }
      const response = await this.fetchImpl(this.origin + safePath, {
        method,
        headers,
        body,
        signal: controller.signal,
        redirect: "error",
        credentials: "omit",
      });
      const raw = await response.text();
      let payload = {};
      if (raw.trim()) {
        try {
          payload = JSON.parse(raw);
        } catch {
          throw new BackendHttpError(response.status, t("desktop.response_json", { status: response.status }), raw.slice(0, 500));
        }
      }
      if (!response.ok) {
        const message = payload?.error || payload?.message || payload?.detail || `HTTP ${response.status}`;
        throw new BackendHttpError(response.status, String(message), payload);
      }
      return payload;
    } catch (error) {
      if (error?.name === "AbortError") throw Object.assign(new Error(t("desktop.timeout")), { code: "BACKEND_TIMEOUT" });
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  async _terminateChild(child) {
    if (!child || child.exitCode !== null) return;
    await new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        clearTimeout(forceTimer);
        resolve();
      };
      child.once("exit", finish);
      try {
        child.kill("SIGTERM");
      } catch {
        finish();
        return;
      }
      const forceTimer = setTimeout(() => {
        try {
          child.kill("SIGKILL");
        } catch {
          // The process already exited.
        }
        finish();
      }, this.stopTimeoutMs);
      forceTimer.unref?.();
    });
  }

  async stop() {
    this.intentionalStop = true;
    this.stopping = true;
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    const child = this.child;
    if (!child) {
      this.stopping = false;
      this._publish("stopped", t("desktop.stopped"));
      return;
    }
    this._publish("stopping", t("desktop.stopping"));
    if (this.automaticPauseCleanup && this.origin && this.token) {
      try {
        await this.fetchImpl(this.origin + "/internal/prepare-shutdown", {
          method: "POST",
          headers: { Authorization: `Bearer ${this.token}` },
          signal: AbortSignal.timeout(58_000),
          redirect: "error",
        });
      } catch {
        // The platform's persisted window reports an interrupted pause after a crash.
      }
    }
    await this._terminateChild(child);
    this.stopping = false;
    if (this.child === child) {
      this.child = null;
      this.origin = null;
      this.token = null;
    }
    this._publish("stopped", t("desktop.stopped"));
  }

  async restart() {
    await this.stop();
    this.restartAttempt = 0;
    return this.start();
  }

  async dispose() {
    this.autoRestart = false;
    await this.stop();
    this.removeAllListeners();
  }
}

module.exports = {
  BackendController,
  BackendHttpError,
  BackendUnavailableError,
  JsonLineDecoder,
  assertApiPath,
  parseReadiness,
  sanitizeLogLine,
};
