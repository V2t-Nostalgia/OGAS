import { asArray, emptyState, errorState, html, mount, prettyJson, statusClass, textValue } from "../lib/dom.js";

const CHECKSUM_PATTERN = /^[a-f0-9]{64}$/;

function wait(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

async function awaitInstallJob(api, job, timeoutMs = 120_000) {
  if (!job?.job_id) throw new Error("后端没有返回模块安装任务 ID");
  const deadline = Date.now() + timeoutMs;
  let current = job;
  while (Date.now() < deadline) {
    const state = String(current.state || current.status || "queued").toLowerCase();
    if (state === "failed" || state === "error") throw new Error(current.error || "模块安装任务失败");
    if (state === "completed" || state === "complete") return current.result || current;
    await wait(700);
    current = await api.getJob(job.job_id);
  }
  throw new Error("模块安装任务在 120 秒内未完成；后端任务仍可能继续运行");
}

function moduleId(module) {
  return String(module.module_id ?? module.id ?? "");
}

function moduleCard(module) {
  const id = moduleId(module);
  const enabled = module.enabled === true;
  const installed = module.installed === true || enabled;
  return html`<article class="module-card"><header><div><p class="kicker">${installed ? "INSTALLED ADD-ON" : "AVAILABLE ADD-ON"}</p><h3>${module.name || id}</h3></div><span class="status-tag ${installed ? (enabled ? "good" : "warn") : ""}">${installed ? (enabled ? "enabled" : "disabled") : "available"}</span></header><p>${module.description || module.summary || "可选模块。安装目录根部使用 module.json 元数据。"}</p><dl class="kv-list"><div><dt>Module ID</dt><dd class="mono">${id}</dd></div><div><dt>Version</dt><dd>${textValue(module.version)}</dd></div><div><dt>Checksum</dt><dd class="mono truncate">${textValue(module.sha256 || module.checksum)}</dd></div><div><dt>Size</dt><dd>${textValue(module.size_bytes ? `${module.size_bytes} bytes` : module.size)}</dd></div></dl>${installed ? html`<div class="button-row"><button type="button" data-module-toggle="${id}" data-enable="${enabled ? "false" : "true"}">${enabled ? "禁用模块" : "启用模块"}</button></div>` : ""}<details class="details-block"><summary>module.json / 响应元数据</summary><pre>${prettyJson(module)}</pre></details></article>`;
}

export async function showModules(container, context, isCurrent) {
  let payload;
  let bundled = [];
  try {
    const [modulePayload, bundledResult] = await Promise.all([
      context.api.getModules(),
      context.bridge.modules.bundled(),
    ]);
    payload = modulePayload;
    if (bundledResult?.ok && Array.isArray(bundledResult.data)) bundled = bundledResult.data;
  } catch (error) {
    if (isCurrent()) {
      mount(container, html`<div class="view-heading"><div><p class="eyebrow">OPTIONAL MODULES</p><h2>可选模块</h2></div></div>${errorState(error)}`);
    }
    return;
  }
  if (!isCurrent()) return;
  const installed = asArray(payload, ["modules", "installed"]);
  const available = asArray(payload, ["available", "catalog", "available_modules"]).filter((item) => !installed.some((entry) => moduleId(entry) === moduleId(item)));
  const restartRequired = payload?.restart_required === true || installed.some((module) => module.restart_required === true || module.pending_restart === true);
  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">OPTIONAL MODULES</p><h2>可选模块</h2><p>基础包不包含外交通信等可选模块。安装由本地后端完成下载与校验，成功后重启后端重新加载。</p></div><div class="view-actions">${restartRequired ? html`<span class="status-tag warn">需要重启加载</span><button type="button" id="restart-for-modules" class="primary">重启并加载</button>` : html`<span class="status-tag good">无需重启</span>`}</div></div>
    ${payload?.warnings?.length ? html`<div class="notice"><strong>模块警告</strong><ul>${asArray(payload.warnings).map((warning) => html`<li>${typeof warning === "string" ? warning : JSON.stringify(warning)}</li>`)}</ul></div>` : ""}
    <div class="grid-main-side"><div class="stack">
      <section class="panel"><div class="panel-heading"><div><p class="kicker">INSTALLED</p><h3>已安装模块</h3></div><span class="status-tag">${installed.length}</span></div><div class="module-grid">${installed.length ? installed.map(moduleCard) : emptyState("没有已安装的可选模块", "基础功能保持可用；尚未下载任何 add-on。")}</div></section>
      <section class="panel"><div class="panel-heading"><div><p class="kicker">CATALOG</p><h3>可用模块</h3></div><span class="status-tag">${available.length}</span></div><div class="module-grid">${available.length ? available.map(moduleCard) : html`<p class="hint">后端没有返回下载目录。可以使用右侧校验安装表单。</p>`}</div></section>
    </div><aside class="stack">
      <section class="panel installer">
        <div class="panel-heading"><div><p class="kicker">VERIFIED DOWNLOAD</p><h3>校验安装</h3><p>下载、SHA-256 校验与解压由后端完成；客户端只提交可信 URL 与摘要。</p></div></div>
        <form id="module-install-form">
          <label>Module ID<select id="module-install-id"><option value="galaxy_meeting">galaxy_meeting</option>${available.map((module) => html`<option value="${moduleId(module)}">${module.name || moduleId(module)}</option>`)}</select></label>
          <label>下载 URL<input id="module-install-url" type="url" placeholder="https://…/module.zip" autocomplete="off"></label>
          <label>SHA-256<input id="module-install-sha256" minlength="64" maxlength="64" pattern="[A-Fa-f0-9]{64}" placeholder="64 位十六进制摘要" autocomplete="off"></label>
          ${bundled.length ? html`<div class="notice"><strong>随包可选模块</strong><div class="button-row">${bundled.map((item, index) => html`<button type="button" data-bundled-module="${index}">安装 ${item.module_id} ${item.version}</button>`)}</div></div>` : ""}
          <div class="button-row"><button type="button" id="module-pick-local">选择本地 ZIP</button><button type="submit" class="primary" id="module-install-submit" ${context.state.backend.phase === "ready" ? "" : "disabled"}>下载并校验</button><span id="module-install-state" class="hint"></span></div>
        </form>
      </section>
      <section class="panel"><div class="panel-heading"><div><p class="kicker">LAYOUT</p><h3>Add-on 约定</h3></div></div><p class="hint">每个可选模块解压到独立目录，根部必须包含 <code>module.json</code>。启用和禁用只影响后端重启后的加载集合。</p><details class="details-block"><summary>原始 /modules 响应</summary><pre>${prettyJson(payload)}</pre></details></section>
    </aside></div>`);

  async function installModule(id, url, sha256) {
    const button = document.getElementById("module-install-submit");
    const stateNode = document.getElementById("module-install-state");
    if (!CHECKSUM_PATTERN.test(sha256)) {
      stateNode.textContent = "SHA-256 必须是 64 位十六进制。";
      return;
    }
    button.disabled = true;
    button.textContent = "下载与校验中…";
    stateNode.textContent = "后端正在下载；完成后会报告校验结果。";
    try {
      const accepted = await context.api.updateModules({ action: "install", module_id: id, url, sha256 });
      const response = await awaitInstallJob(context.api, accepted.job || accepted);
      const reported = String(response?.sha256 || response?.checksum || "").toLowerCase();
      if (response?.verified === false || (reported && reported !== sha256) || (!reported && response?.simulated === true)) {
        throw new Error("后端报告校验不一致，模块未被接受");
      }
      stateNode.textContent = "安装与校验已完成。重启后端以加载模块。";
      context.toast("模块已安装；需要重启后端加载");
      await showModules(container, context, isCurrent);
    } catch (error) {
      stateNode.textContent = `安装失败：${error.message}`;
      button.disabled = false;
      button.textContent = "下载并校验";
    }
  }
  document.getElementById("module-install-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await installModule(
      document.getElementById("module-install-id").value.trim(),
      document.getElementById("module-install-url").value.trim(),
      document.getElementById("module-install-sha256").value.trim().toLowerCase(),
    );
  });
  document.getElementById("module-pick-local")?.addEventListener("click", async () => {
    try {
      const picked = await context.bridge.dialogs.chooseModuleArchive();
      if (!picked?.ok) throw new Error(picked?.error?.message || "无法读取所选 ZIP");
      if (!picked.data) return;
      document.getElementById("module-install-url").value = picked.data.url;
      document.getElementById("module-install-sha256").value = picked.data.sha256;
      document.getElementById("module-install-state").textContent = `${picked.data.filename} · ${picked.data.size} bytes · SHA-256 已由主进程计算`;
    } catch (error) {
      document.getElementById("module-install-state").textContent = `选择失败：${error.message}`;
    }
  });
  document.querySelectorAll("[data-bundled-module]").forEach((button) => button.addEventListener("click", async () => {
    const item = bundled[Number(button.dataset.bundledModule)];
    if (!item) return;
    document.getElementById("module-install-id").value = item.module_id;
    document.getElementById("module-install-url").value = item.url;
    document.getElementById("module-install-sha256").value = item.sha256;
    button.disabled = true;
    await installModule(item.module_id, item.url, item.sha256);
    button.disabled = false;
  }));
  document.querySelectorAll("[data-module-toggle]").forEach((button) => button.addEventListener("click", async () => {
    const enable = button.dataset.enable === "true";
    button.disabled = true;
    try {
      await context.api.updateModules({ action: enable ? "enable" : "disable", module_id: button.dataset.moduleToggle });
      context.toast(enable ? "模块已启用；重启后加载" : "模块已禁用；重启后生效");
      await showModules(container, context, isCurrent);
    } catch (error) {
      button.disabled = false;
      context.toast(`模块状态更新失败：${error.message}`, true);
    }
  }));
  document.getElementById("restart-for-modules")?.addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    const response = await context.bridge.backend.restart();
    if (!response?.ok) {
      context.toast(`重启失败：${response?.error?.message || "unknown"}`, true);
      event.currentTarget.disabled = false;
      return;
    }
    context.toast("后端已重启；正在重新读取模块状态");
    await context.refresh();
  });
}
