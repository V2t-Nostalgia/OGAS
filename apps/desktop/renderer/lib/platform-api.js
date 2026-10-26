const BASE = "/api/platform";

export class PlatformApiError extends Error {
  constructor(message, status = null, payload = null) {
    super(message);
    this.name = "PlatformApiError";
    this.status = status;
    this.payload = payload;
  }
}

function assertCountryId(value) {
  const id = Number(value);
  if (!Number.isSafeInteger(id) || id < 0) throw new TypeError("country_id 必须是非负整数");
  return String(id);
}

async function invoke(path, options = {}) {
  const bridge = window.ogasDesktop?.backend;
  if (!bridge) throw new PlatformApiError("Electron 安全桥未加载");
  const response = await bridge.request({
    path: `${BASE}${path}`,
    method: options.method || "GET",
    body: options.body,
    timeoutMs: options.timeoutMs,
    useSavedModelKey: options.useSavedModelKey === true,
    role: options.role,
    savedKeyRoles: Array.isArray(options.savedKeyRoles) ? options.savedKeyRoles : undefined,
  });
  if (!response?.ok) {
    throw new PlatformApiError(
      response?.error?.message || "平台请求失败",
      response?.error?.status ?? null,
      response?.error?.payload ?? null,
    );
  }
  return response.data;
}

export const platformApi = Object.freeze({
  getStatus: () => invoke("/status"),
  getSession: () => invoke("/session"),
  connectGame: () => invoke("/connect", { method: "POST", body: {} }),
  reloadSave: () => invoke("/reload", { method: "POST", body: {} }),
  updateSession: (configuration) => invoke("/session", { method: "POST", body: configuration }),
  listEmpires: () => invoke("/empires"),
  createEmpire: (empire) => invoke("/empires", { method: "POST", body: empire }),
  updateEmpireSelection: (selection) => invoke("/empire_selection", { method: "POST", body: selection }),
  getEmpireConfig: (countryId) => invoke(`/empires/${assertCountryId(countryId)}/config`),
  saveEmpireConfig: (countryId, configuration, options = {}) => invoke(
    `/empires/${assertCountryId(countryId)}/config`,
    { method: "POST", body: configuration, ...options },
  ),
  getChat: (countryId) => invoke(`/empires/${assertCountryId(countryId)}/chat`),
  sendChat: (countryId, body) => invoke(`/empires/${assertCountryId(countryId)}/chat`, { method: "POST", body, timeoutMs: 180_000 }),
  getPlans: (countryId) => invoke(`/empires/${assertCountryId(countryId)}/plans`),
  submitPlan: (countryId, body) => invoke(`/empires/${assertCountryId(countryId)}/plans`, { method: "POST", body }),
  getCapabilities: () => invoke("/capabilities"),
  queryRules: async (query) => {
    const response = await invoke("/rules/query", { method: "POST", body: { ...query, background: true } });
    if (!response.job) return response; // Compatibility with older local backends.
    let job = response.job;
    const deadline = Date.now() + 30 * 60_000;
    while (["queued", "running"].includes(job.state)) {
      if (Date.now() > deadline) throw new PlatformApiError("规则索引仍在后台构建；完成后可重新查询。");
      await new Promise((resolve) => setTimeout(resolve, 750));
      job = await invoke(`/jobs/${encodeURIComponent(job.job_id)}`);
    }
    if (job.state !== "completed") throw new PlatformApiError(job.error || "规则查询失败");
    return job.result;
  },
  getMilitary: (countryId) => invoke(`/military/${assertCountryId(countryId)}`),
  updateMilitary: (countryId, body) => invoke(`/military/${assertCountryId(countryId)}`, { method: "POST", body }),
  getDiplomacy: (countryId) => invoke(`/diplomacy/${assertCountryId(countryId)}`),
  updateDiplomacy: (countryId, body) => invoke(`/diplomacy/${assertCountryId(countryId)}`, { method: "POST", body }),
  getModules: () => invoke("/modules"),
  updateModules: (body) => invoke("/modules", { method: "POST", body, timeoutMs: 180_000 }),
  getJob: (jobId) => invoke(`/jobs/${encodeURIComponent(String(jobId))}`),
  getSettings: () => invoke("/settings"),
  updateSettings: (body) => invoke("/settings", { method: "POST", body }),
  getExecution: () => invoke("/execution"),
  tick: () => invoke("/tick", { method: "POST", body: {} }),
});

export { assertCountryId };
