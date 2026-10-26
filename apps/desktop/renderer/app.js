import { platformApi, PlatformApiError } from "./lib/platform-api.js";
import { asArray, escapeHtml, html, mount, statusClass } from "./lib/dom.js";
import { showOverview } from "./views/overview.js";
import { showEmpires } from "./views/empires.js";
import { showCapabilities } from "./views/capabilities.js";
import { showRules } from "./views/rules.js";
import { showMilitary } from "./views/military.js";
import { showDiplomacy } from "./views/diplomacy.js";
import { showModules } from "./views/modules.js";
import { showSettings } from "./views/settings.js";

const bridge = window.ogasDesktop;
const routes = {
  overview: showOverview,
  empires: showEmpires,
  capabilities: showCapabilities,
  rules: showRules,
  military: showMilitary,
  diplomacy: showDiplomacy,
  modules: showModules,
  settings: showSettings,
};

const elements = {
  workspace: document.getElementById("workspace"),
  backendSignal: document.getElementById("backend-signal"),
  backendLabel: document.getElementById("backend-label"),
  sessionLabel: document.getElementById("session-label"),
  versionLabel: document.getElementById("version-label"),
  backendFooter: document.getElementById("backend-footer-state"),
  backendFooterDetail: document.getElementById("backend-footer-detail"),
  sidebarEmpire: document.getElementById("sidebar-empire"),
  refresh: document.getElementById("refresh-button"),
  restart: document.getElementById("restart-button"),
  toast: document.getElementById("toast-region"),
  setupDialog: document.getElementById("setup-dialog"),
  setupForm: document.getElementById("setup-form"),
  setupResult: document.getElementById("setup-result"),
  setupSubmit: document.getElementById("setup-submit"),
};

const state = {
  route: "overview",
  backend: { phase: "starting", message: "正在连接", version: null },
  settings: null,
  status: null,
  session: null,
  empires: [],
  selectedEmpireId: null,
  renderTicket: 0,
  readyRefreshCompleted: false,
  appInfo: null,
};

function toast(message, isError = false) {
  const node = document.createElement("div");
  node.className = `toast${isError ? " error" : ""}`;
  node.textContent = message;
  elements.toast.appendChild(node);
  setTimeout(() => node.remove(), isError ? 8000 : 4500);
}

function setBackendState(next) {
  const previous = state.backend;
  state.backend = { ...state.backend, ...next };
  elements.backendSignal.dataset.state = state.backend.phase || "offline";
  elements.backendLabel.textContent = state.backend.message || state.backend.phase;
  const tag = statusClass(state.backend.phase);
  elements.backendFooter.className = `status-tag ${tag}`;
  elements.backendFooter.textContent = state.backend.phase;
  elements.backendFooterDetail.textContent = state.backend.version || "本地进程";
  elements.versionLabel.textContent = `platform ${state.backend.version || "—"}`;
  elements.versionLabel.className = `status-tag ${tag}`;
  const becameReady = previous.phase !== "ready" && state.backend.phase === "ready";
  if (becameReady && !state.readyRefreshCompleted) {
    state.readyRefreshCompleted = true;
    refreshAll({ rerender: true });
  }
  if (previous.phase === "ready" && state.backend.phase !== "ready") {
    state.readyRefreshCompleted = false;
  }
}

function normalizedEmpires(value) {
  return asArray(value, ["empires"]).filter((empire) => empire && typeof empire === "object");
}

function applySession(status) {
  state.status = status || state.status;
  state.session = state.status?.session && typeof state.status.session === "object"
    ? state.status.session
    : state.session;
  const statusEmpires = normalizedEmpires(state.status?.empires);
  if (statusEmpires.length) state.empires = statusEmpires;
  if (!state.empires.length && Array.isArray(state.session?.empires)) {
    state.empires = state.session.empires.filter((item) => item && typeof item === "object");
  }
  if (state.selectedEmpireId === null && state.empires.length) {
    state.selectedEmpireId = Number(state.empires[0].country_id ?? state.empires[0].id);
  }
  if (state.selectedEmpireId !== null && !state.empires.some((item) => Number(item.country_id ?? item.id) === state.selectedEmpireId)) {
    state.selectedEmpireId = state.empires.length ? Number(state.empires[0].country_id ?? state.empires[0].id) : null;
  }
  const session = state.session || {};
  const title = session.name || session.session_id || "等待会话";
  const date = session.game_date ? ` · ${session.game_date}` : "";
  elements.sessionLabel.textContent = `${title}${date}`;
  updateSidebarEmpire();
}

function selectedEmpire() {
  return state.empires.find((empire) => Number(empire.country_id ?? empire.id) === state.selectedEmpireId) || null;
}

function updateSidebarEmpire() {
  const empire = selectedEmpire();
  if (!empire) {
    mount(elements.sidebarEmpire, html`<p class="kicker">ACTIVE EMPIRE</p><strong>尚未选择</strong><small>在“帝国与角色”中选择</small>`);
    return;
  }
  mount(elements.sidebarEmpire, html`<p class="kicker">ACTIVE EMPIRE</p><strong>${empire.name || `帝国 ${empire.country_id}`}</strong><small>country ${empire.country_id ?? empire.id} · ${empire.enabled === false ? "已停用" : "已启用"}</small>`);
}

async function refreshAll(options = {}) {
  if (!bridge) {
    toast("Electron 安全桥不可用", true);
    return;
  }
  try {
    const settingsResult = await bridge.settings.get();
    if (settingsResult?.ok) state.settings = settingsResult.data;
    const appResult = await bridge.app.info();
    if (appResult?.ok) state.appInfo = appResult.data;
  } catch (error) {
    toast(error.message, true);
  }
  if (state.backend.phase === "ready") {
    try {
      applySession(await platformApi.getStatus());
    } catch (error) {
      toast(`状态读取失败：${error.message}`, true);
    }
  }
  if (options.rerender !== false) await renderRoute({ skipLoading: true });
  maybeOpenFirstRun();
}

function maybeOpenFirstRun() {
  if (!state.settings || state.settings.setupComplete || elements.setupDialog.open) return;
  fillSetupForm();
  elements.setupDialog.showModal();
}

function fillSetupForm() {
  const settings = state.settings || {};
  const session = settings.session || {};
  const model = settings.model || {};
  document.getElementById("setup-game-root").value = session.game_root || "";
  document.getElementById("setup-save-directory").value = session.save_directory || "";
  document.getElementById("setup-save-path").value = session.save_path || "";
  document.getElementById("setup-native-endpoint").value = session.native_endpoint || "";
  document.getElementById("setup-session-name").value = session.name || "";
  document.getElementById("setup-session-id").value = session.session_id || "";
  document.getElementById("setup-model-base-url").value = model.base_url || "";
  document.getElementById("setup-model-name").value = model.model || "";
  document.getElementById("setup-model-provider").value = model.provider || "openai";
  document.getElementById("setup-model-transport").value = model.transport || "responses";
  document.getElementById("setup-model-key").value = "";
  document.getElementById("setup-model-key").placeholder = settings.hasModelApiKey
    ? "已保存密钥；留空保持不变"
    : "留空表示稍后配置";
  elements.setupResult.textContent = "";
  elements.setupResult.className = "setup-result";
}

function setupValues() {
  return {
    session: {
      session_id: document.getElementById("setup-session-id").value.trim(),
      name: document.getElementById("setup-session-name").value.trim(),
      save_path: document.getElementById("setup-save-path").value.trim(),
      save_directory: document.getElementById("setup-save-directory").value.trim(),
      game_root: document.getElementById("setup-game-root").value.trim(),
      native_endpoint: document.getElementById("setup-native-endpoint").value.trim(),
    },
    model: {
      base_url: document.getElementById("setup-model-base-url").value.trim(),
      model: document.getElementById("setup-model-name").value.trim(),
      provider: document.getElementById("setup-model-provider").value,
      transport: document.getElementById("setup-model-transport").value,
    },
    modelApiKey: document.getElementById("setup-model-key").value,
  };
}

async function saveSetup(event) {
  event.preventDefault();
  const values = setupValues();
  if (!values.session.name) {
    elements.setupResult.textContent = "请输入会话名称。";
    elements.setupResult.className = "setup-result error";
    return;
  }
  elements.setupSubmit.disabled = true;
  elements.setupSubmit.textContent = "正在保存…";
  elements.setupResult.textContent = "正在写入本机加密设置并连接后端…";
  elements.setupResult.className = "setup-result";
  try {
    const saved = await bridge.settings.set({
      ...values,
      setupComplete: false,
      ...(values.modelApiKey ? {} : { modelApiKey: undefined }),
    });
    if (!saved?.ok) throw new Error(saved?.error?.message || "本机设置保存失败");
    state.settings = saved.data;
    if (state.backend.phase !== "ready") {
      throw new Error("本机设置已保存，但平台后端尚未就绪。请等待连接后再次保存。");
    }
    const sessionPayload = { ...values.session };
    if (!sessionPayload.session_id) delete sessionPayload.session_id;
    await platformApi.updateSession(sessionPayload);
    const completed = await bridge.settings.set({ ...values, setupComplete: true, modelApiKey: undefined });
    if (!completed?.ok) throw new Error(completed?.error?.message || "完成标记保存失败");
    state.settings = completed.data;
    elements.setupResult.textContent = "配置已保存，正在载入帝国…";
    elements.setupResult.className = "setup-result";
    elements.setupDialog.close();
    toast("首次配置完成");
    await refreshAll({ rerender: true });
  } catch (error) {
    elements.setupResult.textContent = error.message;
    elements.setupResult.className = "setup-result error";
  } finally {
    elements.setupSubmit.disabled = false;
    elements.setupSubmit.textContent = "保存并连接";
  }
}

async function renderRoute({ skipLoading = false } = {}) {
  const ticket = ++state.renderTicket;
  const show = routes[state.route] || routes.overview;
  document.querySelectorAll(".nav-item").forEach((button) => {
    button.classList.toggle("active", button.dataset.route === state.route);
  });
  if (!skipLoading) {
    mount(elements.workspace, html`<div class="view-loading"><span class="spinner"></span>正在载入 ${state.route}…</div>`);
  }
  const context = {
    api: platformApi,
    state,
    bridge,
    toast,
    selectedEmpire,
    selectEmpire: (id) => {
      const numeric = Number(id);
      if (!Number.isSafeInteger(numeric)) return;
      state.selectedEmpireId = numeric;
      updateSidebarEmpire();
    },
    setEmpires: (empires) => {
      state.empires = normalizedEmpires(empires);
      if (!state.empires.some((item) => Number(item.country_id ?? item.id) === state.selectedEmpireId)) {
        state.selectedEmpireId = state.empires.length ? Number(state.empires[0].country_id ?? state.empires[0].id) : null;
      }
      updateSidebarEmpire();
    },
    refresh: () => refreshAll({ rerender: true }),
    rerender: () => renderRoute({ skipLoading: false }),
    navigate,
    openSetup: () => {
      fillSetupForm();
      elements.setupDialog.showModal();
    },
    isCurrent: () => ticket === state.renderTicket,
  };
  try {
    await show(elements.workspace, context, context.isCurrent);
    elements.workspace.focus({ preventScroll: true });
  } catch (error) {
    if (!context.isCurrent()) return;
    mount(elements.workspace, html`
      <div class="view-heading"><div><p class="eyebrow">PLATFORM ERROR</p><h2>工作区载入失败</h2><p>${error.message}</p></div></div>
      <div class="panel"><div class="button-row"><button type="button" id="retry-view" class="primary">重试</button><button type="button" id="open-settings-from-error">检查连接</button></div></div>`);
    document.getElementById("retry-view")?.addEventListener("click", () => renderRoute());
    document.getElementById("open-settings-from-error")?.addEventListener("click", () => navigate("settings"));
    if (error instanceof PlatformApiError && error.status === 401) toast("平台认证失败；请重启后端以刷新本机令牌。", true);
  }
}

function navigate(route) {
  if (!routes[route]) route = "overview";
  state.route = route;
  history.replaceState(null, "", `#${route}`);
  renderRoute({ skipLoading: false });
}

document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => navigate(button.dataset.route));
});
window.addEventListener("hashchange", () => {
  const route = location.hash.slice(1);
  if (routes[route] && route !== state.route) {
    state.route = route;
    renderRoute();
  }
});

elements.refresh.addEventListener("click", async () => {
  elements.refresh.disabled = true;
  elements.refresh.textContent = "刷新中…";
  try {
    await refreshAll({ rerender: true });
  } finally {
    elements.refresh.disabled = false;
    elements.refresh.textContent = "刷新";
  }
});

elements.restart.addEventListener("click", async () => {
  elements.restart.disabled = true;
  elements.restart.textContent = "重启中…";
  try {
    const response = await bridge.backend.restart();
    if (!response?.ok) throw new Error(response?.error?.message || "重启失败");
    toast("平台后端已重启并重新就绪");
    await refreshAll({ rerender: true });
  } catch (error) {
    toast(`后端重启失败：${error.message}`, true);
  } finally {
    elements.restart.disabled = false;
    elements.restart.textContent = "重启后端";
  }
});

document.getElementById("setup-form").addEventListener("submit", saveSetup);
document.getElementById("setup-cancel").addEventListener("click", () => elements.setupDialog.close());
document.getElementById("pick-game-root").addEventListener("click", async () => {
  const response = await bridge.dialogs.chooseGame();
  if (response?.ok && response.data) document.getElementById("setup-game-root").value = response.data;
});
document.getElementById("pick-save-directory").addEventListener("click", async () => {
  const response = await bridge.dialogs.chooseDirectory("选择 Stellaris 存档目录");
  if (response?.ok && response.data) document.getElementById("setup-save-directory").value = response.data;
});

bridge.backend.onStateChanged((next) => setBackendState(next));
const currentRoute = location.hash.slice(1);
state.route = routes[currentRoute] ? currentRoute : "overview";
setBackendState(await bridge.backend.state());
await refreshAll({ rerender: true });
