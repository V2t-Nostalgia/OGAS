import { errorState, html, mount, prettyJson, statusClass, textValue } from "../lib/dom.js";

const SECRET_KEYS = /(api[_-]?key|token|secret|password|private[_-]?key|credential)/i;
const REDACTED = "[REDACTED SECRET]";

function maskPersonalPath(value) {
  return String(value || "")
    .replace(/^([A-Za-z]:\\Users\\)[^\\]+/i, "$1<user>")
    .replace(/^\/home\/[^/]+/, "/home/<user>");
}

function sanitize(value, key = "") {
  if (SECRET_KEYS.test(key) && value) return REDACTED;
  if (Array.isArray(value)) return value.map((item) => sanitize(item));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([childKey, child]) => [childKey, sanitize(child, childKey)]));
  }
  return value;
}

function restoreRedacted(edited, original, key = "") {
  if (edited === REDACTED) return original;
  if (Array.isArray(edited)) return edited.map((item, index) => restoreRedacted(item, original?.[index], key));
  if (edited && typeof edited === "object") {
    return Object.fromEntries(Object.entries(edited).map(([childKey, child]) => [
      childKey,
      restoreRedacted(child, original?.[childKey], childKey),
    ]));
  }
  return edited;
}

function localSessionForm(settings) {
  const session = settings?.session || {};
  const model = settings?.model || {};
  return html`<form id="local-settings-form">
    <div class="two-fields">
      <label>会话名称<input id="local-session-name" value="${session.name || ""}"></label>
      <label>会话 ID<input id="local-session-id" value="${session.session_id || ""}"></label>
    </div>
    <label>游戏路径<div class="input-action"><input id="local-game-root" value="${session.game_root || ""}"><button type="button" id="local-pick-game">选择</button></div></label>
    <label>存档目录<div class="input-action"><input id="local-save-directory" value="${session.save_directory || ""}"><button type="button" id="local-pick-save">选择</button></div></label>
    <label>当前存档<input id="local-save-path" value="${session.save_path || ""}"></label>
    <label>原生运行时端点<input id="local-native-endpoint" value="${session.native_endpoint || ""}"></label>
    <div class="two-fields"><label>模型 API 地址<input id="local-model-url" value="${model.base_url || ""}"></label><label>默认模型 ID<input id="local-model-id" value="${model.model || ""}"></label></div>
    <div class="two-fields"><label>Provider<input id="local-model-provider" value="${model.provider || "openai"}"></label><label>Transport<input id="local-model-transport" value="${model.transport || "responses"}"></label></div>
    <label>替换模型密钥<input id="local-model-key" type="password" autocomplete="new-password" placeholder="${settings?.hasModelApiKey ? "已加密保存；留空保持不变" : "尚未保存"}"></label>
    <div class="button-row"><button type="submit" class="primary" id="local-settings-save">保存并同步会话</button><button type="button" id="local-open-setup">打开完整首次设置</button><span id="local-settings-state" class="hint"></span></div>
  </form>`;
}

export async function showSettings(container, context, isCurrent) {
  const [settingsResult, executionResult, platformSettingsResult, logsResult, appInfoResult] = await Promise.allSettled([
    context.bridge.settings.get(),
    context.api.getExecution(),
    context.api.getSettings(),
    context.bridge.backend.logs(),
    context.bridge.app.info(),
  ]);
  if (!isCurrent()) return;
  const local = settingsResult.status === "fulfilled" && settingsResult.value?.ok ? settingsResult.value.data : context.state.settings;
  context.state.settings = local;
  const execution = executionResult.status === "fulfilled" ? executionResult.value : null;
  const platformSettings = platformSettingsResult.status === "fulfilled" ? platformSettingsResult.value : null;
  const logs = logsResult.status === "fulfilled" && logsResult.value?.ok ? logsResult.value.data : [];
  const appInfo = appInfoResult.status === "fulfilled" && appInfoResult.value?.ok ? appInfoResult.value.data : context.state.appInfo;
  const displaySettings = sanitize(platformSettings || {});
  const native = execution?.native_4_5_2 || execution?.native || {};
  const nativeVerified = native?.verified === true;
  const nativeAvailable = native?.available === true || native?.authorized === true;
  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">LOCAL OPERATIONS</p><h2>设置与诊断</h2><p>客户端设置保存在 Electron userData；密钥通过系统安全存储加密。平台设置由后端拥有并通过 Bearer API 同步。</p></div><div class="view-actions"><span class="status-tag ${statusClass(context.state.backend.phase)}">${context.state.backend.phase}</span><button type="button" id="settings-restart" class="primary">重启本地后端</button></div></div>
    <div class="grid-main-side">
      <div class="stack">
        <section class="panel"><div class="panel-heading"><div><p class="kicker">CLIENT CONFIGURATION</p><h3>路径、会话与默认模型</h3></div></div>${localSessionForm(local)}</section>
        <section class="panel"><div class="panel-heading"><div><p class="kicker">PLATFORM SETTINGS</p><h3>后端全局设置</h3><p>密钥值在渲染器中被遮罩；保存时会恢复原值。</p></div></div>${platformSettingsResult.status === "rejected" ? errorState(platformSettingsResult.reason) : html`<form id="platform-settings-form"><div class="grid-2"><label>Headless session<input id="platform-headless-session" value="${platformSettings?.headless_session || ""}" placeholder="可选：headless 观察标识或路径"></label><label class="check-line" style="margin-top:32px"><input id="platform-passive-network" type="checkbox" ${platformSettings?.passive_network === true ? "checked" : ""}>启用 passive network 观察</label></div><label>GET /settings（敏感字段已遮罩）<textarea id="platform-settings-json" rows="18">${prettyJson(displaySettings)}</textarea></label><div class="button-row"><button type="submit" class="primary" id="platform-settings-save">保存全局设置</button><span id="platform-settings-state" class="hint"></span></div></form>`}</section>
      </div>
      <aside class="stack">
        <section class="panel"><div class="panel-heading"><div><p class="kicker">EXECUTION GATE</p><h3>原生执行可用性</h3></div><span class="status-tag ${nativeVerified && nativeAvailable ? "good" : "warn"}">${nativeVerified && nativeAvailable ? "verified" : "gated"}</span></div><div class="notice ${nativeVerified && nativeAvailable ? "" : "error"}"><strong>Windows Stellaris 4.5.2：${nativeVerified && nativeAvailable ? "后端报告已验证" : "尚未验证"}</strong><p>${nativeVerified && nativeAvailable ? "界面不替代 Broker 的会话授权、角色权限和执行后核验。" : "当前没有经过验证的原生命令执行链；计划可以保存，命令不会由本客户端伪造成已执行。"}</p></div><dl class="kv-list"><div><dt>Authorized</dt><dd>${execution?.authorized === true ? "true" : "false"}</dd></div><div><dt>Available</dt><dd>${nativeAvailable ? "true" : "false"}</dd></div><div><dt>Verified</dt><dd>${nativeVerified ? "true" : "false"}</dd></div></dl><details class="details-block"><summary>执行响应</summary><pre>${prettyJson(execution, "尚无执行状态")}</pre></details></section>
        <section class="panel"><div class="panel-heading"><div><p class="kicker">CLIENT RUNTIME</p><h3>客户端与后端</h3></div></div><dl class="kv-list"><div><dt>Client</dt><dd>${textValue(appInfo?.version)}</dd></div><div><dt>Backend</dt><dd>${textValue(context.state.backend.version)}</dd></div><div><dt>Platform</dt><dd>${textValue(appInfo?.platform)} ${textValue(appInfo?.arch)}</dd></div><div><dt>Packaged</dt><dd>${appInfo?.packaged ? "yes" : "development"}</dd></div><div><dt>userData</dt><dd class="mono">${textValue(maskPersonalPath(appInfo?.userData))}</dd></div></dl><p class="hint">安装包不会带入现有用户设置、密钥、存档或运行日志。</p></section>
        <section class="panel"><div class="panel-heading"><div><p class="kicker">PROCESS LOG</p><h3>后端诊断</h3></div><span class="status-tag">${logs.length} lines</span></div><pre class="log-view" id="backend-log-view">${logs.join("\n") || "尚无后端日志"}</pre></section>
      </aside>
    </div>`);

  document.getElementById("local-pick-game")?.addEventListener("click", async () => {
    const response = await context.bridge.dialogs.chooseGame();
    if (response?.ok && response.data) document.getElementById("local-game-root").value = response.data;
  });
  document.getElementById("local-pick-save")?.addEventListener("click", async () => {
    const response = await context.bridge.dialogs.chooseDirectory("选择 Stellaris 存档目录");
    if (response?.ok && response.data) document.getElementById("local-save-directory").value = response.data;
  });
  document.getElementById("local-open-setup")?.addEventListener("click", context.openSetup);
  document.getElementById("local-settings-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("local-settings-save");
    const stateNode = document.getElementById("local-settings-state");
    button.disabled = true;
    stateNode.textContent = "保存中…";
    const session = {
      name: document.getElementById("local-session-name").value.trim(),
      session_id: document.getElementById("local-session-id").value.trim(),
      game_root: document.getElementById("local-game-root").value.trim(),
      save_directory: document.getElementById("local-save-directory").value.trim(),
      save_path: document.getElementById("local-save-path").value.trim(),
      native_endpoint: document.getElementById("local-native-endpoint").value.trim(),
    };
    const model = {
      base_url: document.getElementById("local-model-url").value.trim(),
      model: document.getElementById("local-model-id").value.trim(),
      provider: document.getElementById("local-model-provider").value.trim(),
      transport: document.getElementById("local-model-transport").value.trim(),
    };
    const key = document.getElementById("local-model-key").value;
    try {
      const saved = await context.bridge.settings.set({
        setupComplete: local?.setupComplete === true,
        session,
        model,
        ...(key ? { modelApiKey: key } : {}),
      });
      if (!saved?.ok) throw new Error(saved?.error?.message || "本机设置保存失败");
      if (!session.name) throw new Error("会话名称不能为空");
      const platformSession = { ...session };
      if (!platformSession.session_id) delete platformSession.session_id;
      await context.api.updateSession(platformSession);
      context.state.settings = saved.data;
      stateNode.textContent = "本机与后端会话均已保存";
      context.toast("设置已同步");
    } catch (error) {
      stateNode.textContent = `保存失败：${error.message}`;
    } finally {
      button.disabled = false;
    }
  });
  document.getElementById("platform-settings-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("platform-settings-save");
    const stateNode = document.getElementById("platform-settings-state");
    button.disabled = true;
    stateNode.textContent = "保存中…";
    try {
      const edited = JSON.parse(document.getElementById("platform-settings-json").value);
      if (!edited || typeof edited !== "object" || Array.isArray(edited)) throw new Error("设置必须是 JSON 对象");
      const restored = restoreRedacted(edited, platformSettings || {});
      restored.headless_session = document.getElementById("platform-headless-session").value.trim() || null;
      restored.passive_network = document.getElementById("platform-passive-network").checked;
      await context.api.updateSettings(restored);
      stateNode.textContent = "全局设置已保存";
      context.toast("平台全局设置已保存");
      await showSettings(container, context, isCurrent);
    } catch (error) {
      stateNode.textContent = `保存失败：${error.message}`;
      button.disabled = false;
    }
  });
  document.getElementById("settings-restart")?.addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    const response = await context.bridge.backend.restart();
    if (!response?.ok) {
      context.toast(`重启失败：${response?.error?.message || "unknown"}`, true);
      event.currentTarget.disabled = false;
      return;
    }
    context.toast("后端已重启");
    await context.refresh();
  });
}
