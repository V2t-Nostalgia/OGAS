const RAW = Symbol("raw-html");

export function raw(value) {
  const content = String(value ?? "");
  return {
    [RAW]: content,
    toString() { return content; },
  };
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function interpolate(value) {
  if (value === null || value === undefined || value === false) return "";
  if (Array.isArray(value)) return value.map(interpolate).join("");
  if (typeof value === "object" && RAW in value) return value[RAW];
  return escapeHtml(value);
}

export function html(strings, ...values) {
  let output = strings[0];
  for (let index = 0; index < values.length; index += 1) {
    output += interpolate(values[index]) + strings[index + 1];
  }
  return raw(output);
}

export function mount(element, value) {
  element.innerHTML = value && typeof value === "object" && RAW in value ? value[RAW] : String(value ?? "");
  return element;
}

export function textValue(value, fallback = "—") {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function asArray(payload, keys = []) {
  if (Array.isArray(payload)) return payload;
  if (!payload || typeof payload !== "object") return [];
  for (const key of keys) {
    if (Array.isArray(payload[key])) return payload[key];
  }
  for (const key of ["items", "data", "results", "entries"]) {
    if (Array.isArray(payload[key])) return payload[key];
  }
  return [];
}

export function objectValue(payload, key, fallback = {}) {
  return payload?.[key] && typeof payload[key] === "object" && !Array.isArray(payload[key])
    ? payload[key]
    : fallback;
}

export function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function percentage(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return null;
  const normalized = number > 1 ? number / 100 : number;
  return Math.max(0, Math.min(1, normalized));
}

export function prettyJson(value, empty = "{}") {
  if (value === undefined || value === null || value === "") return empty;
  if (typeof value === "string") {
    try {
      return JSON.stringify(JSON.parse(value), null, 2);
    } catch {
      return value;
    }
  }
  return JSON.stringify(value, null, 2);
}

export function idText(value) {
  if (value && typeof value === "object") {
    return textValue(value.id ?? value.name ?? value.country_id ?? value.system_id);
  }
  return textValue(value);
}

export function emptyState(title, detail) {
  return html`<div class="empty-state"><strong>${title}</strong><p>${detail}</p></div>`;
}

export function errorState(error) {
  return html`<div class="empty-state error" role="alert"><strong>读取失败</strong><p>${error?.message || error}</p></div>`;
}

export function statusClass(value) {
  const lower = String(value ?? "").toLowerCase();
  if (["ready", "ok", "active", "enabled", "running", "verified", "complete", "completed"].includes(lower)) return "good";
  if (["error", "failed", "disabled", "blocked", "offline"].includes(lower)) return "bad";
  if (["starting", "restarting", "queued", "pending", "waiting", "paused"].includes(lower)) return "warn";
  return "neutral";
}

export function debounce(callback, delay = 150) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => callback(...args), delay);
  };
}
